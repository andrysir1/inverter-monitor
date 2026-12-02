import asyncio

from app.devices.base import (
    Device,
    DeviceInfo,
    DeviceConnection,
    DeviceMeasurement,
    DeviceOwnershipError,
    DeviceCapabilityError,
    DeviceConnectionError,
    DeviceResponseError
)

from app.devices.loader import device_loader


class DeviceManager:

    def __init__(self):

        self._devices = {}
        self._connections = {}
        self._locks = {}

        self._lock = asyncio.Lock()

        self._closing = False

    def validate_identifier(self, value, name):

        if not isinstance(value, str):

            raise DeviceCapabilityError(
                f"Invalid {name}"
            )

        if not value.strip():

            raise DeviceCapabilityError(
                f"Missing {name}"
            )

    def make_key(self, user_id, device_id):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        self.validate_identifier(
            device_id,
            "device ID"
        )

        return user_id, device_id

    def get_registered_device(
        self,
        user_id,
        device_id
    ):

        key = self.make_key(
            user_id,
            device_id
        )

        device = self._devices.get(key)

        if device is None:

            raise DeviceOwnershipError(
                "Device unavailable"
            )

        return device

    async def validate_registered_owner(
        self,
        device,
        user_id,
        device_id
    ):

        info = await device.get_device_info()

        device.validate_ownership(
            info,
            user_id
        )

        if info.device_id != device_id:

            raise DeviceOwnershipError(
                "Device identity mismatch"
            )

        return info

    async def register_device(
        self,
        user_id,
        adapter_id,
        device_info,
        connection,
        internal_test=False,
        **adapter_parameters
    ):

        if not isinstance(
            device_info,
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

        key = self.make_key(
            user_id,
            device_info.device_id
        )

        if device_info.user_id != user_id:

            raise DeviceOwnershipError(
                "Device ownership mismatch"
            )

        if connection.user_id != user_id:

            raise DeviceOwnershipError(
                "Connection ownership mismatch"
            )

        if connection.device_id != device_info.device_id:

            raise DeviceOwnershipError(
                "Connection device mismatch"
            )

        self.validate_identifier(
            connection.connection_id,
            "connection ID"
        )

        connection_key = (
            user_id,
            connection.connection_id
        )

        async with self._lock:

            if self._closing:

                raise DeviceConnectionError(
                    "Device manager is closing"
                )

            if key in self._devices:

                raise DeviceCapabilityError(
                    "Device already registered"
                )

            if connection_key in self._connections:

                raise DeviceCapabilityError(
                    "Connection already registered"
                )

            device = device_loader.create_device(
                adapter_id=adapter_id,
                device=device_info,
                connection=connection,
                user_id=user_id,
                internal_test=internal_test,
                **adapter_parameters
            )

            if not isinstance(device, Device):

                raise DeviceCapabilityError(
                    "Invalid device adapter"
                )

            device.validate_ownership(
                device_info,
                user_id
            )

            device.validate_connection(
                device_info,
                connection
            )

            info = await self.validate_registered_owner(
                device,
                user_id,
                device_info.device_id
            )

            self._devices[key] = device

            self._connections[
                connection_key
            ] = key

            self._locks[key] = asyncio.Lock()

        return info

    async def get_device_info(
        self,
        user_id,
        device_id
    ):

        key = self.make_key(
            user_id,
            device_id
        )

        async with self._lock:

            device = self.get_registered_device(
                user_id,
                device_id
            )

            lock = self._locks[key]

        async with lock:

            if self._devices.get(key) is not device:

                raise DeviceOwnershipError(
                    "Device unavailable"
                )

            return await self.validate_registered_owner(
                device,
                user_id,
                device_id
            )

    async def list_devices(self, user_id):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        async with self._lock:

            device_ids = [
                device_id
                for owner_id, device_id
                in self._devices
                if owner_id == user_id
            ]

        result = []

        for device_id in device_ids:

            try:

                info = await self.get_device_info(
                    user_id,
                    device_id
                )

                result.append(info)

            except DeviceOwnershipError:

                continue

        return result

    async def execute_operation(
        self,
        user_id,
        device_id,
        operation
    ):

        allowed_operations = (
            "connect",
            "disconnect",
            "verify",
            "read",
            "get_status"
        )

        if operation not in allowed_operations:

            raise DeviceCapabilityError(
                "Operation not allowed"
            )

        key = self.make_key(
            user_id,
            device_id
        )

        async with self._lock:

            if self._closing:

                raise DeviceConnectionError(
                    "Device manager is closing"
                )

            device = self.get_registered_device(
                user_id,
                device_id
            )

            lock = self._locks[key]

        async with lock:

            if self._devices.get(key) is not device:

                raise DeviceOwnershipError(
                    "Device unavailable"
                )

            if self._closing:

                raise DeviceConnectionError(
                    "Device manager is closing"
                )

            info = await self.validate_registered_owner(
                device,
                user_id,
                device_id
            )

            method = getattr(
                device,
                operation
            )

            result = await method()

            if operation == "read":

                if not isinstance(
                    result,
                    DeviceMeasurement
                ):

                    raise DeviceResponseError(
                        "Invalid measurement result"
                    )

                if result.user_id != user_id:

                    raise DeviceOwnershipError(
                        "Measurement ownership mismatch"
                    )

                if result.device_id != device_id:

                    raise DeviceOwnershipError(
                        "Measurement device mismatch"
                    )

                device.validate_measurement(
                    info,
                    result
                )

            return result

    async def connect_device(
        self,
        user_id,
        device_id
    ):

        return await self.execute_operation(
            user_id,
            device_id,
            "connect"
        )

    async def disconnect_device(
        self,
        user_id,
        device_id
    ):

        return await self.execute_operation(
            user_id,
            device_id,
            "disconnect"
        )

    async def verify_device(
        self,
        user_id,
        device_id
    ):

        return await self.execute_operation(
            user_id,
            device_id,
            "verify"
        )

    async def read_device(
        self,
        user_id,
        device_id
    ):

        return await self.execute_operation(
            user_id,
            device_id,
            "read"
        )

    async def get_device_status(
        self,
        user_id,
        device_id
    ):

        return await self.execute_operation(
            user_id,
            device_id,
            "get_status"
        )

    async def unregister_device(
        self,
        user_id,
        device_id
    ):

        key = self.make_key(
            user_id,
            device_id
        )

        async with self._lock:

            device = self.get_registered_device(
                user_id,
                device_id
            )

            lock = self._locks[key]

        async with lock:

            if self._devices.get(key) is not device:

                raise DeviceOwnershipError(
                    "Device unavailable"
                )

            await self.validate_registered_owner(
                device,
                user_id,
                device_id
            )

            disconnect_error = False

            try:

                await device.disconnect()

            except Exception:

                disconnect_error = True

            async with self._lock:

                if self._devices.get(key) is not device:

                    raise DeviceOwnershipError(
                        "Device unavailable"
                    )

                self._devices.pop(
                    key,
                    None
                )

                connection_keys = [
                    connection_key
                    for connection_key, device_key
                    in self._connections.items()
                    if device_key == key
                ]

                for connection_key in connection_keys:

                    self._connections.pop(
                        connection_key,
                        None
                    )

                self._locks.pop(
                    key,
                    None
                )

            if disconnect_error:

                raise DeviceConnectionError(
                    "Device removed but disconnect failed"
                )

        return True

    async def get_user_summary(self, user_id):

        devices = await self.list_devices(
            user_id
        )

        connected = 0
        verified = 0
        online = 0
        unknown = 0
        offline = 0

        for device in devices:

            try:

                status = await self.get_device_status(
                    user_id,
                    device.device_id
                )

                if status.connected:
                    connected += 1

                if status.verified:
                    verified += 1

                if status.online is True:

                    online += 1

                elif status.online is False:

                    offline += 1

                else:

                    unknown += 1

            except Exception:

                unknown += 1

        return {

            "registered_devices": len(devices),

            "connected_devices": connected,

            "verified_devices": verified,

            "online_devices": online,

            "offline_devices": offline,

            "unknown_status_devices": unknown
        }

    async def shutdown(self):

        async with self._lock:

            self._closing = True

            keys = list(
                self._devices.keys()
            )

        removed = 0
        errors = 0

        for user_id, device_id in keys:

            try:

                await self.unregister_device(
                    user_id,
                    device_id
                )

                removed += 1

            except Exception:

                errors += 1

        return {

            "removed_devices": removed,

            "disconnect_errors": errors
        }


device_manager = DeviceManager()
