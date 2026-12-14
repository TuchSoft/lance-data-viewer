"""The standalone server must not listen on the network unless asked.

There is no authentication, so a default bind of 0.0.0.0 exposes every mounted
dataset to the local network.
"""


def test_defaults_to_loopback(app, monkeypatch):
    monkeypatch.delenv("HOST", raising=False)
    monkeypatch.delenv("PORT", raising=False)
    assert app._bind_address() == ("127.0.0.1", 8080)


def test_host_and_port_are_configurable(app, monkeypatch):
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.setenv("PORT", "9000")
    assert app._bind_address() == ("0.0.0.0", 9000)
