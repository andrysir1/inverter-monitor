from dataclasses import replace

from app.clouds.base import (
    CloudProvider,
    CloudDevice,
    CloudError
)

from app.gateways.base import (
    Gateway,
    GatewayInfo,
    GatewayDevice,
    GatewayError,
    GatewayConnectionError,
    GatewayResponseError,
    GatewayCapabilityError
)


class CloudGateway(Gateway):

    gateway_adapter_id = "cloud"

    gateway_adapter_name = "Cloud Gateway"

    gateway_adapter_version = "1.0.0"

    def __init__(
        self,
        gateway: GatewayInfo,
        provider: CloudProvider
    ):

        self.validate_gateway(gateway)

        if not isinstance(provider, CloudProvider):

            raise GatewayConnectionError(
                "Invalid cloud provider"
            )

        if (
            gateway.provider_id is not None
            and gateway.provider_id != provider.provider_id
        ):

            raise GatewayConnectionError(
                "Gateway provider mismatch"
            )

        self.gateway = gateway

        self.provider = provider

        self.connected = False

        self.devices = {}

    async def connect(self):

        try:

            await self.provider.authenticate()

        except CloudError:

            self.connected = False

            raise GatewayConnectionError(
                "Cloud gateway authorization failed"
            ) from None

        self.connected = True

    async def disconnect(self):

        self.connected = False

    async def test_connection(self):

        try:

            result = await self.provider.test_connection()

        except CloudError:

            self.connected = False

            raise GatewayConnectionError(
                "Cloud gateway connection failed"
            ) from None

        self.connected = True

        return {

            "gateway_id":
                self.gateway.gateway_id,

            "provider_id":
                self.provider.provider_id,

            "cloud_connection": True,

            "gateway_online":
                self.gateway.online,

            "cloud_result": result
        }

    async def get_gateway_info(self):

        return replace(

            self.gateway,

            provider_id=self.provider.provider_id
        )

    def register_device(
        self,
        device: GatewayDevice,
        cloud_device: CloudDevice
    ):

        self.validate_device(
            device,
            self.gateway
        )

        self.provider.validate_device(
            cloud_device
        )

        if device.device_id != cloud_device.device_id:

            raise GatewayError(
                "Cloud device ID mismatch"
            )

        if (
            cloud_device.gateway_id is not None
            and cloud_device.gateway_id
            != self.gateway.gateway_id
        ):

            raise GatewayError(
                "Cloud device gateway mismatch"
            )

        if device.device_id in self.devices:

            raise GatewayError(
                "Gateway device already registered"
            )

        self.devices[device.device_id] = {

            "device": device,

            "cloud_device": cloud_device
        }

    def unregister_device(
        self,
        device_id: str
    ):

        return (
            self.devices.pop(
                device_id,
                None
            ) is not None
        )

    def get_registered_devices(self):

        return [

            entry["device"]

            for entry in self.devices.values()
        ]

    def get_cloud_device(
        self,
        device_id: str
    ):

        entry = self.devices.get(device_id)

        if entry is None:

            raise GatewayError(
                "Gateway device not registered"
            )

        return entry["cloud_device"]

    def convert_device(
        self,
        cloud_device: CloudDevice
    ):

        self.provider.validate_device(
            cloud_device
        )

        if (
            cloud_device.gateway_id
            != self.gateway.gateway_id
        ):

            raise GatewayError(
                "Cloud device gateway mismatch"
            )

        return GatewayDevice(

            device_id=cloud_device.device_id,

            gateway_id=self.gateway.gateway_id,

            device_type=cloud_device.device_type,

            device_address=(
                str(cloud_device.device_address)

                if cloud_device.device_address
                is not None

                else None
            ),

            device_code=(
                str(cloud_device.device_code)

                if cloud_device.device_code
                is not None

                else None
            ),

            manufacturer=cloud_device.manufacturer,

            model=cloud_device.model,

            serial_number=cloud_device.sn or None,

            firmware_version=(
                cloud_device.firmware_version
            ),

            protocol_hint=cloud_device.protocol_hint,

            online=cloud_device.online,

            connection_parameters=dict(
                cloud_device.connection_parameters
            ),

            metadata=dict(
                cloud_device.metadata
            )
        )

    async def discover_devices(self):

        try:

            cloud_devices = (
                await self.provider.discover_devices()
            )

        except NotImplementedError:

            raise GatewayCapabilityError(
                "Cloud device discovery unavailable"
            ) from None

        except CloudError:

            raise GatewayConnectionError(
                "Cloud device discovery failed"
            ) from None

        if not isinstance(cloud_devices, list):

            raise GatewayResponseError(
                "Invalid cloud device list"
            )

        discovered = []

        for cloud_device in cloud_devices:

            if not isinstance(
                cloud_device,
                CloudDevice
            ):

                raise GatewayResponseError(
                    "Invalid discovered device"
                )

            if (
                cloud_device.gateway_id
                != self.gateway.gateway_id
            ):

                continue

            device = self.convert_device(
                cloud_device
            )

            discovered.append(device)

        return discovered

    async def exchange(
        self,
        device: GatewayDevice,
        payload: bytes
    ) -> bytes:

        self.validate_device(
            device,
            self.gateway
        )

        self.validate_payload(payload)

        entry = self.devices.get(
            device.device_id
        )

        if entry is None:

            raise GatewayError(
                "Gateway device not registered"
            )

        if device != entry["device"]:

            raise GatewayError(
                "Registered device mismatch"
            )

        cloud_device = entry["cloud_device"]

        if not self.connected:

            await self.connect()

        try:

            response = await self.provider.exchange(

                cloud_device,

                payload
            )

        except CloudError:

            raise GatewayConnectionError(
                "Cloud gateway exchange failed"
            ) from None

        if not isinstance(response, bytes):

            raise GatewayResponseError(
                "Invalid gateway response type"
            )

        if not response:

            raise GatewayResponseError(
                "Empty gateway response"
            )

        return response

    def get_capabilities(self):

        provider_capabilities = (
            self.provider.get_capabilities()
        )

        return {

            "cloud_connection": True,

            "local_connection": False,

            "device_discovery":
                provider_capabilities.get(
                    "device_discovery", False
                ),

            "gateway_information": True,

            "firmware_information":
                self.gateway.firmware_version
                is not None,

            "connection_status":
                self.gateway.online is not None,

            "binary_exchange":
                provider_capabilities.get(
                    "binary_exchange", False
                ),

            "multiple_devices":
                provider_capabilities.get(
                    "multiple_devices"
                ),

            "multiple_protocols": None,

            "integrated_gateway":
                self.gateway.integrated,

            "device_control": False,

            "automatic_reconnect": False
        }
