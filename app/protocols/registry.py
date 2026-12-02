from typing import Dict, List, Any

from app.protocols.base import (
    DeviceProtocol,
    ProtocolCompatibilityError
)


class ProtocolRegistry:

    def __init__(self):

        self._protocols: Dict[
            str, DeviceProtocol
        ] = {}

    def register(
        self,
        protocol: DeviceProtocol
    ) -> None:

        if not isinstance(protocol, DeviceProtocol):

            raise ProtocolCompatibilityError(
                "Invalid protocol implementation"
            )

        protocol_id = protocol.protocol_id

        if (
            not isinstance(protocol_id, str)
            or not protocol_id
            or protocol_id != protocol_id.strip().lower()
        ):

            raise ProtocolCompatibilityError(
                "Invalid protocol ID"
            )

        if not protocol.protocol_name:

            raise ProtocolCompatibilityError(
                "Protocol name missing"
            )

        if not protocol.protocol_version:

            raise ProtocolCompatibilityError(
                "Protocol version missing"
            )

        if protocol_id in self._protocols:

            raise ProtocolCompatibilityError(
                f"Protocol already registered: {protocol_id}"
            )

        self._protocols[protocol_id] = protocol

    def get(
        self,
        protocol_id: str
    ) -> DeviceProtocol:

        protocol_id = protocol_id.strip().lower()

        protocol = self._protocols.get(
            protocol_id
        )

        if protocol is None:

            raise ProtocolCompatibilityError(
                f"Unsupported protocol: {protocol_id}"
            )

        return protocol

    def exists(
        self,
        protocol_id: str
    ) -> bool:

        return (
            protocol_id.strip().lower()
            in self._protocols
        )

    def list_protocols(
        self
    ) -> List[Dict[str, Any]]:

        return [
            self._protocols[protocol_id]
            .get_protocol_info()

            for protocol_id in sorted(
                self._protocols
            )
        ]

    def get_capabilities(
        self,
        protocol_id: str
    ) -> Dict[str, Any]:

        protocol = self.get(protocol_id)

        return protocol.get_capabilities()

    def count(self) -> int:

        return len(self._protocols)


protocol_registry = ProtocolRegistry()
