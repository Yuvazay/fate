"""Polite HTTP fetching for public pages: robots.txt, per-host throttle, honest User-Agent.

robots.txt handling follows RFC 9309: a 4xx robots response means no restrictions; a 5xx or
network failure means "assume disallowed" (we skip rather than risk it). Crawl-delay is
honoured when larger than our own minimum interval. Logins, paywalls and CAPTCHAs are never
bypassed: a 401/403 page is simply reported as a failure.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests

log = logging.getLogger(__name__)


class RobotsDisallowedError(RuntimeError):
    """robots.txt disallows this URL for our User-Agent (or robots.txt was unreachable)."""


class PoliteFetcher:
    def __init__(
        self,
        user_agent: str,
        *,
        min_interval: float = 3.0,
        session: requests.Session | None = None,
        timeout: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.user_agent = user_agent
        self.min_interval = min_interval
        self.session = session or requests.Session()
        self.timeout = timeout
        self._clock = clock
        self._sleep = sleep
        self._robots: dict[str, RobotFileParser | None] = {}
        self._last: dict[str, float] = {}
        self.requests_made = 0

    @staticmethod
    def _origin(url: str) -> str:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}".lower()

    def _load_robots(self, origin: str) -> RobotFileParser | None:
        """Return a parser, or None meaning 'unreachable → disallow everything'."""
        if origin in self._robots:
            return self._robots[origin]
        parser = RobotFileParser()
        try:
            self._throttle(origin)
            resp = self.session.get(
                f"{origin}/robots.txt",
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout,
            )
            self.requests_made += 1
        except requests.RequestException as exc:
            log.warning("robots.txt unreachable for %s (%s): treating as disallowed", origin, exc)
            self._robots[origin] = None
            return None
        if resp.status_code >= 500:
            log.warning("robots.txt %s for %s: treating as disallowed", resp.status_code, origin)
            self._robots[origin] = None
            return None
        if resp.status_code >= 400:
            parser.parse([])  # RFC 9309: unavailable robots.txt → no restrictions
        else:
            parser.parse(resp.text.splitlines())
        self._robots[origin] = parser
        return parser

    def allowed(self, url: str) -> bool:
        parser = self._load_robots(self._origin(url))
        return parser is not None and parser.can_fetch(self.user_agent, url)

    def _delay_for(self, origin: str) -> float:
        parser = self._robots.get(origin)
        crawl_delay = None
        if parser is not None:
            try:
                crawl_delay = parser.crawl_delay(self.user_agent)
            except Exception:  # pragma: no cover - defensive; stdlib parser quirks
                crawl_delay = None
        return max(self.min_interval, float(crawl_delay or 0))

    def _throttle(self, origin: str) -> None:
        last = self._last.get(origin)
        if last is not None:
            wait = self._delay_for(origin) - (self._clock() - last)
            if wait > 0:
                self._sleep(wait)
        self._last[origin] = self._clock()

    def get(
        self, url: str, *, stream: bool = False, params: dict[str, str] | None = None
    ) -> requests.Response:
        """GET ``url`` if robots.txt allows it. Raises RobotsDisallowedError otherwise."""
        if not self.allowed(url):
            raise RobotsDisallowedError(f"robots.txt disallows {url}")
        origin = self._origin(url)
        self._throttle(origin)
        self.requests_made += 1
        return self.session.get(
            url,
            headers={"User-Agent": self.user_agent},
            timeout=self.timeout,
            stream=stream,
            params=params,
        )
