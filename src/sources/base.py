from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Iterable
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

from ..metadata.normalize import Publication


@dataclass(frozen=True, slots=True)
class SearchRequest:
    query: str
    per_page: int = 25
    cursor: str | None = None
    from_date: str | None = None
    to_date: str | None = None


class HttpClient:
    def __init__(self, *, timeout: float = 30.0, user_agent: str = "research-library-platform/0.1") -> None:
        self.timeout = timeout
        self.user_agent = user_agent

    def get_json(self, base_url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        body = self.get_bytes(base_url, params=params)
        return json.loads(body.decode("utf-8"))

    def get_bytes(self, base_url: str, *, params: dict[str, Any] | None = None) -> bytes:
        url = base_url
        if params:
            query = urlencode({key: value for key, value in params.items() if value is not None})
            url = f"{base_url}{'&' if '?' in base_url else '?'}{query}"
        request = Request(url, headers={"User-Agent": self.user_agent, "Accept": "application/json, application/xml"})
        with urlopen(request, timeout=self.timeout) as response:
            return response.read()


class SourceAdapter:
    name = "base"

    def __init__(self, *, client: HttpClient | None = None, config: dict[str, Any] | None = None) -> None:
        self.client = client or HttpClient()
        self.config = config or {}

    def search(self, request: SearchRequest) -> Iterable[Publication]:
        raise NotImplementedError


def first_text(value: Any) -> str | None:
    if isinstance(value, list) and value:
        return first_text(value[0])
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def absolute_url(value: str | None, base: str) -> str | None:
    return urljoin(base, value) if value else None
