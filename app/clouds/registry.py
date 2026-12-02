import re

from typing import Dict, List, Any, Type

from app.clouds.base import (
    CloudProvider,
    CloudCapabilityError
)


class CloudRegistry:

    def __init__(self):

        self._providers: Dict[
            str, Type[CloudProvider]
        ] = {}

    def register(
        self,
        provider_class: Type[CloudProvider]
    ) -> None:

        if (
            not isinstance(provider_class, type)
            or not issubclass(
                provider_class,
                CloudProvider
            )
        ):

            raise CloudCapabilityError(
                "Invalid cloud provider implementation"
            )

        provider_id = provider_class.provider_id

        if (
            not isinstance(provider_id, str)
            or not re.fullmatch(
                r"[a-z][a-z0-9_]*",
                provider_id
            )
        ):

            raise CloudCapabilityError(
                "Invalid cloud provider ID"
            )

        if not provider_class.provider_name:

            raise CloudCapabilityError(
                "Cloud provider name missing"
            )

        if not provider_class.provider_version:

            raise CloudCapabilityError(
                "Cloud provider version missing"
            )

        if getattr(
            provider_class,
            "__abstractmethods__",
            None
        ):

            raise CloudCapabilityError(
                "Incomplete cloud provider implementation"
            )

        if provider_id in self._providers:

            raise CloudCapabilityError(
                f"Cloud provider already registered: "
                f"{provider_id}"
            )

        self._providers[provider_id] = provider_class

    def get(
        self,
        provider_id: str
    ) -> Type[CloudProvider]:

        if not isinstance(provider_id, str):

            raise CloudCapabilityError(
                "Invalid cloud provider ID"
            )

        provider_id = provider_id.strip().lower()

        provider_class = self._providers.get(
            provider_id
        )

        if provider_class is None:

            raise CloudCapabilityError(
                f"Unsupported cloud provider: "
                f"{provider_id}"
            )

        return provider_class

    def exists(
        self,
        provider_id: str
    ) -> bool:

        if not isinstance(provider_id, str):

            return False

        return (
            provider_id.strip().lower()
            in self._providers
        )

    def create(
        self,
        provider_id: str,
        **connection_parameters
    ) -> CloudProvider:

        provider_class = self.get(
            provider_id
        )

        try:

            provider = provider_class(
                **connection_parameters
            )

        except Exception:

            raise CloudCapabilityError(
                "Cannot initialize cloud connection"
            ) from None

        return provider

    def list_providers(
        self
    ) -> List[Dict[str, Any]]:

        result = []

        for provider_id in sorted(
            self._providers
        ):

            provider_class = self._providers[
                provider_id
            ]

            result.append({
                "provider_id":
                    provider_class.provider_id,

                "provider_name":
                    provider_class.provider_name,

                "provider_version":
                    provider_class.provider_version
            })

        return result

    def count(self) -> int:

        return len(self._providers)


cloud_registry = CloudRegistry()
