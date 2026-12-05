from __future__ import annotations

import random
import socket
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from ipaddress import ip_address
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from makersfridge import __version__

USER_AGENT = f"makersfridge/{__version__} (+https://github.com/dev-zetta/makersfridge)"


class RobotsDeniedError(RuntimeError):
    pass


class DestinationDeniedError(ValueError):
    pass


class PublicNetworkTransport(httpx.BaseTransport):
    def __init__(self) -> None:
        self._transports: dict[str, httpx.HTTPTransport] = {}

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.raw_host.decode("ascii")
        try:
            records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        except OSError as error:
            raise httpx.ConnectError(f"unable to resolve {host}", request=request) from error
        addresses = list(dict.fromkeys(record[4][0] for record in records))
        for value in addresses:
            address = ip_address(value)
            if not address.is_global or address.is_multicast or address.is_reserved:
                raise DestinationDeniedError(f"{host} must resolve only to public addresses")
        if not addresses:
            raise httpx.ConnectError(f"no addresses returned for {host}", request=request)
        transport = self._transports.get(host)
        if transport is None:
            # Separate host pools keep TLS sessions isolated when CDN hosts share an IP.
            transport = httpx.HTTPTransport()
            self._transports[host] = transport
        last_error: httpx.RequestError | None = None
        for address_text in addresses:
            pinned_request = httpx.Request(
                request.method,
                request.url.copy_with(host=address_text),
                headers=request.headers,
                stream=request.stream,
                extensions={**request.extensions, "sni_hostname": host},
            )
            try:
                return transport.handle_request(pinned_request)
            except (httpx.ConnectError, httpx.ConnectTimeout) as error:
                last_error = error
        assert last_error is not None
        raise last_error

    def close(self) -> None:
        for transport in self._transports.values():
            transport.close()


@dataclass
class ArchiveHttpClient:
    delay: float = 2.0
    jitter: float = 1.0
    retries: int = 6
    timeout: float = 30.0
    transport: httpx.BaseTransport | None = None
    allowed_hosts: frozenset[str] | None = None
    _robots: dict[str, RobotFileParser | None] = field(default_factory=dict, init=False)
    _last_request: dict[str, float] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        self.client = httpx.Client(
            follow_redirects=False,
            timeout=self.timeout,
            transport=self.transport or PublicNetworkTransport(),
            trust_env=False,
            headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
        )

    def __enter__(self) -> ArchiveHttpClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self.client.close()

    @contextmanager
    def restrict_to(self, hosts: frozenset[str]) -> Iterator[None]:
        existing = self.allowed_hosts
        self.allowed_hosts = hosts if existing is None else existing & hosts
        try:
            yield
        finally:
            self.allowed_hosts = existing

    def _check_destination(self, url: httpx.URL) -> None:
        if url.scheme != "https" or not url.host or url.userinfo or url.port is not None:
            raise DestinationDeniedError("archive sources require HTTPS without credentials")
        if self.allowed_hosts is not None and url.host not in self.allowed_hosts:
            raise DestinationDeniedError(f"unreviewed archive source host: {url.host}")

    def _origin(self, url: str) -> str:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}"

    def _throttle(self, url: str) -> None:
        host = urlsplit(url).netloc
        elapsed = time.monotonic() - self._last_request.get(host, 0.0)
        interval = self.delay
        rules = self._robots.get(self._origin(url))
        if rules is not None:
            interval = max(interval, float(rules.crawl_delay(USER_AGENT) or 0))
            rate = rules.request_rate(USER_AGENT)
            if rate and rate.requests > 0:
                interval = max(interval, rate.seconds / rate.requests)
        if self.delay > 0 and self.jitter > 0:
            interval += random.uniform(0, self.jitter)
        if elapsed < interval:
            time.sleep(interval - elapsed)
        self._last_request[host] = time.monotonic()

    def _robots_parser(self, url: str) -> RobotFileParser | None:
        origin = self._origin(url)
        if origin in self._robots:
            return self._robots[origin]
        robots_url = f"{origin}/robots.txt"
        parser = RobotFileParser()
        parser.set_url(robots_url)
        try:
            request = self.client.build_request("GET", robots_url)
            response = self._send(request, check_robots=False)
            try:
                if response.is_success:
                    response.read()
                    parser.parse(response.text.splitlines())
                    self._robots[origin] = parser
                    return parser
                if 400 <= response.status_code < 500:
                    self._robots[origin] = None
                    return None
            finally:
                response.close()
        except DestinationDeniedError:
            parser.parse(["User-agent: *", "Disallow: /"])
        except httpx.HTTPError as error:
            error_request = getattr(error, "request", None)
            if error_request is not None and self._origin(str(error_request.url)) != origin:
                self._robots[origin] = None
                return None
            parser.parse(["User-agent: *", "Disallow: /"])
        else:
            parser.parse(["User-agent: *", "Disallow: /"])
        self._robots[origin] = parser
        return parser

    def allowed(self, url: str) -> bool:
        self._check_destination(httpx.URL(url))
        parser = self._robots_parser(url)
        return parser is None or parser.can_fetch(USER_AGENT, url)

    def _send(self, request: httpx.Request, *, check_robots: bool) -> httpx.Response:
        for _ in range(self.client.max_redirects + 1):
            self._check_destination(request.url)
            url = str(request.url)
            if check_robots and not self.allowed(url):
                raise RobotsDeniedError(f"robots.txt disallows {url}")
            self._throttle(url)
            response = self.client.send(request, stream=True)
            if response.next_request is None:
                return response
            response.close()
            request = response.next_request
        raise httpx.TooManyRedirects("Exceeded maximum allowed redirects", request=request)

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        json: object | None = None,
        check_robots: bool = True,
        stream: bool = False,
    ) -> httpx.Response:
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                request = self.client.build_request(method, url, headers=headers, json=json)
                response = self._send(request, check_robots=check_robots)
                if response.status_code not in {429, 500, 502, 503, 504}:
                    try:
                        response.raise_for_status()
                        if not stream:
                            response.read()
                    except BaseException:
                        response.close()
                        raise
                    return response
                response.close()
                retry_after = response.headers.get("Retry-After")
                if retry_after:
                    try:
                        wait = float(retry_after)
                    except ValueError:
                        wait = max(
                            0.0, parsedate_to_datetime(retry_after).timestamp() - time.time()
                        )
                else:
                    wait = min(2**attempt, 30)
                time.sleep(wait)
                last_error = httpx.HTTPStatusError(
                    f"retryable status {response.status_code}",
                    request=response.request,
                    response=response,
                )
            except (httpx.TimeoutException, httpx.NetworkError) as error:
                last_error = error
                if attempt < self.retries:
                    time.sleep(min(2**attempt, 30))
        assert last_error is not None
        raise last_error

    def get(self, url: str, *, check_robots: bool = True) -> httpx.Response:
        return self.request("GET", url, check_robots=check_robots)
