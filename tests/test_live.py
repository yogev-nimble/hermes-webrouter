"""Keyless calls to real backends. Run with ``pytest -m live``; they need network access and no API key."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.live


def test_live_search(provider):
    response = provider.search("Hermes Agent Nous Research", limit=3)

    assert response["success"] is True, response
    assert response["data"]["web"]
    assert all(hit["url"].startswith("http") for hit in response["data"]["web"])


async def test_live_extract(provider):
    pages = await provider.extract(["https://docs.webrouter.net"])

    assert len(pages) == 1
    assert "error" not in pages[0], pages[0]
    assert "WebRouter" in pages[0]["content"]
