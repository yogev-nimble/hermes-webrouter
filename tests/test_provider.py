from __future__ import annotations

import asyncio
import importlib
import inspect
import json

import httpx
import pytest
import web_router
from conftest import document, failure, result
from web_router import AllProvidersFailedError, ExtractResponse, SearchResponse


def test_register_adds_one_web_provider(fake_hermes):
    registered = []
    ctx = type("Ctx", (), {"register_web_search_provider": lambda self, p: registered.append(p)})()

    importlib.import_module("hermes_webrouter").register(ctx)

    assert [p.name for p in registered] == ["webrouter"]
    assert registered[0].supports_search() and registered[0].supports_extract()


def test_keyless_with_no_key(provider):
    assert provider.is_keyless_available() is True
    assert provider.is_available() is False


def test_available_once_the_profile_holds_a_key(provider, fake_hermes):
    fake_hermes["EXA_API_KEY"] = "exa-key"

    assert provider.is_available() is True


def test_keys_come_from_the_profile_lookup(provider_module, fake_hermes):
    fake_hermes.update({"TAVILY_API_KEY": "tvly", "FIRECRAWL_API_KEY": "fc", "NIMBLE_API_KEY": "  "})

    assert provider_module.provider_config() == {"tavily": {"api_key": "tvly"}, "firecrawl": {"api_key": "fc"}}


def test_only_api_key_variables_are_passed(provider_module):
    variables = provider_module._key_variables()

    assert variables["exa"] == "EXA_API_KEY"
    assert all(var.endswith("_API_KEY") for var in variables.values())
    assert not any("-" in name for name in variables)


def test_search_maps_results(provider, fake_router, fake_hermes):
    fake_hermes["TAVILY_API_KEY"] = "tvly"
    fake_router.search_response = SearchResponse(provider="tavily", query="q", results=[result(1), result(2)])

    response = provider.search("  hermes agent  ", limit=2)

    assert response == {
        "success": True,
        "data": {
            "web": [
                {"title": "Result 1", "url": "https://example.com/1", "description": "About 1", "position": 1},
                {"title": "Result 2", "url": "https://example.com/2", "description": "About 2", "position": 2},
            ]
        },
    }
    assert fake_router.init_kwargs == {"provider_config": {"tavily": {"api_key": "tvly"}}, "use_environment": False}
    method, args, kwargs = fake_router.calls[0]
    assert (method, args) == ("search", ("hermes agent",))
    assert kwargs["max_results"] == 2 and kwargs["data_apis"] is False


@pytest.mark.parametrize(("limit", "sent"), [(0, 1), (500, 20), ("many", 5)])
def test_search_limit_is_clamped(provider, fake_router, limit, sent):
    provider.search("q", limit=limit)

    assert fake_router.calls[0][2]["max_results"] == sent


def test_empty_query_is_refused_without_a_call(provider, fake_router):
    assert provider.search("   ")["success"] is False
    assert fake_router.calls == []


def test_search_failure_is_reported(provider, fake_router):
    fake_router.search_response = AllProvidersFailedError("auto", "every backend failed", {})

    response = provider.search("q")

    assert response["success"] is False
    assert "every backend failed" in response["error"]


async def test_extract_keeps_input_order_and_per_url_errors(provider, fake_router):
    fake_router.extract_responses = {
        "https://a.example/page": ExtractResponse(provider="nimble", documents=[document("https://a.example/page")]),
        "https://b.example": ExtractResponse(provider="nimble", documents=[document("https://b.example/")]),
        "https://c.example/missing": ExtractResponse(
            provider="nimble", failures=[failure("https://c.example/missing")]
        ),
    }
    urls = ["https://a.example/page", "https://b.example", "https://c.example/missing", "https://d.example"]

    pages = await provider.extract(urls, format="markdown")

    assert [p["url"] for p in pages] == [
        "https://a.example/page",
        "https://b.example/",
        "https://c.example/missing",
        "https://d.example",
    ]
    assert pages[0]["content"] == pages[0]["raw_content"] == "# Page\n\nBody"
    assert pages[0]["metadata"]["provider"] == "nimble"
    assert "error" not in pages[0] and "error" not in pages[1]
    assert pages[2]["error"] == "HTTP 404"
    assert pages[3]["error"] == "No content returned."


@pytest.mark.parametrize(
    ("given", "sent"), [("html", "html"), ("text", "text"), (None, "markdown"), ("pdf", "markdown")]
)
async def test_extract_format(provider, fake_router, given, sent):
    await provider.extract(["https://a.example"], format=given)

    assert fake_router.calls[0][2]["format"] == sent


async def test_extract_failure_marks_every_url(provider, fake_router):
    fake_router.extract_response = AllProvidersFailedError("auto", "no backend could read it", {})

    pages = await provider.extract(["https://a.example", "https://b.example"])

    assert [p["url"] for p in pages] == ["https://a.example", "https://b.example"]
    assert all("no backend could read it" in p["error"] for p in pages)


async def test_extract_nothing(provider, fake_router):
    assert await provider.extract([]) == []
    assert fake_router.calls == []


def test_search_is_synchronous(provider):
    # Hermes's web_search tool calls search() without awaiting it; only extract() may be a coroutine.
    assert not inspect.iscoroutinefunction(provider.search)


