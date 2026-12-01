"""Free metasearch adapter used to ground OpenRouter research responses."""

from __future__ import annotations

from urllib.parse import urlparse

from ddgs import DDGS
from ddgs.exceptions import DDGSException

from dynamic_agents.core.errors import ModelProviderError


def search_web(query: str) -> list[dict[str, str]]:
    """Return bounded HTTPS search results without requiring a search API key."""
    last_error: DDGSException | None = None
    for backend in ("bing", "duckduckgo"):
        try:
            results = DDGS(timeout=8).text(query, max_results=6, backend=backend)
        except DDGSException as exc:
            last_error = exc
            continue

        sources: list[dict[str, str]] = []
        seen_urls: set[str] = set()
        for result in results:
            title = result.get("title", "").strip()
            url = result.get("href", "").strip()
            snippet = result.get("body", "").strip()
            parsed_url = urlparse(url)
            if (
                not title
                or not snippet
                or parsed_url.scheme != "https"
                or not parsed_url.hostname
                or url in seen_urls
            ):
                continue
            seen_urls.add(url)
            sources.append(
                {
                    "title": title[:300],
                    "url": url[:2_000],
                    "snippet": snippet[:1_200],
                }
            )
        if sources:
            return sources

    if last_error is not None:
        raise ModelProviderError(
            f"Web search failed ({type(last_error).__name__}). Try again or retry later.",
            status_code=502,
        ) from last_error
    return []
