from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional, List, Dict, Any


@dataclass(frozen=True)
class CloudDevice:

    provider: str
    device_id: str

    pn: str
    sn: str
    device_code: int
    device_address: int

    name: Optional[str] = None
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    firmware_version: Optional[str] = None
    online: Optional[bool] = None


class CloudError(RuntimeError):
    pass


class CloudAuthenticationError(CloudError):
    pass


class CloudConnectionError(CloudError):
    pass


class CloudResponseError(CloudError):
    pass


class CloudProvider(ABC):

    provider_id = ""
    provider_name = ""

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
    async def read_device(
        self,
        device: CloudDevice,
        command: str
    ) -> str:
        pass

    @abstractmethod
    async def close(self) -> None:
        pass

    def validate_device(self, device: CloudDevice):

        if device.provider != self.provider_id:
            raise CloudResponseError(
                "Cloud provider mismatch"
            )

        if not device.device_id:
            raise CloudResponseError(
                "Device ID missing"
            )

    def get_provider_info(self):

        return {
            "provider_id": self.provider_id,
            "provider_name": self.provider_name
        }
