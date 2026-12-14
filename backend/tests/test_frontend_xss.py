"""Dataset content must never become DOM.

The DataTables `render` callback returns HTML strings, and column names were
interpolated into HTML attributes. A dataset is untrusted input, so both are
asserted here in a real browser: payloads must render as text and must not
run, and a column named with a quote must not break the table.
"""

import pytest

pytestmark = pytest.mark.usefixtures("browser_page")


def _open(page, base_url, dataset, rows=1):
    """Load a dataset and wait for real rows.

    DataTables renders its "Loading..." placeholder inside the tbody, so
    waiting for any `td` is not enough - on a slow machine that placeholder
    is what you get. Wait until the table reports the expected row count and
    is no longer showing the placeholder.
    """
    page.goto(f"{base_url}/?dataset={dataset}")
    page.wait_for_function(
        """(rows) => {
            const body = document.querySelector('#tableBody');
            if (!body) return false;
            const text = (body.innerText || '').trim();
            if (!text || text.startsWith('Loading') || text.startsWith('No data')) {
                return false;
            }
            const processing = document.querySelector('.dt-processing');
            if (processing && processing.offsetParent !== null) return false;
            return body.querySelectorAll('tr').length >= rows;
        }""",
        arg=rows,
        timeout=30000,
    )
    # onerror/onload handlers fire on the next tick; give them room.
    page.wait_for_timeout(400)


def test_cell_payloads_render_as_text_and_never_execute(browser_page):
    page, base_url = browser_page
    _open(page, base_url, "victim", rows=2)

    assert page.evaluate("window.__pwned") in (None, "")
    assert page.evaluate("window.__long") in (None, "")

    body_html = page.inner_html("#tableBody")
    assert "<svg" not in body_html
    assert "<img" not in body_html

    # The payload is data, so it must still be visible as text.
    body_text = page.inner_text("#tableBody")
    assert "<svg/onload" in body_text
    assert '<img src=x onerror="window.__long=1">' in body_text


def test_column_name_payload_is_not_markup(browser_page):
    page, base_url = browser_page
    _open(page, base_url, "hdrinj")

    assert page.eval_on_selector_all("#tableHead img", "els => els.length") == 0
    assert page.eval_on_selector_all("#dataTable img", "els => els.length") == 0
    assert "<img src=x onerror=name=1>" in page.inner_text("#tableHead")
    assert page.evaluate("window.name") in ("", None)


def test_csp_does_not_break_the_ui(browser_page):
    """The strict policy must not block jQuery/DataTables/Select2 themselves."""
    page, base_url = browser_page
    violations = []

    def record(message):
        if "Content Security Policy" in message.text:
            violations.append(message.text)

    page.on("console", record)
    try:
        _open(page, base_url, "victim", rows=2)
        assert violations == [], violations
        assert page.eval_on_selector_all("#tableBody tr", "els => els.length") == 2
    finally:
        page.remove_listener("console", record)


def test_column_name_with_quote_does_not_break_rendering(browser_page):
    """A column called we"ird used to truncate the data-col attribute."""
    page, base_url = browser_page
    _open(page, base_url, "mixed")

    assert "No data available in table" not in page.inner_text("#tableBody")
    assert page.eval_on_selector_all("#tableBody tr", "els => els.length") == 1
    assert 'we"ird' in page.inner_text("#tableHead")
    # The 600-byte blob cell must render its text, not an empty placeholder.
    assert "AAAA" in page.inner_text("#tableBody")
