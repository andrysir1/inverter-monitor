from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


class GatewayError(RuntimeError):
    pass


class GatewayConnectionError(GatewayError):
    pass


class GatewayResponseError(GatewayError):
    pass


class GatewayCapabilityError(GatewayError):
    pass


@dataclass(frozen=True)
class GatewayInfo:

    gateway_id: str

    gateway_type: str

    manufacturer: Optional[str] = None

    model: Optional[str] = None

    firmware_version: Optional[str] = None

    hardware_version: Optional[str] = None

    serial_number: Optional[str] = None

    provider_id: Optional[str] = None

    transport_id: Optional[str] = None

    connection_type: Optional[str] = None

    device_connection_type: Optional[str] = None

    integrated: Optional[bool] = None

    online: Optional[bool] = None

    supported_protocols: List[str] = field(
        default_factory=list
    )

    connection_parameters: Dict[str, Any] = field(
        default_factory=dict
    )

    metadata: Dict[str, Any] = field(
        default_factory=dict
    )


@dataclass(frozen=True)
class GatewayDevice:

    device_id: str

    gateway_id: str

    device_type: Optional[str] = None

    device_address: Optional[str] = None

    device_code: Optional[str] = None

    manufacturer: Optional[str] = None

    model: Optional[str] = None

    serial_number: Optional[str] = None

    firmware_version: Optional[str] = None

    protocol_hint: Optional[str] = None

    online: Optional[bool] = None

    connection_parameters: Dict[str, Any] = field(
        default_factory=dict
    )

    metadata: Dict[str, Any] = field(
        default_factory=dict
    )


class Gateway(ABC):

    gateway_adapter_id = ""

    gateway_adapter_name = ""

    gateway_adapter_version = "1.0.0"

    @abstractmethod
    async def connect(self) -> None:
        pass

    @abstractmethod
    async def disconnect(self) -> None:
        pass

    @abstractmethod
    async def test_connection(
        self
    ) -> Dict[str, Any]:
        pass

    @abstractmethod
    async def get_gateway_info(
        self
    ) -> GatewayInfo:
        pass

    async def discover_devices(
        self
    ) -> List[GatewayDevice]:

        raise GatewayCapabilityError(
            "Device discovery not supported"
        )

    @abstractmethod
    async def exchange(
        self,
        device: GatewayDevice,
        payload: bytes
    ) -> bytes:
        pass

    def validate_gateway(
        self,
        gateway: GatewayInfo
    ) -> None:

        if not isinstance(
            gateway,
            GatewayInfo
        ):

            raise GatewayError(
                "Invalid gateway information"
            )

        if (
            not isinstance(gateway.gateway_id, str)
            or not gateway.gateway_id.strip()
        ):

            raise GatewayError(
                "Gateway ID missing"
            )

        if (
            not isinstance(gateway.gateway_type, str)
            or not gateway.gateway_type.strip()
        ):

            raise GatewayError(
                "Gateway type missing"
            )

    def validate_device(
        self,
        device: GatewayDevice,
        gateway: GatewayInfo
    ) -> None:

        self.validate_gateway(gateway)

        if not isinstance(
            device,
            GatewayDevice
        ):

            raise GatewayError(
                "Invalid gateway device"
            )

        if (
            not isinstance(device.device_id, str)
            or not device.device_id.strip()
        ):

            raise GatewayError(
                "Device ID missing"
            )

        if device.gateway_id != gateway.gateway_id:

            raise GatewayError(
                "Device gateway mismatch"
            )

    def validate_payload(
        self,
        payload: bytes
    ) -> None:

        if not isinstance(payload, bytes):

            raise GatewayError(
                "Invalid gateway payload type"
            )

        if not payload:

            raise GatewayError(
                "Empty gateway payload"
            )

    def get_capabilities(self):

        return {

            "cloud_connection": None,

            "local_connection": None,

            "device_discovery": False,

            "gateway_information": False,

            "firmware_information": False,

            "connection_status": False,

            "binary_exchange": False,

            "multiple_devices": None,

            "multiple_protocols": None,

            "integrated_gateway": None,

            "device_control": False,

            "automatic_reconnect": False
        }

    def get_adapter_info(self):

        return {

            "gateway_adapter_id":
                self.gateway_adapter_id,

            "gateway_adapter_name":
                self.gateway_adapter_name,

            "gateway_adapter_version":
                self.gateway_adapter_version,

            "capabilities":
                self.get_capabilities()
        }
