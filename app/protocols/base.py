from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


class ProtocolError(RuntimeError):
    pass


class ProtocolCommandError(ProtocolError):
    pass


class ProtocolResponseError(ProtocolError):
    pass


class ProtocolCompatibilityError(ProtocolError):
    pass


@dataclass(frozen=True)
class ProtocolCommand:

    protocol_id: str
    operation: str
    payload: bytes

    read_only: bool = True

    metadata: Dict[str, Any] = field(
        default_factory=dict
    )


@dataclass
class ProtocolResult:

    protocol_id: str

    values: Dict[str, Any] = field(
        default_factory=dict
    )

    warnings: List[str] = field(
        default_factory=list
    )


@dataclass
class ProtocolVerification:

    protocol_id: str
    compatible: bool

    confidence: Optional[float] = None

    checks: Dict[str, Any] = field(
        default_factory=dict
    )

    errors: List[str] = field(
        default_factory=list
    )

    warnings: List[str] = field(
        default_factory=list
    )


class DeviceProtocol(ABC):

    protocol_id = ""
    protocol_name = ""
    protocol_version = "1.0.0"

    @abstractmethod
    def build_read_commands(
        self,
        connection: Dict[str, Any],
        profile: Dict[str, Any]
    ) -> List[ProtocolCommand]:

        pass

    @abstractmethod
    def validate_command(
        self,
        command: ProtocolCommand,
        connection: Dict[str, Any],
        profile: Dict[str, Any]
    ) -> None:

        pass

    @abstractmethod
    def decode_response(
        self,
        response: bytes,
        command: ProtocolCommand,
        connection: Dict[str, Any],
        profile: Dict[str, Any]
    ) -> ProtocolResult:

        pass

    @abstractmethod
    def verify_response(
        self,
        response: bytes,
        command: ProtocolCommand,
        connection: Dict[str, Any],
        profile: Dict[str, Any]
    ) -> ProtocolVerification:

        pass

    def get_capabilities(self):

        return {
            "reading": True,
            "writing": False,
            "verification": True
        }

    def get_protocol_info(self):

        return {
            "protocol_id": self.protocol_id,
            "protocol_name": self.protocol_name,
            "protocol_version": self.protocol_version,
            "capabilities": self.get_capabilities()
        }
