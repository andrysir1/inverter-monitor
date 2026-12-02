import re

from typing import Dict, List, Any, Type

from app.gateways.base import (
    Gateway,
    GatewayInfo,
    GatewayCapabilityError
)


class GatewayRegistry:

    def __init__(self):

        self._adapters: Dict[
            str, Type[Gateway]
        ] = {}

    def register(
        self,
        adapter_class: Type[Gateway]
    ) -> None:

        if (
            not isinstance(adapter_class, type)
            or not issubclass(
                adapter_class,
                Gateway
            )
        ):

            raise GatewayCapabilityError(
                "Invalid gateway adapter implementation"
            )

        adapter_id = adapter_class.gateway_adapter_id

        if (
            not isinstance(adapter_id, str)
            or not re.fullmatch(
                r"[a-z][a-z0-9_]*",
                adapter_id
            )
        ):

            raise GatewayCapabilityError(
                "Invalid gateway adapter ID"
            )

        if not adapter_class.gateway_adapter_name:

            raise GatewayCapabilityError(
                "Gateway adapter name missing"
            )

        if not adapter_class.gateway_adapter_version:

            raise GatewayCapabilityError(
                "Gateway adapter version missing"
            )

        if getattr(
            adapter_class,
            "__abstractmethods__",
            None
        ):

            raise GatewayCapabilityError(
                "Incomplete gateway adapter implementation"
            )

        if adapter_id in self._adapters:

            raise GatewayCapabilityError(
                f"Gateway adapter already registered: "
                f"{adapter_id}"
            )

        self._adapters[adapter_id] = adapter_class

    def get(
        self,
        adapter_id: str
    ) -> Type[Gateway]:

        if not isinstance(adapter_id, str):

            raise GatewayCapabilityError(
                "Invalid gateway adapter ID"
            )

        adapter_id = adapter_id.strip().lower()

        adapter_class = self._adapters.get(
            adapter_id
        )

        if adapter_class is None:

            raise GatewayCapabilityError(
                f"Unsupported gateway adapter: "
                f"{adapter_id}"
            )

        return adapter_class

    def exists(
        self,
        adapter_id: str
    ) -> bool:

        if not isinstance(adapter_id, str):

            return False

        return (
            adapter_id.strip().lower()
            in self._adapters
        )

    def create(
        self,
        adapter_id: str,
        gateway: GatewayInfo,
        **connection_parameters
    ) -> Gateway:

        if not isinstance(
            gateway,
            GatewayInfo
        ):

            raise GatewayCapabilityError(
                "Invalid gateway information"
            )

        adapter_class = self.get(
            adapter_id
        )

        try:

            adapter = adapter_class(
                gateway=gateway,
                **connection_parameters
            )

            adapter.validate_gateway(
                gateway
            )

        except Exception:

            raise GatewayCapabilityError(
                "Cannot initialize gateway adapter"
            ) from None

        return adapter

    def list_adapters(
        self
    ) -> List[Dict[str, Any]]:

        result = []

        for adapter_id in sorted(
            self._adapters
        ):

            adapter_class = self._adapters[
                adapter_id
            ]

            result.append({

                "gateway_adapter_id":
                    adapter_class.gateway_adapter_id,

                "gateway_adapter_name":
                    adapter_class.gateway_adapter_name,

                "gateway_adapter_version":
                    adapter_class.gateway_adapter_version
            })

        return result

    def count(self) -> int:

        return len(self._adapters)


gateway_registry = GatewayRegistry()
