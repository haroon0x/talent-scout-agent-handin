"""Provider parsing, fallback and URL safety for the web tools."""

import json
import socket

import httpx
import pytest

from talent_scout_agent.config import Settings
from talent_scout_agent.web import WebClient, is_safe_url


@pytest.fixture(autouse=True)
def _public_example_dns(monkeypatch):
    """Keep URL safety offline: example.com resolves to a public address."""
    real = socket.getaddrinfo

    def fake(host, port, *args, **kwargs):
        if isinstance(host, str) and host.endswith("example.com"):
            return [
                (
                    socket.AF_INET,
                    socket.SOCK_STREAM,
                    socket.IPPROTO_TCP,
                    "",
                    ("93.184.216.34", port or 0),
                )
            ]
        return real(host, port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", fake)


def settings(**overrides) -> Settings:
    values = {
        "tinyfish_api_key": None,
        "exa_api_key": None,
        "parallel_api_key": None,
        "jina_api_key": None,
        "web_search_provider": "auto",
        "web_reader": "auto",
    }
    values.update(overrides)
    return Settings(**values)


def client(handler, **overrides) -> WebClient:
    return WebClient(settings(**overrides), transport=httpx.MockTransport(handler))


def test_unsafe_urls_are_rejected():
    assert is_safe_url("https://example.com/jobs/1")
    for url in (
        "http://localhost/admin",
        "http://127.0.0.1:8080/",
        "http://10.0.0.5/",
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/",
        "file:///etc/passwd",
        "ftp://example.com/file",
        "http://127.1/",
        "http://2130706433/",
        "http://0x7f000001/",
        "http://0177.0.0.1/",
    ):
        assert not is_safe_url(url), url


def test_redirects_are_not_followed():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302, headers={"location": "http://127.0.0.1:8000/api/health"}
        )

    with client(handler) as web:
        page = web.read("https://example.com/page")

    assert page.text == ""
    assert "redirect" in (page.error or "")


def test_tinyfish_search_parses_results():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("X-API-Key")
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Data Analyst - Acme",
                        "url": "https://jobs.example.com/1",
                        "snippet": "SQL and Python",
                    }
                ]
            },
        )

    with client(handler, tinyfish_api_key="tf") as web:
        result = web.search("data analyst Austin", max_results=3)

    assert result.provider == "tinyfish"
    assert result.results[0].title == "Data Analyst - Acme"
    assert result.results[0].snippet == "SQL and Python"
    assert "query=data+analyst+Austin" in seen["url"]
    assert seen["key"] == "tf"


def test_exa_search_parses_highlights():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers.get("Authorization")
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Salary report",
                        "url": "https://example.com/report",
                        "highlights": ["Median pay is rising.", "Austin pays more."],
                    }
                ]
            },
        )

    with client(
        handler, exa_api_key="exa", web_search_provider="exa"
    ) as web:
        result = web.search("data analyst salary Austin", max_results=4)

    assert result.provider == "exa"
    assert "Median pay is rising. Austin pays more." in result.results[0].snippet
    assert seen["auth"] == "Bearer exa"
    assert seen["body"]["numResults"] == 4
    assert seen["body"]["contents"] == {"highlights": True}


def test_parallel_search_parses_excerpts():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        seen["key"] = request.headers.get("x-api-key")
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Hiring trends",
                        "url": "https://example.com/trends",
                        "excerpts": ["Demand is up.", "Pay is flat."],
                    }
                ]
            },
        )

    with client(
        handler, parallel_api_key="par", web_search_provider="parallel"
    ) as web:
        result = web.search("data analyst demand", max_results=2)

    assert result.provider == "parallel"
    assert result.results[0].snippet == "Demand is up. Pay is flat."
    assert seen["body"]["mode"] == "fast"
    assert seen["body"]["advanced_settings"] == {"max_results": 2}
    assert seen["key"] == "par"


def test_search_falls_back_when_the_first_provider_fails():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "api.search.tinyfish.ai":
            return httpx.Response(500, text="boom")
        return httpx.Response(
            200,
            json={
                "results": [
                    {"title": "ok", "url": "https://example.com/job", "highlights": ["x"]}
                ]
            },
        )

    with client(handler, tinyfish_api_key="tf", exa_api_key="exa") as web:
        result = web.search("data analyst")

    assert result.provider == "exa"
    assert calls == ["api.search.tinyfish.ai", "api.exa.ai"]
    assert any("tinyfish" in error for error in result.errors)


def test_no_provider_returns_a_clear_error():
    with client(lambda request: httpx.Response(200, json={})) as web:
        result = web.search("anything")
    assert result.results == []
    assert "no web search provider configured" in result.errors[0]


def test_jina_reader_returns_json_content():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["accept"] = request.headers.get("Accept")
        return httpx.Response(
            200,
            json={
                "code": 200,
                "data": {
                    "title": "Data Analyst - Acme",
                    "url": "https://jobs.example.com/1",
                    "content": "We need SQL and Python. Pay is $90,000-$110,000.",
                },
            },
        )

    with client(handler) as web:
        page = web.read("https://jobs.example.com/1")

    assert page.provider == "jina"
    assert page.title == "Data Analyst - Acme"
    assert "SQL and Python" in page.text
    assert seen["url"].startswith("https://r.jina.ai/https://jobs.example.com/1")
    assert seen["accept"] == "application/json"


def test_reader_falls_back_to_tinyfish_when_jina_fails():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "r.jina.ai":
            return httpx.Response(500, text="down")
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Job",
                        "url": "https://jobs.example.com/1",
                        "text": "Full job text",
                    }
                ]
            },
        )

    with client(handler, tinyfish_api_key="tf") as web:
        page = web.read("https://jobs.example.com/1")

    assert page.provider == "tinyfish"
    assert page.text == "Full job text"
    assert calls == ["r.jina.ai", "api.fetch.tinyfish.ai"]


def test_unsafe_read_is_not_requested():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("must not request private URLs")

    with client(handler, tinyfish_api_key="tf") as web:
        page = web.read("http://127.0.0.1/secret")

    assert page.text == ""
    assert "unsafe URL" in (page.error or "")


def test_page_text_is_truncated():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"code": 200, "data": {"title": "t", "content": "x" * 50}},
        )

    with WebClient(
        settings(), transport=httpx.MockTransport(handler), max_page_chars=10
    ) as web:
        page = web.read("https://example.com/")
    assert page.text == "x" * 10