def test_real_routers_accept_the_options_sent(provider_module):
    search = inspect.signature(web_router.WebRouter.search).parameters
    extract = inspect.signature(web_router.AsyncWebRouter.extract).parameters
    assert {"max_results", "timeout", "data_apis"} <= search.keys()
    assert {"format", "timeout", "data_apis"} <= extract.keys()
    for router in (web_router.WebRouter, web_router.AsyncWebRouter):
        assert "provider_config" in inspect.signature(router).parameters


async def test_extract_disables_environment_fallback(provider, fake_router):
    await provider.extract(["https://example.com"])

    assert fake_router.init_kwargs["use_environment"] is False


def _assert_profile_isolation(router, profile_key):
    for chain in (router.get_provider(), router.get_extract_provider()):
        assert "perplexity" not in chain.members
        # Tavily is also keyless: inspect the actual member, not just its name.
        for position, name in enumerate(chain.members):
            member = chain._member(position)
            assert getattr(member, "api_key", None) != "env-only-key"
            if name == "exa":
                assert member.api_key == profile_key
        assert ("exa" in chain.members) == bool(profile_key)


@pytest.mark.parametrize("profile_key", [None, "profile-exa-key"])
async def test_real_routers_isolate_profile_credentials(provider_module, fake_hermes, monkeypatch, profile_key):
    for variable in ("TAVILY_API_KEY", "PERPLEXITY_API_KEY", "EXA_API_KEY"):
        monkeypatch.setenv(variable, "env-only-key")
    if profile_key:
        fake_hermes["EXA_API_KEY"] = profile_key

    with provider_module._router() as router:
        _assert_profile_isolation(router, profile_key)
    async with provider_module._async_router() as router:
        _assert_profile_isolation(router, profile_key)


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("profile_key", [None, "profile-exa-key"])
async def test_real_http_uses_only_profile_key(provider_module, fake_hermes, monkeypatch, asynchronous, profile_key):
    monkeypatch.setenv("EXA_API_KEY", "env-only-key")
    if profile_key:
        fake_hermes["EXA_API_KEY"] = profile_key
    requests = []

    def respond(request):
        requests.append(request)
        assert "env-only-key" not in str(request.headers)
        assert "env-only-key" not in request.content.decode()
        assert request.headers["x-api-key"] == profile_key
        return httpx.Response(200, json={"results": [{"url": "https://example.com", "text": "Page"}]})

    config = provider_module.provider_config()
    config.setdefault("exa", {})["transport"] = httpx.MockTransport(respond)
    monkeypatch.setattr(provider_module, "provider_config", lambda: config)

    async def dispatch():
        if asynchronous:
            async with provider_module._async_router() as router:
                return await router.extract(["https://example.com"], provider="exa", data_apis=False)
        with provider_module._router() as router:
            return await asyncio.to_thread(router.search, "test", provider="exa", data_apis=False)

    if profile_key:
        response = await dispatch()
        assert response.provider == "exa"
        assert len(requests) == 1
    else:
        # An env-only keyed provider is refused before sending any HTTP request.
        with pytest.raises(web_router.ConfigurationError):
            await dispatch()
        assert requests == []


async def test_real_extract_keeps_redirected_pages_and_mixed_failures(provider, provider_module, monkeypatch):
    completed = []

    async def respond(request):
        url = json.loads(request.content)["url"]
        if url.endswith("slow"):
            await asyncio.sleep(0.02)
        completed.append(url)
        if url.endswith("missing"):
            return httpx.Response(404, json={"error": "missing"})
        return httpx.Response(200, json={"data": {"url": "https://example.com/canonical", "content": url}})

    monkeypatch.setattr(
        provider_module,
        "provider_config",
        lambda: {"auto": {"chain": {"extract": ["jina"]}}, "jina": {"transport": httpx.MockTransport(respond)}},
    )
    urls = ["https://example.com/slow", "https://example.com/fast", "https://example.com/missing"]

    pages = await provider.extract(urls)

    assert completed[0] != urls[0]
    assert [page.get("content") for page in pages[:2]] == urls[:2]
    assert all(page["url"] == "https://example.com/canonical" for page in pages[:2])
    assert pages[2]["url"] == urls[2] and "error" in pages[2]


async def test_extract_batch_deadline_cancels_pending_pages(provider, provider_module, fake_router, monkeypatch):
    cancelled = []

    async def wait_for_page(urls, **kwargs):
        if urls[0].endswith("/a"):
            return ExtractResponse(provider="nimble", documents=[document(urls[0])])
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append(urls[0])

    monkeypatch.setattr(fake_router, "extract", wait_for_page)
    monkeypatch.setattr(provider_module, "EXTRACT_TIMEOUT_SECONDS", 0.01)
    urls = ["https://example.com/a", "https://example.com/b"]

    pages = await provider.extract(urls)

    assert cancelled == [urls[1]]
    assert [page["url"] for page in pages] == urls
    assert pages[0]["content"] == "# Page\n\nBody"
    assert "error" not in pages[0]
    assert "Extraction timed out" in pages[1]["error"]


async def test_extract_caller_cancellation_stops_pending_pages(provider, fake_router, monkeypatch):
    started = []
    cancelled = []
    ready = asyncio.Event()

    async def wait_for_page(urls, **kwargs):
        started.append(urls[0])
        if len(started) == 2:
            ready.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append(urls[0])

    monkeypatch.setattr(fake_router, "extract", wait_for_page)
    urls = ["https://example.com/a", "https://example.com/b"]
    task = asyncio.create_task(provider.extract(urls))
    await asyncio.wait_for(ready.wait(), timeout=1)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert sorted(cancelled) == urls
