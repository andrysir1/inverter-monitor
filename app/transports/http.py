import asyncio
import time

from urllib.parse import urlsplit

import httpx

from app.transports.base import (
    Transport,
    TransportEndpoint,
    TransportRequest,
    TransportResponse,
    TransportError,
    TransportConnectionError,
    TransportTimeoutError,
    TransportResponseError
)


class HTTPTransport(Transport):

    transport_id = "http"
    transport_name = "HTTP / HTTPS"
    transport_version = "1.0.0"

    def __init__(
        self,
        endpoint: TransportEndpoint
    ):

        self.validate_endpoint(endpoint)

        self.endpoint = endpoint

        self.url = endpoint.parameters.get("url")

        self.allow_http = (
            endpoint.parameters.get(
                "allow_http", False
            ) is True
        )

        self.validate_url(self.url)

        self.client = None

        self.lock = asyncio.Lock()

    def validate_url(self, url):

        if not isinstance(url, str):

            raise TransportConnectionError(
                "Invalid HTTP endpoint"
            )

        try:

            parsed = urlsplit(url)

            hostname = parsed.hostname

            port = parsed.port

        except ValueError:

            raise TransportConnectionError(
                "Invalid HTTP endpoint"
            ) from None

        if parsed.scheme not in ("http", "https"):

            raise TransportConnectionError(
                "Unsupported HTTP scheme"
            )

        if (
            parsed.scheme == "http"
            and not self.allow_http
        ):

            raise TransportConnectionError(
                "Unencrypted HTTP disabled"
            )

        if not hostname:

            raise TransportConnectionError(
                "HTTP hostname missing"
            )

        if (
            parsed.username is not None
            or parsed.password is not None
        ):

            raise TransportConnectionError(
                "Credentials in endpoint prohibited"
            )

        if parsed.query or parsed.fragment:

            raise TransportConnectionError(
                "Endpoint must not contain query or fragment"
            )

    async def _connect(self):

        if (
            self.client is not None
            and not self.client.is_closed
        ):

            return

        self.client = httpx.AsyncClient(

            timeout=20.0,

            verify=True,

            follow_redirects=False,

            trust_env=False,

            limits=httpx.Limits(
                max_connections=2,
                max_keepalive_connections=1,
                keepalive_expiry=30.0
            )
        )

    async def connect(self):

        async with self.lock:

            await self._connect()

    async def disconnect(self):

        async with self.lock:

            if self.client is not None:

                try:

                    await self.client.aclose()

                finally:

                    self.client = None

    async def _send(
        self,
        method,
        params,
        headers,
        content,
        timeout
    ):

        await self._connect()

        started = time.monotonic()

        try:

            response = await asyncio.wait_for(

                self.client.request(
                    method=method,
                    url=self.url,
                    params=params,
                    headers=headers,
                    content=content,
                    timeout=timeout
                ),

                timeout=timeout
            )

        except (
            asyncio.TimeoutError,
            httpx.TimeoutException
        ):

            raise TransportTimeoutError(
                "HTTP request timeout"
            ) from None

        except httpx.RequestError:

            raise TransportConnectionError(
                "HTTP connection failed"
            ) from None

        except (
            ValueError,
            TypeError
        ):

            raise TransportError(
                "Invalid HTTP request parameters"
            ) from None

        elapsed = round(
            (time.monotonic() - started) * 1000
        )

        return response, elapsed

    async def exchange(
        self,
        request: TransportRequest
    ) -> TransportResponse:

        self.validate_request(request)

        method = request.metadata.get(
            "method", "POST"
        )

        if not isinstance(method, str):

            raise TransportError(
                "Invalid HTTP method"
            )

        method = method.upper()

        if method not in (
            "GET",
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
            "HEAD",
            "OPTIONS"
        ):

            raise TransportError(
                "Unsupported HTTP method"
            )

        headers = request.metadata.get(
            "headers", {}
        )

        if not isinstance(headers, dict):

            raise TransportError(
                "Invalid HTTP headers"
            )

        params = request.metadata.get(
            "params", {}
        )

        if not isinstance(params, dict):

            raise TransportError(
                "Invalid HTTP parameters"
            )

        if method in ("GET", "HEAD"):

            raise TransportError(
                "Use request_http for bodyless requests"
            )

        return await self.request_http(

            method=method,

            params=params,

            headers=headers,

            content=request.payload,

            timeout=request.timeout_seconds
        )

    async def request_http(
        self,
        method="GET",
        params=None,
        headers=None,
        content=None,
        timeout=20.0
    ) -> TransportResponse:

        if not isinstance(method, str):

            raise TransportError(
                "Invalid HTTP method"
            )

        method = method.upper()

        if method not in (
            "GET",
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
            "HEAD",
            "OPTIONS"
        ):

            raise TransportError(
                "Unsupported HTTP method"
            )

        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not 0 < timeout <= 300
        ):

            raise TransportError(
                "Invalid HTTP timeout"
            )

        if (
            content is not None
            and not isinstance(content, bytes)
        ):

            raise TransportError(
                "Invalid HTTP content"
            )

        if (
            method in ("GET", "HEAD")
            and content
        ):

            raise TransportError(
                "Unexpected HTTP request body"
            )

        async with self.lock:

            response, elapsed = await self._send(

                method=method,

                params=params,

                headers=headers,

                content=content,

                timeout=timeout
            )

        if not 200 <= response.status_code < 300:

            raise TransportResponseError(
                f"HTTP status: {response.status_code}"
            )

        return TransportResponse(

            payload=response.content,

            elapsed_ms=elapsed,

            metadata={

                "status_code":
                    response.status_code,

                "content_type":
                    response.headers.get(
                        "content-type", ""
                    )
            }
        )

    async def test_connection(self):

        async with self.lock:

            response, elapsed = await self._send(

                method="HEAD",

                params=None,

                headers=None,

                content=None,

                timeout=10.0
            )

        return {

            "transport_id": self.transport_id,

            "reachable": True,

            "status_code": response.status_code,

            "elapsed_ms": elapsed,

            "encrypted":
                urlsplit(self.url).scheme == "https"
        }

    def get_capabilities(self):

        return {

            "request_response": True,

            "binary_exchange": True,

            "persistent_connection": True,

            "streaming": False,

            "publish_subscribe": False,

            "encryption":
                urlsplit(self.url).scheme == "https",

            "authentication": True,

            "automatic_reconnect": False,

            "local_connection": True,

            "remote_connection": True
        }
