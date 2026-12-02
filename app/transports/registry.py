import re

from typing import Dict, List, Any, Type

from app.transports.base import (
    Transport,
    TransportEndpoint,
    TransportCapabilityError
)


class TransportRegistry:

    def __init__(self):

        self._transports: Dict[
            str, Type[Transport]
        ] = {}

    def register(
        self,
        transport_class: Type[Transport]
    ) -> None:

        if (
            not isinstance(transport_class, type)
            or not issubclass(
                transport_class,
                Transport
            )
        ):

            raise TransportCapabilityError(
                "Invalid transport implementation"
            )

        transport_id = transport_class.transport_id

        if (
            not isinstance(transport_id, str)
            or not re.fullmatch(
                r"[a-z][a-z0-9_]*",
                transport_id
            )
        ):

            raise TransportCapabilityError(
                "Invalid transport ID"
            )

        if not transport_class.transport_name:

            raise TransportCapabilityError(
                "Transport name missing"
            )

        if not transport_class.transport_version:

            raise TransportCapabilityError(
                "Transport version missing"
            )

        if getattr(
            transport_class,
            "__abstractmethods__",
            None
        ):

            raise TransportCapabilityError(
                "Incomplete transport implementation"
            )

        if transport_id in self._transports:

            raise TransportCapabilityError(
                f"Transport already registered: "
                f"{transport_id}"
            )

        self._transports[transport_id] = (
            transport_class
        )

    def get(
        self,
        transport_id: str
    ) -> Type[Transport]:

        if not isinstance(transport_id, str):

            raise TransportCapabilityError(
                "Invalid transport ID"
            )

        transport_id = (
            transport_id.strip().lower()
        )

        transport_class = self._transports.get(
            transport_id
        )

        if transport_class is None:

            raise TransportCapabilityError(
                f"Unsupported transport: "
                f"{transport_id}"
            )

        return transport_class

    def exists(
        self,
        transport_id: str
    ) -> bool:

        if not isinstance(transport_id, str):

            return False

        return (
            transport_id.strip().lower()
            in self._transports
        )

    def create(
        self,
        endpoint: TransportEndpoint,
        **connection_parameters
    ) -> Transport:

        if not isinstance(
            endpoint,
            TransportEndpoint
        ):

            raise TransportCapabilityError(
                "Invalid transport endpoint"
            )

        transport_class = self.get(
            endpoint.transport_id
        )

        try:

            transport = transport_class(
                endpoint=endpoint,
                **connection_parameters
            )

            transport.validate_endpoint(
                endpoint
            )

        except Exception:

            raise TransportCapabilityError(
                "Cannot initialize transport"
            ) from None

        return transport

    def list_transports(
        self
    ) -> List[Dict[str, Any]]:

        result = []

        for transport_id in sorted(
            self._transports
        ):

            transport_class = self._transports[
                transport_id
            ]

            result.append({

                "transport_id":
                    transport_class.transport_id,

                "transport_name":
                    transport_class.transport_name,

                "transport_version":
                    transport_class.transport_version
            })

        return result

    def count(self) -> int:

        return len(self._transports)


transport_registry = TransportRegistry()
