import pytest

from dynamic_agents.core.errors import ModelProviderError
from dynamic_agents.models import web_search


def test_search_web_returns_unique_https_sources(monkeypatch) -> None:
    calls = []

    class FakeDDGS:
        def __init__(self, *, timeout):
            calls.append(("timeout", timeout))

        def text(self, query, *, max_results, backend):
            calls.append((query, max_results, backend))
            if backend == "bing":
                raise web_search.DDGSException("upstream unavailable")
            return [
                {
                    "title": "First result",
                    "href": "https://example.com/first",
                    "body": "First snippet",
                },
                {
                    "title": "Duplicate",
                    "href": "https://example.com/first",
                    "body": "Duplicate snippet",
                },
                {
                    "title": "Insecure result",
                    "href": "http://example.com/",
                    "body": "Not accepted",
                },
            ]

    monkeypatch.setattr(web_search, "DDGS", FakeDDGS)

    results = web_search.search_web("current sources")

    assert calls == [
        ("timeout", 8),
        ("current sources", 6, "bing"),
        ("timeout", 8),
        ("current sources", 6, "duckduckgo"),
    ]
    assert results == [
        {
            "title": "First result",
            "url": "https://example.com/first",
            "snippet": "First snippet",
        }
    ]


def test_search_web_surfaces_search_provider_errors(monkeypatch) -> None:
    class FailingDDGS:
        def __init__(self, *, timeout):
            pass

        def text(self, query, *, max_results, backend):
            raise web_search.DDGSException("upstream unavailable")

    monkeypatch.setattr(web_search, "DDGS", FailingDDGS)

    with pytest.raises(ModelProviderError, match="Web search failed"):
        web_search.search_web("current sources")
