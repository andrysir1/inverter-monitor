from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional
from datetime import datetime, timezone
import math


COLLECTOR_VERSION = "1.0.0"


class CollectorError(RuntimeError):
    pass


class CollectorValidationError(CollectorError):
    pass


class CollectorStateError(CollectorError):
    pass


class PollState(str, Enum):

    WAITING = "waiting"
    QUEUED = "queued"
    POLLING = "polling"
    ONLINE = "online"
    OFFLINE = "offline"
    BACKOFF = "backoff"
    DISABLED = "disabled"
    STOPPED = "stopped"


class PollPriority(int, Enum):

    ACTIVE = 10
    NORMAL = 20
    BACKGROUND = 30
    RETRY = 40


def utc_now() -> datetime:

    return datetime.now(timezone.utc)


def validate_identifier(value: str) -> str:

    if not isinstance(value, str):

        raise CollectorValidationError(
            "Invalid identifier"
        )

    if not value.strip() or len(value) > 256:

        raise CollectorValidationError(
            "Invalid identifier length"
        )

    if value != value.strip():

        raise CollectorValidationError(
            "Invalid identifier whitespace"
        )

    return value


def validate_number(
    value,
    minimum=0,
    maximum=None
) -> float:

    if isinstance(value, bool):

        raise CollectorValidationError(
            "Invalid numeric value"
        )

    if not isinstance(value, (int, float)):

        raise CollectorValidationError(
            "Invalid numeric type"
        )

    value = float(value)

    if not math.isfinite(value):

        raise CollectorValidationError(
            "Non-finite numeric value"
        )

    if value < minimum:

        raise CollectorValidationError(
            "Numeric value below minimum"
        )

    if maximum is not None and value > maximum:

        raise CollectorValidationError(
            "Numeric value above maximum"
        )

    return value


def validate_timestamp(value: datetime) -> datetime:

    if not isinstance(value, datetime):

        raise CollectorValidationError(
            "Invalid timestamp"
        )

    if (
        value.tzinfo is None
        or value.utcoffset() is None
    ):

        raise CollectorValidationError(
            "Timezone required"
        )

    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class DeviceKey:

    user_id: str
    device_id: str

    def __post_init__(self):

        validate_identifier(self.user_id)
        validate_identifier(self.device_id)


@dataclass(frozen=True)
class PollPolicy:

    active_interval: float = 10.0

    inactive_interval: float = 30.0

    minimum_interval: float = 5.0

    request_timeout: float = 25.0

    retry_initial: float = 30.0

    retry_maximum: float = 300.0

    heartbeat_interval: float = 30.0

    presence_timeout: float = 60.0

    change_only: bool = True

    def __post_init__(self):

        for name in (

            "active_interval",
            "inactive_interval",
            "minimum_interval",
            "request_timeout",
            "retry_initial",
            "retry_maximum",
            "heartbeat_interval",
            "presence_timeout"

        ):

            validate_number(
                getattr(self, name),
                minimum=1,
                maximum=86400
            )

        if self.minimum_interval < 5:

            raise CollectorValidationError(
                "Minimum interval below five seconds"
            )

        if self.active_interval < self.minimum_interval:

            raise CollectorValidationError(
                "Active interval below minimum"
            )

        if self.inactive_interval < self.active_interval:

            raise CollectorValidationError(
                "Invalid inactive interval"
            )

        if self.retry_initial < self.minimum_interval:

            raise CollectorValidationError(
                "Invalid initial retry interval"
            )

        if self.retry_maximum < self.retry_initial:

            raise CollectorValidationError(
                "Invalid maximum retry interval"
            )

        if self.heartbeat_interval < self.minimum_interval:

            raise CollectorValidationError(
                "Invalid heartbeat interval"
            )

        if type(self.change_only) is not bool:

            raise CollectorValidationError(
                "Invalid change-only flag"
            )

    def get_interval(
        self,
        user_active: bool,
        device_minimum: float = 5.0
    ) -> float:

        if type(user_active) is not bool:

            raise CollectorValidationError(
                "Invalid presence state"
            )

        device_minimum = validate_number(
            device_minimum,
            minimum=1,
            maximum=86400
        )

        interval = (

            self.active_interval

            if user_active

            else self.inactive_interval
        )

        return max(
            interval,
            self.minimum_interval,
            device_minimum
        )

    def get_retry_interval(
        self,
        consecutive_errors: int
    ) -> float:

        if (
            type(consecutive_errors) is not int
            or consecutive_errors < 1
        ):

            raise CollectorValidationError(
                "Invalid error count"
            )

        exponent = min(
            consecutive_errors - 1,
            30
        )

        return min(

            self.retry_initial * (2 ** exponent),

            self.retry_maximum
        )


