"""The HTTP front door of the MCP server: only the token check, no network."""
import asyncio

import mcp_http


def call(token_header, token="s" * 32):
    sent, reached = [], []

    async def inner(scope, receive, send):
        reached.append(True)

    async def send(message):
        sent.append(message)

    headers = [(b"authorization", token_header)] if token_header is not None else []
    asyncio.run(mcp_http.BearerToken(inner, token)({"type": "http", "headers": headers}, None, send))
    status = sent[0]["status"] if sent else None
    return status, bool(reached)


def test_missing_wrong_and_malformed_tokens_are_refused():
    for header in (None, b"", b"Bearer wrong", b"Basic " + b"s" * 32, b"Bearer"):
        assert call(header) == (401, False)


def test_right_token_passes_through():
    assert call(b"Bearer " + b"s" * 32) == (None, True)
    assert call(b"bearer " + b"s" * 32) == (None, True)


def test_no_start_without_a_long_token(monkeypatch):
    monkeypatch.delenv("MCP_TOKEN", raising=False)
    assert mcp_http.main() == 2
    monkeypatch.setenv("MCP_TOKEN", "short")
    assert mcp_http.main() == 2
