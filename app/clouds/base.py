from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any


@dataclass(frozen=True)
class CloudDevice:

    provider: str
    device_id: str

    pn: str = ""
    sn: str = ""

    device_code: Optional[int] = None
    device_address: Optional[int] = None

    name: Optional[str] = None
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    firmware_version: Optional[str] = None

    online: Optional[bool] = None

    device_type: Optional[str] = None

    gateway_id: Optional[str] = None
    gateway_type: Optional[str] = None
    gateway_manufacturer: Optional[str] = None
    gateway_model: Optional[str] = None
    gateway_firmware: Optional[str] = None

    transport_id: Optional[str] = None
    connection_type: Optional[str] = None

    protocol_hint: Optional[str] = None

    connection_parameters: Dict[str, Any] = field(
        default_factory=dict
    )

    metadata: Dict[str, Any] = field(
        default_factory=dict
    )


class CloudError(RuntimeError):
    pass


class CloudAuthenticationError(CloudError):
    pass


class CloudConnectionError(CloudError):
    pass


class CloudResponseError(CloudError):
    pass


class CloudCapabilityError(CloudError):
    pass


class CloudProvider(ABC):

    provider_id = ""
    provider_name = ""
    provider_version = "1.0.0"

    @abstractmethod
    async def authenticate(self) -> None:
        pass

    @abstractmethod
    async def test_connection(self) -> Dict[str, Any]:
        pass

    @abstractmethod
    async def discover_devices(self) -> List[CloudDevice]:
        pass

    @abstractmethod
    async def exchange(
        self,
        device: CloudDevice,
        payload: bytes
    ) -> bytes:
        pass

    @abstractmethod
    async def close(self) -> None:
        pass

    async def read_device(
        self,
        device: CloudDevice,
        command: str
    ) -> str:

        raise CloudCapabilityError(
            "Direct command execution disabled"
        )

    def validate_device(self, device: CloudDevice):

        if not isinstance(device, CloudDevice):

            raise CloudResponseError(
                "Invalid device object"
            )

        if device.provider != self.provider_id:

            raise CloudResponseError(
                "Cloud provider mismatch"
            )

        if (
            not isinstance(device.device_id, str)
            or not device.device_id.strip()
        ):

            raise CloudResponseError(
                "Device ID missing"
            )

    def validate_payload(self, payload: bytes):

        if not isinstance(payload, bytes):

            raise CloudResponseError(
                "Invalid payload type"
            )

        if not payload:

            raise CloudResponseError(
                "Empty payload"
            )

    def get_capabilities(self):

        return {
            "authentication": True,
            "connection_test": True,
            "device_discovery": False,
            "gateway_discovery": False,
            "binary_exchange": False,
            "live_monitoring": False,
            "historical_data": False,
            "device_control": False,
            "multiple_devices": None,
            "multiple_gateways": None
        }

    def get_provider_info(self):

        return {
            "provider_id": self.provider_id,
            "provider_name": self.provider_name,
            "provider_version": self.provider_version,
            "capabilities": self.get_capabilities()
        }
