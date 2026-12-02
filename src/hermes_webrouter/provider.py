"""Hermes web search and extraction routed through WebRouter."""

from __future__ import annotations

import asyncio
import importlib.util
import logging
from typing import Any

from agent.web_search_provider import WebSearchProvider, get_provider_env

logger = logging.getLogger(__name__)

PROVIDER_NAME = "webrouter"
DOCS_URL = "https://docs.webrouter.net"
MAX_SEARCH_RESULTS = 20
SEARCH_TIMEOUT_SECONDS = 30.0
# Hermes cancels a whole extract() dispatch after `web.extract_timeout` (120 s by default);
# finish earlier so WebRouter reports which pages failed instead of a blanket timeout.
EXTRACT_TIMEOUT_SECONDS = 100.0
EXTRACT_FORMATS = ("markdown", "html", "text")


def _package_installed() -> bool:
    return importlib.util.find_spec("web_router") is not None


def _key_variables() -> dict[str, str]:
    """Backend name -> its API key variable, for every search or extract backend WebRouter keys with one."""
    from web_router.constants import ENV_BY_PROVIDER, EXTRACT_ENV_BY_PROVIDER

    keys = {name: var for name, var in ENV_BY_PROVIDER.items() if isinstance(var, str)}
    keys.update((name, vars_[0]) for name, vars_ in EXTRACT_ENV_BY_PROVIDER.items() if len(vars_) == 1)
    return {name: var for name, var in keys.items() if var.endswith("_API_KEY") and "-" not in name}


def provider_config() -> dict[str, dict[str, str]]:
    """The keys this Hermes profile holds, passed to WebRouter explicitly so each backend uses the profile's key."""
    config = {}
    for name, var in _key_variables().items():
        key = get_provider_env(var)
        if key:
            config[name] = {"api_key": key}
    return config


def _router():
    from web_router import WebRouter

    return WebRouter(provider_config=provider_config(), use_environment=False)


def _async_router():
    from web_router import AsyncWebRouter

    return AsyncWebRouter(provider_config=provider_config(), use_environment=False)


def _search_hit(position: int, result: Any) -> dict[str, Any]:
    return {
        "title": result.title or "",
        "url": result.url,
        "description": result.description or result.content or "",
        "position": position,
    }


def _document(doc: Any, provider: str) -> dict[str, Any]:
    title = doc.title or ""
    return {
        "url": doc.url,
        "title": title,
        "content": doc.content,
        "raw_content": doc.content,
        "metadata": {"sourceURL": doc.url, "title": title, "statusCode": doc.status_code, "provider": provider},
    }


def _failure(url: str, error: str) -> dict[str, Any]:
    return {"url": url, "title": "", "content": "", "raw_content": "", "error": error}


class WebRouterWebSearchProvider(WebSearchProvider):
    """Search and extract through WebRouter, which tries one backend and falls back to the next on failure."""

    @property
    def name(self) -> str:
        return PROVIDER_NAME

    @property
    def display_name(self) -> str:
        return "WebRouter"

    def is_available(self) -> bool:
        """True when the package is installed and this profile holds a key for one of WebRouter's backends."""
        return _package_installed() and any(get_provider_env(var) for var in _key_variables().values())

    def is_keyless_available(self) -> bool:
        """WebRouter's search and extract run on free tiers with no key at all."""
        return _package_installed()

    def supports_search(self) -> bool:
        return True

    def supports_extract(self) -> bool:
        return True

    def search(self, query: str, limit: int = 5) -> dict[str, Any]:
        """Synchronous: Hermes's ``web_search`` tool calls it without awaiting."""
        from web_router import WebRouterError

        query = str(query or "").strip()
        if not query:
            return {"success": False, "error": "Search query must not be empty."}
        try:
            count = max(1, min(int(limit), MAX_SEARCH_RESULTS))
        except (TypeError, ValueError):
            count = 5
        try:
            with _router() as router:
                response = router.search(query, max_results=count, timeout=SEARCH_TIMEOUT_SECONDS, data_apis=False)
        except WebRouterError as exc:
            logger.warning("WebRouter search failed: %s: %s", type(exc).__name__, exc)
            return {"success": False, "error": f"WebRouter search failed: {exc}"}
        hits = [_search_hit(i, r) for i, r in enumerate(response.results[:count], start=1)]
        logger.info("WebRouter search via %s returned %d result(s)", response.provider, len(hits))
        return {"success": True, "data": {"web": hits}}

    async def extract(self, urls: list[str], **kwargs: Any) -> list[dict[str, Any]]:
        """Fetch each URL, keeping the input order and a per-URL error for the pages that could not be read.

        Hermes has already refused private and internal addresses and applied its website policy before calling this.
        """
        from web_router import WebRouterError

        if not urls:
            return []
        fmt = kwargs.get("format")
        fmt = fmt if fmt in EXTRACT_FORMATS else "markdown"

        async def fetch(router, url):
            try:
                response = await router.extract([url], format=fmt, timeout=EXTRACT_TIMEOUT_SECONDS, data_apis=False)
            except WebRouterError as exc:
                return _failure(url, f"WebRouter extract failed: {exc}")
            if response.documents:
                return _document(response.documents[0], response.provider)
            if response.failures:
                return _failure(url, response.failures[0].error)
            return _failure(url, "No content returned.")

        try:
            async with _async_router() as router:
                # Correlate each response with its request even when the backend changes the page URL.
                tasks = [asyncio.create_task(fetch(router, url)) for url in urls]
                try:
                    done, _ = await asyncio.wait(tasks, timeout=EXTRACT_TIMEOUT_SECONDS)
                    return [
                        task.result()
                        if task in done
                        else _failure(url, "WebRouter extract failed: Extraction timed out.")
                        for url, task in zip(urls, tasks, strict=True)
                    ]
                finally:
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        except WebRouterError as exc:
            logger.warning("WebRouter extract failed: %s: %s", type(exc).__name__, exc)
            return [_failure(url, f"WebRouter extract failed: {exc}") for url in urls]

    def get_setup_schema(self) -> dict[str, Any]:
        return {
            "name": "WebRouter",
            "badge": "free",
            "tag": "Routes search and extract across many backends with fallback; works with no key.",
            "env_vars": [],
        }
