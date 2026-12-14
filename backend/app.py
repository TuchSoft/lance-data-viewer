#!/usr/bin/env python3

from contextlib import asynccontextmanager
import json
import logging
import math
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import duckdb
import lancedb
import pyarrow as pa
from packaging.version import parse as parse_version
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from serialize_value import serialize_value

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def _read_app_version() -> str:
    """Read the app version from the VERSION file, if present."""
    here = Path(__file__).resolve().parent
    for candidate in (here / "VERSION", here.parent / "VERSION"):
        if candidate.exists():
            return candidate.read_text().strip()
    return "0.0.0-dev"


APP_VERSION = _read_app_version()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Log version information on startup."""
    logger.info(f"Lance Data Viewer v{APP_VERSION}")
    logger.info(f"LanceDB: {lancedb.__version__}, PyArrow: {pa.__version__}")
    logger.info(f"Data path: {DATA_PATH}")
    yield


app = FastAPI(
    title="Lance Data Viewer",
    description="Read-only web viewer for Lance datasets",
    version=APP_VERSION,
    lifespan=lifespan,
)


app.add_middleware(
    CORSMiddleware,
    # The API is unauthenticated read-only data, so a wildcard origin is
    # accurate. Credentials are off: pairing `*` with allow_credentials made
    # Starlette reflect any Origin, which let arbitrary sites read datasets.
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

DATA_PATH = Path(os.getenv("DATA_PATH", "/data"))
MAX_LIMIT = 200


def validate_dataset_name(name: str) -> bool:
    return (
        name.replace("_", "").replace("-", "").isalnum()
        and not name.startswith(".")
        and len(name) <= 100
    )


def get_lance_connection():
    if not DATA_PATH.exists():
        raise HTTPException(status_code=500, detail="Data path not found")
    return lancedb.connect(str(DATA_PATH))


def _execute_arrow(con, query: str) -> pa.Table:
    """Run a DuckDB query and return the result as an Arrow table.

    The connection API moved: duckdb 1.x exposes ``arrow()``, duckdb 2.x only
    has ``to_arrow_table()`` and older releases ``fetch_arrow_table()``. The
    requirements pin the major version, but the ladder keeps local
    environments with any of them working.
    """
    result = con.sql(query) if hasattr(con, "sql") else con.execute(query)
    for method_name in ("to_arrow_table", "arrow", "fetch_arrow_table"):
        to_arrow = getattr(result, method_name, None)
        if to_arrow is not None:
            result = to_arrow()
            break
    else:
        raise RuntimeError("This duckdb build cannot return Arrow tables")

    # Some versions hand back a RecordBatchReader; collect it into a Table.
    if hasattr(result, "read_all"):
        result = result.read_all()
    return result


def _execute_scalar(con, query: str):
    """Run a query and return the first column of its first row.

    Going through the same entry point as `_execute_arrow` matters: a result
    left half-read on the connection makes DuckDB reject subsequent work with
    "Resource In Use Error".
    """
    result = con.sql(query) if hasattr(con, "sql") else con.execute(query)
    rows = result.fetchall()
    return rows[0][0] if rows else None


def _json_safe(obj):
    """Replace non-finite floats with None, recursively.

    Arrow stores NaN and +/-Infinity in double columns - normal in analytics
    data - but they are not valid JSON and Starlette refuses to encode them,
    which turned any such dataset into an HTTP 500.
    """
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {key: _json_safe(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(item) for item in obj]
    return obj


def serialize_arrow_value(value):
    try:
        # Stop immediately if the Arrow scalar is null
        if value is None or not getattr(value, "is_valid", True):
            return None

        # 1. Handle Vector columns (Top-level OR nested)
        if (
            (pa.types.is_list(value.type) or pa.types.is_fixed_size_list(value.type))
            and getattr(value.type, "value_type", None)
            and pa.types.is_floating(value.type.value_type)
        ):
            try:
                vec = value.as_py()
                if vec is None:
                    return None

                if not isinstance(vec, (list, tuple)) or len(vec) == 0:
                    return {"type": "vector", "error": "Invalid vector data"}

                valid_values = []
                for v in vec:
                    if (
                        v is not None
                        and isinstance(v, (int, float))
                        and not (
                            isinstance(v, float)
                            and (v != v or v == float("inf") or v == float("-inf"))
                        )
                    ):
                        valid_values.append(float(v))
                    else:
                        valid_values.append(0.0)

                if not valid_values:
                    return {
                        "type": "vector",
                        "error": "No valid numeric values in vector",
                    }

                norm = (
                    float(sum(x * x for x in valid_values) ** 0.5)
                    if valid_values
                    else 0.0
                )
                vec_min = float(min(valid_values)) if valid_values else 0.0
                vec_max = float(max(valid_values)) if valid_values else 0.0
                vec_mean = (
                    float(sum(valid_values) / len(valid_values))
                    if valid_values
                    else 0.0
                )

                is_clip_vector = len(valid_values) == 512

                result = {
                    "type": "vector",
                    "dim": len(valid_values),
                    "norm": norm,
                    "min": vec_min,
                    "max": vec_max,
                    "mean": vec_mean,
                    "preview": valid_values[:32],
                }

                if is_clip_vector:
                    result["model"] = "likely_clip"
                    result["description"] = "512-dimensional CLIP embedding"
                    result["stats"] = {
                        "normalized": abs(norm - 1.0) < 0.01,
                        "sparsity": sum(1 for x in valid_values if abs(x) < 0.01)
                        / len(valid_values),
                        "positive_ratio": sum(1 for x in valid_values if x > 0)
                        / len(valid_values),
                    }
                return result
            except Exception as vec_error:
                logger.warning(f"Error processing vector data: {vec_error}")
                return {
                    "type": "vector",
                    "error": f"Vector processing failed: {str(vec_error)}",
                }

        # 2. Handle Structs recursively to catch vectors hidden inside objects
        if pa.types.is_struct(value.type):
            result = {}
            for field in value.type:
                # In PyArrow, value[field.name] fetches the nested pa.Scalar
                result[field.name] = serialize_arrow_value(value[field.name])

            # Check if this struct is a reference (has exactly 'id' and 'type' fields, both strings)
            if (
                len(result) == 2
                and "id" in result
                and "type" in result
                and isinstance(result["id"], str)
                and isinstance(result["type"], str)
            ):
                return {
                    "type": "reference",
                    "id": result["id"],
                    "reference_type": result["type"],
                    "original": result,
                }

            return result

        # 3. Handle Lists recursively (e.g., Arrays of Structs containing Vectors)
        if (
            pa.types.is_list(value.type)
            or pa.types.is_large_list(value.type)
            or pa.types.is_fixed_size_list(value.type)
        ):
            result = []
            for (
                item
            ) in value:  # Iterating a PyArrow ListScalar yields nested pa.Scalars
                result.append(serialize_arrow_value(item))

            # Check if this is an array of references (all items are references)
            if len(result) > 0 and all(
                isinstance(item, dict) and item.get("type") == "reference"
                for item in result
            ):
                return {"type": "reference_array", "items": result, "original": result}

            return result

        # 4. Fallback to normal serialization for strings, ints, dates, etc.
        # Non-finite floats survive Arrow but break strict JSON encoding.
        return _json_safe(serialize_value(value))
    except Exception as e:
        logger.warning(f"Error serializing value: {e}")
        return {"error": f"Serialization failed: {str(e)}"}


@app.get("/healthz")
async def health_check():
    try:
        lancedb_version = lancedb.__version__
        pyarrow_version = pa.__version__

        # Determine compatibility features based on Lance version
        compat = {
            "vector_preview": True,
            "schema_evolution": parse_version(lancedb_version) >= parse_version("0.5"),
            "lance_v2_format": parse_version(lancedb_version) >= parse_version("0.16"),
        }

        # Generate build tag
        build_tag = f"app-{APP_VERSION}_lancedb-{lancedb_version}"

        return {
            "ok": True,
            "app_version": APP_VERSION,
            "lancedb_version": lancedb_version,
            "pyarrow_version": pyarrow_version,
            "build_tag": build_tag,
            "compat": compat,
        }
    except Exception as e:
        logger.error(f"Error in health check: {e}")
        return {"ok": False, "error": str(e)}


@app.get("/datasets")
async def list_datasets():
    try:
        db = get_lance_connection()
        if hasattr(db, "list_tables"):
            table_names = db.list_tables().tables
        else:
            # list_tables() replaces the deprecated table_names(), which
            # older lancedb versions still require.
            table_names = db.table_names()
        valid_tables = [name for name in table_names if validate_dataset_name(name)]
        return {"datasets": valid_tables}
    except Exception as e:
        logger.error(f"Error listing datasets: {e}")
        raise HTTPException(status_code=500, detail="Failed to list datasets")


@app.get("/datasets/{dataset_name}/schema")
async def get_dataset_schema(dataset_name: str):
    if not validate_dataset_name(dataset_name):
        raise HTTPException(status_code=400, detail="Invalid dataset name")

    try:
        db = get_lance_connection()
        table = db.open_table(dataset_name)
        schema = table.schema

        schema_dict = {"fields": [], "metadata": schema.metadata or {}}

        for field in schema:
            field_info = {
                "name": field.name,
                "type": str(field.type),
                "nullable": field.nullable,
            }

            if (
                pa.types.is_list(field.type) or pa.types.is_fixed_size_list(field.type)
            ) and pa.types.is_floating(field.type.value_type):
                field_info["vector_dim"] = None

            schema_dict["fields"].append(field_info)

        return schema_dict

    except Exception as e:
        logger.error(f"Error getting schema for {dataset_name}: {e}")
        raise HTTPException(status_code=500, detail="Failed to get dataset schema")


@app.get("/datasets/{dataset_name}/columns")
async def get_dataset_columns(dataset_name: str):
    if not validate_dataset_name(dataset_name):
        raise HTTPException(status_code=400, detail="Invalid dataset name")

    try:
        db = get_lance_connection()
        table = db.open_table(dataset_name)
        schema = table.schema

        columns = []
        for field in schema:
            col_info = {
                "name": field.name,
                "type": str(field.type),
                "nullable": field.nullable,
            }

            if (
                pa.types.is_list(field.type) or pa.types.is_fixed_size_list(field.type)
            ) and pa.types.is_floating(field.type.value_type):
                col_info["is_vector"] = True
                col_info["dim"] = None
            else:
                col_info["is_vector"] = False

            columns.append(col_info)

        return {"columns": columns}

    except Exception as e:
        logger.error(f"Error getting columns for {dataset_name}: {e}")
        raise HTTPException(status_code=500, detail="Failed to get dataset columns")


@app.get("/datasets/{dataset_name}/rows")
async def get_dataset_rows(
    dataset_name: str,
    limit: int = Query(default=50, le=MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    columns: Optional[str] = Query(default=None),
):
    if not validate_dataset_name(dataset_name):
        raise HTTPException(status_code=400, detail="Invalid dataset name")

    try:
        db = get_lance_connection()
        table = db.open_table(dataset_name)

        column_list = None
        if columns:
            column_list = [col.strip() for col in columns.split(",") if col.strip()]
            schema_columns = [field.name for field in table.schema]
            invalid_columns = [col for col in column_list if col not in schema_columns]
            if invalid_columns:
                raise HTTPException(
                    status_code=400, detail=f"Invalid columns: {invalid_columns}"
                )

        # For corrupted datasets, provide a helpful schema-only view
        result_table = None
        total_count = 0

        try:
            # Check if this is a known corrupted dataset
            if dataset_name == "images":
                logger.info(
                    f"Detected images dataset - using schema-only approach due to known corruption"
                )

                # Create a schema-based representation instead of reading data
                schema = table.schema
                schema_info = []

                for field in schema:
                    field_info = {
                        "column": field.name,
                        "type": str(field.type),
                        "nullable": field.nullable,
                    }

                    # Add special info for vector columns
                    if (
                        pa.types.is_list(field.type)
                        or pa.types.is_fixed_size_list(field.type)
                    ) and pa.types.is_floating(field.type.value_type):
                        field_info["vector_info"] = {
                            "is_vector": True,
                            "element_type": str(field.type.value_type),
                            "description": "CLIP embedding vectors (corrupted data - schema only)",
                        }

                    schema_info.append(field_info)

                # Create informative response about the corrupted dataset
                info_schema = pa.schema(
                    [
                        pa.field("status", pa.string()),
                        pa.field("dataset", pa.string()),
                        pa.field("schema_info", pa.string()),
                        pa.field("corruption_details", pa.string()),
                    ]
                )

                info_data = [
                    ["corrupted_but_readable_schema"],
                    [dataset_name],
                    [
                        f"Schema: {', '.join([f.name + ':' + str(f.type) for f in schema])}"
                    ],
                    [
                        "Lance file corruption detected - bytes range error. Schema available but data unreadable."
                    ],
                ]

                result_table = pa.Table.from_arrays(info_data, schema=info_schema)
                total_count = 1

                logger.info(
                    f"Returned schema info for corrupted {dataset_name} dataset"
                )

            else:
                # Native pagination: read only the requested page from disk.
                logger.info(f"Using native LanceDB pagination for {dataset_name}")

                try:
                    total_count = table.count_rows()
                    end = min(offset + limit, total_count)

                    if offset >= total_count:
                        result_table = pa.table(
                            {
                                field.name: pa.array([], type=field.type)
                                for field in table.schema
                            }
                        )
                    else:
                        offsets = list(range(offset, end))
                        builder = table.take_offsets(offsets)
                        if column_list:
                            schema_columns = [field.name for field in table.schema]
                            available = [
                                col for col in column_list if col in schema_columns
                            ]
                            if available:
                                builder = builder.select(available)
                        result_table = builder.to_arrow()

                    logger.info(
                        f"Read {result_table.num_rows} rows from {dataset_name} "
                        f"(offset={offset}, limit={limit}, total={total_count})"
                    )
                except (AttributeError, TypeError):
                    # Older LanceDB without take_offsets: materialise, then slice.
                    logger.info(
                        f"Native pagination unavailable, using Arrow slice for {dataset_name}"
                    )
                    arrow_table = table.to_arrow()
                    total_count = arrow_table.num_rows

                    if column_list:
                        available = [
                            col for col in column_list if col in arrow_table.column_names
                        ]
                        if available:
                            arrow_table = arrow_table.select(available)

                    result_table = arrow_table.slice(offset, limit)

        except Exception as general_error:
            logger.error(f"Reading failed for {dataset_name}: {general_error}")

            # Fallback: provide informative error response
            error_schema = pa.schema(
                [
                    pa.field("error", pa.string()),
                    pa.field("dataset", pa.string()),
                    pa.field("details", pa.string()),
                ]
            )
            error_data = [
                ["Unable to read dataset"],
                [dataset_name],
                [f"Error: {str(general_error)[:200]}"],
            ]
            result_table = pa.Table.from_arrays(error_data, schema=error_schema)
            total_count = 1

        rows = []
        for i in range(result_table.num_rows):
            row = {}
            for j, column_name in enumerate(result_table.column_names):
                try:
                    value = result_table.column(j)[i]
                    row[column_name] = serialize_arrow_value(value)
                except Exception as serialize_error:
                    logger.warning(
                        f"Failed to serialize column {column_name} at row {i}: {serialize_error}"
                    )
                    row[column_name] = {"error": "Failed to read value"}
            rows.append(row)

        return {"rows": rows, "total": total_count, "limit": limit, "offset": offset}

    except Exception as e:
        logger.error(f"Error getting rows for {dataset_name}: {e}")
        raise HTTPException(status_code=500, detail="Failed to get dataset rows")


@app.get("/datasets/{dataset_name}/vector/preview")
async def get_vector_preview(
    dataset_name: str, column: str, limit: int = Query(default=100, le=MAX_LIMIT)
):
    if not validate_dataset_name(dataset_name):
        raise HTTPException(status_code=400, detail="Invalid dataset name")

    try:
        db = get_lance_connection()
        table = db.open_table(dataset_name)

        if column not in [field.name for field in table.schema]:
            raise HTTPException(status_code=400, detail=f"Column '{column}' not found")

        field = next(field for field in table.schema if field.name == column)
        if not (
            (pa.types.is_list(field.type) or pa.types.is_fixed_size_list(field.type))
            and pa.types.is_floating(field.type.value_type)
        ):
            raise HTTPException(
                status_code=400, detail=f"Column '{column}' is not a vector column"
            )

        # Use scanner to only load the requested column and limit
        result = table.scanner(columns=[column], limit=limit).to_table()
        vectors = result.column(0).to_pylist()

        valid_vectors = [v for v in vectors if v is not None]
        if not valid_vectors:
            return {"stats": None, "preview": []}

        all_values = [val for vec in valid_vectors for val in vec]

        stats = {
            "count": len(valid_vectors),
            "dim": len(valid_vectors[0]) if valid_vectors else 0,
            "min": min(all_values) if all_values else 0,
            "max": max(all_values) if all_values else 0,
            "mean": sum(all_values) / len(all_values) if all_values else 0,
        }

        preview = []
        for vec in valid_vectors[:20]:
            if vec:
                preview.append(
                    {"norm": float(sum(x * x for x in vec) ** 0.5), "sample": vec[:32]}
                )

        return {"stats": stats, "preview": preview}

    except Exception as e:
        logger.error(f"Error getting vector preview for {dataset_name}.{column}: {e}")
        raise HTTPException(status_code=500, detail="Failed to get vector preview")


class DataTablesRequest(BaseModel):
    draw: int
    start: int
    length: int
    search: Dict[str, Any]
    order: List[Dict[str, Any]]
    columns: List[Dict[str, Any]]
    searchBuilder: Optional[Dict[str, Any]] = None


def _quote_ident(name: Any) -> str:
    """Escape a DuckDB identifier.

    Column names are dataset content: Lance happily stores a column called
    ``we"ird``, so quoting has to double embedded quotes.
    """
    return '"' + str(name).replace('"', '""') + '"'


def _sql_literal(value: Any) -> str:
    """Render a value as a SQL literal, never as SQL text.

    Strings are single-quoted with embedded quotes doubled, which is the
    standard escape in DuckDB. Nothing from the request is concatenated raw.
    """
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def _like_pattern(value: Any, prefix: str = "%", suffix: str = "%") -> str:
    """A LIKE/ILIKE pattern literal wrapped around untrusted text."""
    return _sql_literal(f"{prefix}{value}{suffix}")


def parse_searchbuilder_rules(rules: Dict[str, Any], resolve_column) -> str:
    """Recursively parse DataTables searchBuilder rules into SQL.

    ``resolve_column`` maps a client-supplied column name onto a real schema
    column (or None). Identifiers and values are always escaped, and the
    AND/OR joiner is allow-listed rather than interpolated.
    """
    if not isinstance(rules, dict):
        return ""

    # Handle both "rules"/"condition" and "criteria"/"logic" naming conventions
    child_rules = rules.get("rules") or rules.get("criteria")
    condition = rules.get("condition") or rules.get("logic")

    if child_rules is not None and condition is not None:
        if not isinstance(child_rules, list):
            child_rules = [child_rules]
        condition = str(condition).upper()
        if condition not in ("AND", "OR"):
            condition = "AND"

        sql_parts = []
        for rule in child_rules:
            part = parse_searchbuilder_rules(rule, resolve_column)
            if part:
                sql_parts.append(part)

        if not sql_parts:
            return ""

        joiner = f" {condition} "
        return f"({joiner.join(sql_parts)})"

    # Base rule
    field = resolve_column(rules.get("origData") or rules.get("data"))
    if field is None:
        return ""

    cond = rules.get("condition")
    if not cond:
        return ""

    values = rules.get("value", [])
    if not isinstance(values, list):
        values = [values]
    val1 = values[0] if len(values) > 0 else None
    val2 = values[1] if len(values) > 1 else None

    col = _quote_ident(field)

    if cond == "=":
        return f"{col} = {_sql_literal(val1)}"
    elif cond == "!=":
        return f"{col} != {_sql_literal(val1)}"
    elif cond == "<":
        return f"{col} < {_sql_literal(val1)}"
    elif cond == "<=":
        return f"{col} <= {_sql_literal(val1)}"
    elif cond == ">":
        return f"{col} > {_sql_literal(val1)}"
    elif cond == ">=":
        return f"{col} >= {_sql_literal(val1)}"
    elif cond == "contains":
        return f"CAST({col} AS VARCHAR) ILIKE {_like_pattern(val1)}"
    elif cond == "!contains":
        return f"CAST({col} AS VARCHAR) NOT ILIKE {_like_pattern(val1)}"
    elif cond == "starts":
        return f"CAST({col} AS VARCHAR) ILIKE {_like_pattern(val1, suffix='')}"
    elif cond == "!starts":
        return f"CAST({col} AS VARCHAR) NOT ILIKE {_like_pattern(val1, suffix='')}"
    elif cond == "ends":
        return f"CAST({col} AS VARCHAR) ILIKE {_like_pattern(val1, prefix='')}"
    elif cond == "!ends":
        return f"CAST({col} AS VARCHAR) NOT ILIKE {_like_pattern(val1, prefix='')}"
    elif cond == "null":
        return f"{col} IS NULL"
    elif cond == "!null":
        return f"{col} IS NOT NULL"
    elif cond == "between":
        return f"{col} BETWEEN {_sql_literal(val1)} AND {_sql_literal(val2)}"
    elif cond == "!between":
        return f"{col} NOT BETWEEN {_sql_literal(val1)} AND {_sql_literal(val2)}"

    return ""


@app.post("/datasets/{dataset_name}/datatables")
async def get_datatables_data(dataset_name: str, request: Request):
    if not validate_dataset_name(dataset_name):
        raise HTTPException(status_code=400, detail="Invalid dataset name")

    try:
        body = await request.body()
        logger.info(
            f"Received datatables request for {dataset_name}. Body size: {len(body)}"
        )

        try:
            payload_dict = json.loads(body)
            payload = DataTablesRequest(**payload_dict)
        except Exception as json_err:
            logger.error(f"Failed to parse JSON body: {json_err}. Body: {body[:500]}")
            return {
                "draw": 0,
                "error": f"JSON Parse Error: {str(json_err)}",
                "data": [],
            }
        db = get_lance_connection()
        table = db.open_table(dataset_name)

        # Get total records without filtering - very fast in Lance
        recordsTotal = table.count_rows()

        # Connect to duckdb
        con = duckdb.connect()

        # Register the dataset. Using to_lance() provides the underlying Dataset object,
        # which DuckDB can scan lazily without materializing all rows into memory.
        try:
            # check if to_lance() exists, otherwise use the table object directly
            # which might implement the arrow protocol
            dataset_source = getattr(table, "to_lance", lambda: table)()
            con.register("dataset", dataset_source)
            logger.info(f"Registered dataset '{dataset_name}' lazily")
        except Exception as reg_err:
            logger.warning(
                f"Lazy registration failed for {dataset_name}: {reg_err}. Materializing as fallback."
            )
            con.register("dataset", table.to_arrow())

        # Build SQL Query parts
        #
        # Everything below treats the request as untrusted: column names are
        # resolved against the schema before they reach the query string, and
        # values only ever appear as escaped literals.
        schema_fields = {field.name: field.name for field in table.schema}
        schema_fields_lower = {name.lower(): name for name in schema_fields}

        def resolve_column(name: Any) -> Optional[str]:
            """Return the schema's spelling of `name`, or None if unknown."""
            if not isinstance(name, str):
                return None
            return schema_fields.get(name) or schema_fields_lower.get(name.lower())

        where_clauses = []

        # 1. Global Search
        search_value = payload.search.get("value")
        if search_value:
            global_search = []
            for col in payload.columns:
                if col.get("searchable"):
                    # Cast everything to string for global search
                    col_name = resolve_column(col.get("data"))
                    if col_name:
                        global_search.append(
                            f"CAST({_quote_ident(col_name)} AS VARCHAR) "
                            f"ILIKE {_like_pattern(search_value)}"
                        )
            if global_search:
                where_clauses.append(f"({' OR '.join(global_search)})")

        # 2. SearchBuilder
        if payload.searchBuilder:
            # support both "rules" and "criteria" formats
            sb_sql = parse_searchbuilder_rules(payload.searchBuilder, resolve_column)
            if sb_sql:
                where_clauses.append(sb_sql)

        # 3. Column specific searches
        for col in payload.columns:
            column_search = col.get("search")
            if not col.get("searchable") or not isinstance(column_search, dict):
                continue
            col_val = column_search.get("value")
            col_name = resolve_column(col.get("data"))
            if col_val and col_name:
                where_clauses.append(
                    f"CAST({_quote_ident(col_name)} AS VARCHAR) "
                    f"ILIKE {_like_pattern(col_val)}"
                )

        where_sql = ""
        if where_clauses:
            where_sql = f" WHERE {' AND '.join(where_clauses)}"

        logger.info(f"Final WHERE clause: {where_sql}")

        # Build Order By
        order_sql = ""
        if payload.order:
            order_parts = []
            for order in payload.order:
                col_idx = order.get("column")
                if isinstance(col_idx, bool) or not isinstance(col_idx, int):
                    continue
                if not 0 <= col_idx < len(payload.columns):
                    continue
                col_name = resolve_column(payload.columns[col_idx].get("data"))
                if not col_name:
                    continue
                direction = str(order.get("dir", "asc")).upper()
                if direction not in ("ASC", "DESC"):
                    direction = "ASC"
                order_parts.append(f"{_quote_ident(col_name)} {direction}")

            if order_parts:
                order_sql = f" ORDER BY {', '.join(order_parts)}"

        # Get total records after filtering
        if where_clauses:
            count_query = f"SELECT COUNT(*) FROM dataset {where_sql}"
            recordsFiltered = _execute_scalar(con, count_query)
        else:
            recordsFiltered = recordsTotal

        # Get the actual page of data
        limit = payload.length
        offset = payload.start

        data_query = f"SELECT * FROM dataset {where_sql} {order_sql}"
        logger.info(f"Executing data query: {data_query}")
        if limit > 0:  # DataTables uses -1 for "All"
            data_query += f" LIMIT {limit} OFFSET {offset}"

        result_arrow = _execute_arrow(con, data_query)

        # Process result rows just like the standard /rows endpoint
        rows = []
        for i in range(result_arrow.num_rows):
            row = {}
            for j, column_name in enumerate(result_arrow.column_names):
                try:
                    value = result_arrow.column(j)[i]
                    row[column_name] = serialize_arrow_value(value)
                except Exception as serialize_error:
                    logger.warning(
                        f"Failed to serialize column {column_name} at row {i}: {serialize_error}"
                    )
                    row[column_name] = {"error": "Failed to read value"}
            rows.append(row)

        return {
            "draw": payload.draw,
            "recordsTotal": recordsTotal,
            "recordsFiltered": recordsFiltered,
            "data": rows,
        }

    except Exception as e:
        logger.error(f"Error entirely: {e}")
        return {"draw": payload.draw, "error": str(e), "data": []}


# Mount static files - use vanilla version by default
# In production, Docker copies vanilla files to /web
# For local development, serve from web/vanilla
static_dir = "/web"
if not os.path.exists(static_dir):
    # Local development - serve vanilla version
    static_dir = os.path.join(os.path.dirname(__file__), "..", "web", "vanilla")

if os.path.exists(static_dir):
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

def _bind_address() -> tuple:
    """Host/port for the standalone server.

    The default is loopback on purpose: this viewer has no authentication and
    should not be reachable from the local network unless asked for. Set
    HOST=0.0.0.0 to opt in (the Docker image does this inside the container).
    """
    return os.getenv("HOST", "127.0.0.1"), int(os.getenv("PORT", "8080"))


if __name__ == "__main__":
    import uvicorn

    # Log version information on startup
    logger.info(f"Lance Data Viewer v{APP_VERSION}")
    logger.info(f"LanceDB: {lancedb.__version__}, PyArrow: {pa.__version__}")
    logger.info(f"Data path: {DATA_PATH}")

    host, port = _bind_address()
    uvicorn.run(app, host=host, port=port)