@dataclass(frozen=True)
class PollTarget:

    key: DeviceKey

    provider_id: Optional[str] = None

    cloud_account_id: Optional[str] = None

    profile_id: Optional[str] = None

    protocol_id: Optional[str] = None

    minimum_interval: float = 10.0

    enabled: bool = True

    def __post_init__(self):

        if not isinstance(self.key, DeviceKey):

            raise CollectorValidationError(
                "Invalid device key"
            )

        for value in (

            self.provider_id,
            self.cloud_account_id,
            self.profile_id,
            self.protocol_id

        ):

            if value is not None:

                validate_identifier(value)

        validate_number(
            self.minimum_interval,
            minimum=1,
            maximum=86400
        )

        if type(self.enabled) is not bool:

            raise CollectorValidationError(
                "Invalid enabled flag"
            )

        if (
            self.cloud_account_id is not None
            and self.provider_id is None
        ):

            raise CollectorValidationError(
                "Cloud provider required"
            )


@dataclass(frozen=True)
class PollJob:

    key: DeviceKey

    due_at: float

    priority: PollPriority = PollPriority.NORMAL

    attempt: int = 0

    generation: int = 0

    def __post_init__(self):

        if not isinstance(self.key, DeviceKey):

            raise CollectorValidationError(
                "Invalid job device key"
            )

        validate_number(
            self.due_at,
            minimum=0
        )

        if not isinstance(
            self.priority,
            PollPriority
        ):

            raise CollectorValidationError(
                "Invalid poll priority"
            )

        for value in (
            self.attempt,
            self.generation
        ):

            if type(value) is not int or value < 0:

                raise CollectorValidationError(
                    "Invalid job counter"
                )


@dataclass
class PollRuntime:

    key: DeviceKey

    state: PollState = PollState.WAITING

    total_requests: int = 0

    successful_requests: int = 0

    failed_requests: int = 0

    consecutive_errors: int = 0

    saved_records: int = 0

    unchanged_records: int = 0

    storage_errors: int = 0

    last_attempt: Optional[datetime] = None

    last_success: Optional[datetime] = None

    last_saved: Optional[datetime] = None

    last_error: Optional[str] = None

    response_ms: Optional[float] = None

    next_poll_at: Optional[float] = None

    latest_values: Dict[str, Any] = field(
        default_factory=dict
    )

    def __post_init__(self):

        if not isinstance(self.key, DeviceKey):

            raise CollectorValidationError(
                "Invalid runtime device key"
            )

    def to_dict(self) -> Dict[str, Any]:

        return {

            "user_id": self.key.user_id,

            "device_id": self.key.device_id,

            "state": self.state.value,

            "total_requests":
                self.total_requests,

            "successful_requests":
                self.successful_requests,

            "failed_requests":
                self.failed_requests,

            "consecutive_errors":
                self.consecutive_errors,

            "saved_records":
                self.saved_records,

            "unchanged_records":
                self.unchanged_records,

            "storage_errors":
                self.storage_errors,

            "last_attempt":
                self.last_attempt.isoformat()
                if self.last_attempt else None,

            "last_success":
                self.last_success.isoformat()
                if self.last_success else None,

            "last_saved":
                self.last_saved.isoformat()
                if self.last_saved else None,

            "last_error":
                self.last_error,

            "response_ms":
                self.response_ms
        }


@dataclass(frozen=True)
class PollResult:

    key: DeviceKey

    success: bool

    measured_at: Optional[datetime] = None

    values: Dict[str, Any] = field(
        default_factory=dict
    )

    response_ms: Optional[float] = None

    error_type: Optional[str] = None

    def __post_init__(self):

        if not isinstance(self.key, DeviceKey):

            raise CollectorValidationError(
                "Invalid result device key"
            )

        if type(self.success) is not bool:

            raise CollectorValidationError(
                "Invalid result status"
            )

        if not isinstance(self.values, dict):

            raise CollectorValidationError(
                "Invalid measurement values"
            )

        if self.measured_at is not None:

            object.__setattr__(
                self,
                "measured_at",
                validate_timestamp(self.measured_at)
            )

        if self.response_ms is not None:

            validate_number(
                self.response_ms,
                minimum=0
            )

        if self.success:

            if self.measured_at is None:

                raise CollectorValidationError(
                    "Measurement timestamp required"
                )

            if not self.values:

                raise CollectorValidationError(
                    "Measurement values required"
                )

            if self.error_type is not None:

                raise CollectorValidationError(
                    "Successful result contains error"
                )

        else:

            validate_identifier(self.error_type)

            if self.values:

                raise CollectorValidationError(
                    "Failed result contains measurements"
                )


def get_collector_capabilities() -> Dict[str, Any]:

    return {

        "version": COLLECTOR_VERSION,

        "multi_user": True,

        "multi_device": True,

        "adaptive_polling_policy": True,

        "device_specific_intervals": True,

        "retry_policy": True,

        "change_only_policy": True,

        "heartbeat_policy": True,

        "scheduler_implemented": False,

        "storage_implemented": False,

        "control_allowed": False
    }
