from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, Optional


class TransportError(RuntimeError):
    pass


class TransportConnectionError(TransportError):
    pass


class TransportTimeoutError(TransportError):
    pass


class TransportResponseError(TransportError):
    pass


class TransportCapabilityError(TransportError):
    pass


@dataclass(frozen=True)
class TransportEndpoint:

    transport_id: str
    endpoint_id: str

    parameters: Dict[str, Any] = field(
        default_factory=dict
    )

    metadata: Dict[str, Any] = field(
        default_factory=dict
    )


@dataclass(frozen=True)
class TransportRequest:

    payload: bytes

    timeout_seconds: float = 20.0

    metadata: Dict[str, Any] = field(
        default_factory=dict
    )


@dataclass(frozen=True)
class TransportResponse:

    payload: bytes

    elapsed_ms: Optional[int] = None

    metadata: Dict[str, Any] = field(
        default_factory=dict
    )


class Transport(ABC):

    transport_id = ""
    transport_name = ""
    transport_version = "1.0.0"

    @abstractmethod
    async def connect(self) -> None:
        pass

    @abstractmethod
    async def disconnect(self) -> None:
        pass

    @abstractmethod
    async def exchange(
        self,
        request: TransportRequest
    ) -> TransportResponse:
        pass

    @abstractmethod
    async def test_connection(
        self
    ) -> Dict[str, Any]:
        pass

    def validate_endpoint(
        self,
        endpoint: TransportEndpoint
    ) -> None:

        if not isinstance(
            endpoint,
            TransportEndpoint
        ):

            raise TransportConnectionError(
                "Invalid transport endpoint"
            )

        if endpoint.transport_id != self.transport_id:

            raise TransportConnectionError(
                "Transport type mismatch"
            )

        if (
            not isinstance(endpoint.endpoint_id, str)
            or not endpoint.endpoint_id.strip()
        ):

            raise TransportConnectionError(
                "Transport endpoint ID missing"
            )

    def validate_request(
        self,
        request: TransportRequest
    ) -> None:

        if not isinstance(
            request,
            TransportRequest
        ):

            raise TransportError(
                "Invalid transport request"
            )

        if not isinstance(request.payload, bytes):

            raise TransportError(
                "Invalid transport payload type"
            )

        if not request.payload:

            raise TransportError(
                "Empty transport payload"
            )

        timeout = request.timeout_seconds

        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not 0 < timeout <= 300
        ):

            raise TransportError(
                "Invalid transport timeout"
            )

    def validate_response(
        self,
        response: TransportResponse
    ) -> None:

        if not isinstance(
            response,
            TransportResponse
        ):

            raise TransportResponseError(
                "Invalid transport response"
            )

        if not isinstance(response.payload, bytes):

            raise TransportResponseError(
                "Invalid response payload type"
            )

        if not response.payload:

            raise TransportResponseError(
                "Empty transport response"
            )

    def get_capabilities(self):

        return {
            "request_response": True,
            "binary_exchange": True,
            "persistent_connection": None,
            "streaming": False,
            "publish_subscribe": False,
            "encryption": None,
            "authentication": None,
            "automatic_reconnect": False,
            "local_connection": None,
            "remote_connection": None
        }

    def get_transport_info(self):

        return {
            "transport_id": self.transport_id,
            "transport_name": self.transport_name,
            "transport_version": self.transport_version,
            "capabilities": self.get_capabilities()
        }
