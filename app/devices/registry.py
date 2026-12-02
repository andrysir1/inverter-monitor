import re

from typing import Any, Dict, List, Type

from app.devices.base import (
    Device,
    DeviceInfo,
    DeviceConnection,
    DeviceCapabilityError,
    DeviceOwnershipError
)


class DeviceRegistry:

    def __init__(self):

        self._adapters: Dict[
            str, Type[Device]
        ] = {}

    def register(
        self,
        adapter_class: Type[Device]
    ) -> None:

        if (
            not isinstance(adapter_class, type)
            or not issubclass(
                adapter_class,
                Device
            )
        ):

            raise DeviceCapabilityError(
                "Invalid device adapter implementation"
            )

        adapter_id = adapter_class.device_adapter_id

        if (
            not isinstance(adapter_id, str)
            or not re.fullmatch(
                r"[a-z][a-z0-9_]*",
                adapter_id
            )
        ):

            raise DeviceCapabilityError(
                "Invalid device adapter ID"
            )

        for field in [

            "device_adapter_name",

            "device_adapter_version"
        ]:

            value = getattr(
                adapter_class,
                field,
                None
            )

            if (
                not isinstance(value, str)
                or not value.strip()
            ):

                raise DeviceCapabilityError(
                    f"Invalid adapter field: {field}"
                )

        if getattr(
            adapter_class,
            "__abstractmethods__",
            None
        ):

            raise DeviceCapabilityError(
                "Incomplete device adapter implementation"
            )

        if adapter_id in self._adapters:

            raise DeviceCapabilityError(
                f"Device adapter already registered: "
                f"{adapter_id}"
            )

        self._adapters[adapter_id] = adapter_class

    def get(
        self,
        adapter_id: str
    ) -> Type[Device]:

        if not isinstance(adapter_id, str):

            raise DeviceCapabilityError(
                "Invalid device adapter ID"
            )

        adapter_id = adapter_id.strip().lower()

        adapter_class = self._adapters.get(
            adapter_id
        )

        if adapter_class is None:

            raise DeviceCapabilityError(
                "Unsupported device adapter"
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
        device: DeviceInfo,
        connection: DeviceConnection,
        user_id: str,
        **adapter_parameters
    ) -> Device:

        if not isinstance(
            device,
            DeviceInfo
        ):

            raise DeviceCapabilityError(
                "Invalid device information"
            )

        if not isinstance(
            connection,
            DeviceConnection
        ):

            raise DeviceCapabilityError(
                "Invalid device connection"
            )

        if (
            not isinstance(user_id, str)
            or not user_id.strip()
        ):

            raise DeviceOwnershipError(
                "Invalid user ID"
            )

        if device.user_id != user_id:

            raise DeviceOwnershipError(
                "Device ownership mismatch"
            )

        if connection.user_id != user_id:

            raise DeviceOwnershipError(
                "Connection ownership mismatch"
            )

        if connection.device_id != device.device_id:

            raise DeviceCapabilityError(
                "Connection device mismatch"
            )

        adapter_class = self.get(
            adapter_id
        )

        try:

            adapter = adapter_class(

                device=device,

                connection=connection,

                **adapter_parameters
            )

            adapter.validate_ownership(

                device,

                user_id
            )

            adapter.validate_connection(

                device,

                connection
            )

        except DeviceOwnershipError:

            raise

        except Exception:

            raise DeviceCapabilityError(
                "Cannot initialize device adapter"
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

                "device_adapter_id":
                    adapter_class.device_adapter_id,

                "device_adapter_name":
                    adapter_class.device_adapter_name,

                "device_adapter_version":
                    adapter_class.device_adapter_version
            })

        return result

    def count(self) -> int:

        return len(self._adapters)


device_registry = DeviceRegistry()
