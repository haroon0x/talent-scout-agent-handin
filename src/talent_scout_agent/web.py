"""Web search and page reading for posting discovery and market research.

Three search providers (TinyFish, Exa, Parallel) and three readers (Jina
Reader, TinyFish Fetch, Exa Contents) sit behind one interface. The tools in
``tools/web.py`` expose them to the model; this module owns HTTP, provider
fallback and URL safety.

Providers are chosen by ``WEB_SEARCH_PROVIDER`` / ``WEB_READER``, or
automatically from the configured keys. Failures are returned, never raised.
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from pydantic import BaseModel, Field

from talent_scout_agent.config import Settings

DEFAULT_TIMEOUT_SECONDS = 30.0
MAX_PAGE_CHARS = 6000
USER_AGENT = "talent-scout-agent/0.1"

EXA_SEARCH_URL = "https://api.exa.ai/search"
EXA_CONTENTS_URL = "https://api.exa.ai/contents"
TINYFISH_SEARCH_URL = "https://api.search.tinyfish.ai"
TINYFISH_FETCH_URL = "https://api.fetch.tinyfish.ai"
PARALLEL_SEARCH_URL = "https://api.parallel.ai/v1/search"
JINA_READER_URL = "https://r.jina.ai"

SEARCH_PROVIDERS = ("tinyfish", "exa", "parallel")
READERS = ("jina", "tinyfish", "exa")

_LOCAL_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "metadata",
    "metadata.google.internal",
    "instance-data",
}


class WebResult(BaseModel):
    title: str = ""
    url: str
    snippet: str = ""


class WebSearchResponse(BaseModel):
    query: str
    provider: str | None = None
    results: list[WebResult] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class PageContent(BaseModel):
    url: str
    provider: str | None = None
    title: str = ""
    text: str = ""
    error: str | None = None


def search_available(settings: Settings | None = None) -> bool:
    """True when at least one search provider has a key configured."""
    resolved = settings or Settings.from_env()
    return any(
        [
            resolved.tinyfish_api_key,
            resolved.exa_api_key,
            resolved.parallel_api_key,
        ]
    )


def _public_address(value: str) -> bool:
    address = ipaddress.ip_address(value)
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_unspecified
        or address.is_multicast
    )


def is_safe_url(url: str) -> bool:
    """Only public http(s) pages; resolve numeric tricks before trusting them."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return False
    host = parts.hostname.rstrip(".").lower()
    if host in _LOCAL_HOSTS or host.endswith((".local", ".internal", ".localhost")):
        return False
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    addresses = {info[4][0] for info in infos}
    if not addresses:
        return False
    return all(_public_address(value) for value in addresses)


@dataclass
class _Provider:
    name: str
    key: str | None


