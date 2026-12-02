from __future__ import annotations

import importlib
import sys
import types
from typing import Any

import pytest
import web_router
from web_router import ExtractedDocument, ExtractFailure, ExtractResponse, SearchResponse, SearchResult

PACKAGE = "hermes_webrouter"


@pytest.fixture
def fake_hermes(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Stand in for Hermes's public web-provider module; returns the profile's keys, which tests fill in."""
    for module_name in list(sys.modules):
        if module_name == PACKAGE or module_name.startswith(f"{PACKAGE}."):
            sys.modules.pop(module_name)

    profile_env: dict[str, str] = {}
    agent_module = types.ModuleType("agent")
    web_search_provider_module = types.ModuleType("agent.web_search_provider")

    class WebSearchProvider:
        pass

    def get_provider_env(name: str) -> str:
        return profile_env.get(name, "").strip()

    web_search_provider_module.WebSearchProvider = WebSearchProvider
    web_search_provider_module.get_provider_env = get_provider_env
    agent_module.web_search_provider = web_search_provider_module
    monkeypatch.setitem(sys.modules, "agent", agent_module)
    monkeypatch.setitem(sys.modules, "agent.web_search_provider", web_search_provider_module)
    return profile_env


@pytest.fixture
def provider_module(fake_hermes):
    del fake_hermes
    return importlib.import_module(f"{PACKAGE}.provider")


@pytest.fixture
def provider(provider_module):
    return provider_module.WebRouterWebSearchProvider()


class FakeRouter:
    """Records how the plugin builds and calls the router, and answers with canned WebRouter responses."""

    def __init__(self) -> None:
        self.init_kwargs: dict[str, Any] = {}
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.search_response: SearchResponse | Exception = SearchResponse(provider="tavily", query="q", results=[])
        self.extract_response: ExtractResponse | Exception = ExtractResponse(provider="nimble", documents=[])
        self.extract_responses: dict[str, ExtractResponse | Exception] = {}

    def __call__(self, **kwargs: Any) -> FakeRouter:
        self.init_kwargs = kwargs
        return self

    def __enter__(self) -> FakeRouter:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    async def __aenter__(self) -> FakeRouter:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    def _answer(self, method: str, response: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        self.calls.append((method, args, kwargs))
        if isinstance(response, Exception):
            raise response
        return response

    def search(self, *args: Any, **kwargs: Any) -> SearchResponse:
        """The sync router's search; the plugin's ``search`` must not await it."""
        return self._answer("search", self.search_response, args, kwargs)

    async def extract(self, *args: Any, **kwargs: Any) -> ExtractResponse:
        return self._answer("extract", self.extract_responses.get(args[0][0], self.extract_response), args, kwargs)


@pytest.fixture
def fake_router(monkeypatch: pytest.MonkeyPatch) -> FakeRouter:
    router = FakeRouter()
    monkeypatch.setattr(web_router, "WebRouter", router)
    monkeypatch.setattr(web_router, "AsyncWebRouter", router)
    return router


def result(n: int) -> SearchResult:
    return SearchResult(url=f"https://example.com/{n}", title=f"Result {n}", description=f"About {n}")


def document(url: str, content: str = "# Page\n\nBody") -> ExtractedDocument:
    return ExtractedDocument(url=url, title="Page", content=content, format="markdown", status_code=200)


def failure(url: str, error: str = "HTTP 404") -> ExtractFailure:
    return ExtractFailure(url=url, error=error)