class WebClient:
    """Search the web and read pages, with provider fallback."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_page_chars: int = MAX_PAGE_CHARS,
    ) -> None:
        self.settings = settings or Settings.from_env()
        self._client = httpx.Client(
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
        )
        self._max_page_chars = max_page_chars

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> WebClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- provider selection ---------------------------------------------

    def _search_order(self) -> list[_Provider]:
        providers = {
            "tinyfish": _Provider("tinyfish", self.settings.tinyfish_api_key),
            "exa": _Provider("exa", self.settings.exa_api_key),
            "parallel": _Provider("parallel", self.settings.parallel_api_key),
        }
        requested = (self.settings.web_search_provider or "auto").strip().lower()
        if requested in providers:
            provider = providers[requested]
            return [provider] if provider.key else []
        return [providers[name] for name in SEARCH_PROVIDERS if providers[name].key]

    def _reader_order(self) -> list[_Provider]:
        readers = {
            "jina": _Provider("jina", self.settings.jina_api_key),
            "tinyfish": _Provider("tinyfish", self.settings.tinyfish_api_key),
            "exa": _Provider("exa", self.settings.exa_api_key),
        }
        requested = (self.settings.web_reader or "auto").strip().lower()
        if requested in readers:
            provider = readers[requested]
            # Jina Reader works without a key; TinyFish and Exa need one.
            if requested == "jina" or provider.key:
                return [provider]
            return []
        # Jina Reader works without a key; the others need one.
        return [readers["jina"]] + [
            readers[name] for name in ("tinyfish", "exa") if readers[name].key
        ]

    # -- search ----------------------------------------------------------

    def search(
        self, query: str, *, location: str = "", max_results: int = 5
    ) -> WebSearchResponse:
        response = WebSearchResponse(query=query)
        for provider in self._search_order():
            try:
                results = self._search_with(provider, query, location, max_results)
            except httpx.HTTPError as exc:
                response.errors.append(f"{provider.name}: {type(exc).__name__}: {exc}")
                continue
            except Exception as exc:  # noqa: BLE001 - one provider must not abort the run
                response.errors.append(f"{provider.name}: {type(exc).__name__}: {exc}")
                continue
            if results is not None:
                response.provider = provider.name
                response.results = results
                return response
        if not response.errors:
            response.errors.append(
                "no web search provider configured (set TINYFISH_API_KEY, "
                "EXA_API_KEY or PARALLEL_API_KEY)"
            )
        return response

    def _search_with(
        self, provider: _Provider, query: str, location: str, max_results: int
    ) -> list[WebResult] | None:
        limit = max(1, min(int(max_results), 10))
        if provider.name == "exa":
            payload = {
                "query": query,
                "numResults": limit,
                "type": "auto",
                "contents": {"highlights": True},
            }
            data = self._post_json(
                EXA_SEARCH_URL,
                payload,
                headers={"Authorization": f"Bearer {provider.key}"},
            )
            return [
                WebResult(
                    title=str(item.get("title") or ""),
                    url=str(item.get("url") or ""),
                    snippet=" ".join(item.get("highlights") or [])[:1000],
                )
                for item in data.get("results") or []
                if item.get("url")
            ]
        if provider.name == "tinyfish":
            params: dict[str, Any] = {"query": query}
            if location and len(location.strip()) == 2:
                params["location"] = location.strip().upper()
            data = self._get_json(
                TINYFISH_SEARCH_URL,
                params,
                headers={"X-API-Key": provider.key or ""},
            )
            return [
                WebResult(
                    title=str(item.get("title") or ""),
                    url=str(item.get("url") or ""),
                    snippet=str(item.get("snippet") or "")[:1000],
                )
                for item in data.get("results") or []
                if item.get("url")
            ]
        if provider.name == "parallel":
            payload = {
                "objective": query,
                "search_queries": [query],
                "mode": "fast",
                "advanced_settings": {"max_results": limit},
            }
            data = self._post_json(
                PARALLEL_SEARCH_URL, payload, headers={"x-api-key": provider.key or ""}
            )
            return [
                WebResult(
                    title=str(item.get("title") or ""),
                    url=str(item.get("url") or ""),
                    snippet=" ".join(item.get("excerpts") or [])[:1000],
                )
                for item in data.get("results") or []
                if item.get("url")
            ]
        return None

    # -- reading ---------------------------------------------------------

    def read(self, url: str) -> PageContent:
        if not is_safe_url(url):
            return PageContent(url=url, error="unsafe URL: only public http(s) pages")
        errors: list[str] = []
        for provider in self._reader_order():
            try:
                page = self._read_with(provider, url)
            except httpx.HTTPError as exc:
                errors.append(f"{provider.name}: {type(exc).__name__}: {exc}")
                continue
            except Exception as exc:  # noqa: BLE001 - fall through to the next reader
                errors.append(f"{provider.name}: {type(exc).__name__}: {exc}")
                continue
            if page is not None and page.text:
                return page
            if page is not None and page.error:
                errors.append(f"{provider.name}: {page.error}")
        return PageContent(
            url=url,
            error="; ".join(errors) or "no reader available or page was empty",
        )

    def _read_with(self, provider: _Provider, url: str) -> PageContent | None:
        if provider.name == "jina":
            headers = {"Accept": "application/json"}
            if provider.key:
                headers["Authorization"] = f"Bearer {provider.key}"
            response = self._client.get(
                f"{JINA_READER_URL}/{quote(url, safe=':/?&=%')}", headers=headers
            )
            self._raise_for_redirect(response)
            response.raise_for_status()
            try:
                payload = response.json()
            except ValueError:
                return PageContent(
                    url=url, provider="jina", text=response.text[: self._max_page_chars]
                )
            data = payload.get("data") or {}
            return PageContent(
                url=str(data.get("url") or url),
                provider="jina",
                title=str(data.get("title") or ""),
                text=str(data.get("content") or "")[: self._max_page_chars],
            )
        if provider.name == "tinyfish":
            data = self._post_json(
                TINYFISH_FETCH_URL,
                {"urls": [url], "format": "markdown"},
                headers={"X-API-Key": provider.key or ""},
            )
            results = data.get("results") or []
            if not results:
                error = (data.get("errors") or [{}])[0].get("error") or "no content"
                return PageContent(url=url, provider="tinyfish", error=str(error))
            item = results[0]
            return PageContent(
                url=str(item.get("url") or url),
                provider="tinyfish",
                title=str(item.get("title") or ""),
                text=str(item.get("text") or "")[: self._max_page_chars],
            )
        if provider.name == "exa":
            data = self._post_json(
                EXA_CONTENTS_URL,
                {"ids": [url], "text": {"maxCharacters": self._max_page_chars}},
                headers={"Authorization": f"Bearer {provider.key}"},
            )
            results = data.get("results") or []
            if not results:
                return PageContent(url=url, provider="exa", error="no content")
            item = results[0]
            return PageContent(
                url=str(item.get("url") or url),
                provider="exa",
                title=str(item.get("title") or ""),
                text=str(item.get("text") or "")[: self._max_page_chars],
            )
        return None

    # -- transport -------------------------------------------------------

    @staticmethod
    def _raise_for_redirect(response: httpx.Response) -> None:
        if response.is_redirect:
            location = response.headers.get("location", "")
            raise httpx.HTTPError(f"redirect to {location!r} was not followed")

    def _get_json(
        self, url: str, params: dict[str, Any], *, headers: dict[str, str]
    ) -> dict[str, Any]:
        response = self._client.get(url, params=params, headers=headers)
        self._raise_for_redirect(response)
        response.raise_for_status()
        return response.json()

    def _post_json(
        self, url: str, payload: dict[str, Any], *, headers: dict[str, str]
    ) -> dict[str, Any]:
        response = self._client.post(url, json=payload, headers=headers)
        self._raise_for_redirect(response)
        response.raise_for_status()
        return response.json()
