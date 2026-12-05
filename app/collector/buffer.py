
# FILE: app/collector/buffer.py
# VERSION: 1.0.0

import asyncio
import json
import math
import time

from collections import deque
from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from app.collector.base import (
    DeviceKey,
    PollResult,
    CollectorValidationError,
    CollectorStateError
)


VERSION = "1.0.0"


class BufferFullError(CollectorStateError):
    pass


class BufferClosedError(CollectorStateError):
    pass


@dataclass(frozen=True)
class BufferEntry:

    payload: bytes

    size_bytes: int

    enqueued_at: float

    def to_result(self):

        data = json.loads(self.payload)

        return PollResult(
            key=DeviceKey(
                user_id=data["user_id"],
                device_id=data["device_id"]
            ),
            success=True,
            measured_at=datetime.fromisoformat(
                data["measured_at"]
            ),
            values=data["values"],
            response_ms=data["response_ms"]
        )


@dataclass(frozen=True)
class BufferedBatch:

    batch_id: str

    entries: tuple

    created_at: float

    @property
    def count(self):

        return len(self.entries)

    @property
    def size_bytes(self):

        return sum(
            entry.size_bytes
            for entry in self.entries
        )

    def to_results(self):

        return tuple(
            entry.to_result()
            for entry in self.entries
        )


class CollectorBuffer:

    version = VERSION

    ENTRY_OVERHEAD_BYTES = 256

    def __init__(
        self,
        max_measurements=2000,
        max_bytes=16 * 1024 * 1024,
        batch_size=50,
        flush_seconds=1.0,
        warning_level=0.75,
        critical_level=0.90
    ):

        for name, value in (
            ("max_measurements", max_measurements),
            ("max_bytes", max_bytes),
            ("batch_size", batch_size)
        ):

            if type(value) is not int or value < 1:

                raise CollectorValidationError(
                    f"Invalid {name}"
                )

        if batch_size > max_measurements:

            raise CollectorValidationError(
                "Batch exceeds buffer capacity"
            )

        if batch_size > 500:

            raise CollectorValidationError(
                "Batch size exceeds storage limit"
            )

        for value in (
            flush_seconds,
            warning_level,
            critical_level
        ):

            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):

                raise CollectorValidationError(
                    "Invalid buffer configuration"
                )

        if not 0 < flush_seconds <= 60:

            raise CollectorValidationError(
                "Invalid flush interval"
            )

        if not 0 < warning_level < critical_level <= 1:

            raise CollectorValidationError(
                "Invalid buffer thresholds"
            )

        self.max_measurements = max_measurements

        self.max_bytes = max_bytes

        self.batch_size = batch_size

        self.flush_seconds = float(
            flush_seconds
        )

        self.warning_level = float(
            warning_level
        )

        self.critical_level = float(
            critical_level
        )

        self._queue = deque()

        self._inflight = None

        self._bytes = 0

        self._count = 0

        self._closed = False

        self._condition = asyncio.Condition()

        self._accepted = 0

        self._acknowledged = 0

        self._rejected_full = 0

        self._rejected_closed = 0

        self._rejected_invalid = 0

        self._rejected_oversized = 0

        self._returned_batches = 0

        self._created_batches = 0

        self._acknowledged_batches = 0

        self._peak_count = 0

        self._peak_bytes = 0

    @staticmethod
    def _validate_values(values):

        if (
            not isinstance(values, dict)
            or not values
            or len(values) > 256
        ):

            raise CollectorValidationError(
                "Invalid measurement values"
            )

        normalized = {}

        for key, value in values.items():

            if (
                not isinstance(key, str)
                or not key
                or len(key) > 128
            ):

                raise CollectorValidationError(
                    "Invalid measurement field"
                )

            if value is None:

                pass

            elif type(value) is bool:

                pass

            elif type(value) is int:

                pass

            elif type(value) is float:

                if not math.isfinite(value):

                    raise CollectorValidationError(
                        "Non-finite measurement"
                    )

            elif type(value) is str:

                if len(value) > 256:

                    raise CollectorValidationError(
                        "Measurement text too long"
                    )

            else:

                raise CollectorValidationError(
                    "Unsupported measurement value"
                )

            normalized[key] = value

        return normalized

    def _prepare_entry(self, result):

        if not isinstance(result, PollResult):

            raise CollectorValidationError(
                "Invalid collector result"
            )

        if not result.success:

            raise CollectorValidationError(
                "Cannot buffer failed measurement"
            )

        values = self._validate_values(
            result.values
        )

        data = {
            "user_id": result.key.user_id,
            "device_id": result.key.device_id,
            "measured_at":
                result.measured_at.isoformat(),
            "values": values,
            "response_ms": result.response_ms
        }

        try:

            payload = json.dumps(
                data,
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":")
            ).encode("utf-8")

        except (
            TypeError,
            ValueError,
            OverflowError
        ):

            raise CollectorValidationError(
                "Measurement serialization failed"
            ) from None

        return BufferEntry(
            payload=payload,
            size_bytes=(
                len(payload)
                + self.ENTRY_OVERHEAD_BYTES
            ),
            enqueued_at=time.monotonic()
        )

    def _has_capacity(self, entry):

        return (
            self._count < self.max_measurements

            and self._bytes + entry.size_bytes
                <= self.max_bytes
        )

    async def put(self, result):

        # Non-blocking admission.
        # Caller retains ownership on rejection.

        try:

            entry = self._prepare_entry(
                result
            )

        except CollectorValidationError:

            self._rejected_invalid += 1

            raise

        async with self._condition:

            if self._closed:

                self._rejected_closed += 1

                raise BufferClosedError(
                    "Buffer is closed"
                )

            if entry.size_bytes > self.max_bytes:

                self._rejected_oversized += 1

                raise CollectorValidationError(
                    "Measurement exceeds buffer budget"
                )

            if not self._has_capacity(entry):

                self._rejected_full += 1

                raise BufferFullError(
                    "Buffer capacity exceeded"
                )

            self._queue.append(entry)

            self._count += 1

            self._bytes += entry.size_bytes

            self._accepted += 1

            self._peak_count = max(
                self._peak_count,
                self._count
            )

            self._peak_bytes = max(
                self._peak_bytes,
                self._bytes
            )

            self._condition.notify_all()

            return True

    def _make_batch(self):

        count = min(
            self.batch_size,
            len(self._queue)
        )

        entries = tuple(
            self._queue.popleft()
            for _ in range(count)
        )

        batch = BufferedBatch(
            batch_id=str(uuid4()),
            entries=entries,
            created_at=time.monotonic()
        )

        self._inflight = batch

        self._created_batches += 1

        return batch

    async def get_batch(self, force=False):

        if type(force) is not bool:

            raise CollectorValidationError(
                "Invalid force flag"
            )

        async with self._condition:

            while True:

                # Retain the same UUID and payload
                # until durable acknowledgement.

                if self._inflight is not None:

                    return self._inflight

                if not self._queue:

                    if self._closed:

                        return None

                    await self._condition.wait()

                    continue

                if (
                    force
                    or self._closed
                    or len(self._queue)
                        >= self.batch_size
                ):

                    return self._make_batch()

                oldest = self._queue[0]

                remaining = (
                    oldest.enqueued_at
                    + self.flush_seconds
                    - time.monotonic()
                )

                if remaining <= 0:

                    return self._make_batch()

                try:

                    await asyncio.wait_for(
                        self._condition.wait(),
                        timeout=remaining
                    )

                except asyncio.TimeoutError:

                    continue

    def _require_inflight(self, batch_id):

        if self._inflight is None:

            raise CollectorStateError(
                "No pending batch"
            )

        if self._inflight.batch_id != batch_id:

            raise CollectorStateError(
                "Pending batch identifier mismatch"
            )

        return self._inflight

    async def acknowledge(self, batch_id):

        # Only call after durable storage confirms
        # the entire immutable batch.

        async with self._condition:

            batch = self._require_inflight(
                batch_id
            )

            self._count -= batch.count

            self._bytes -= batch.size_bytes

            self._acknowledged += batch.count

            self._acknowledged_batches += 1

            self._inflight = None

            self._condition.notify_all()

            return batch.count

    async def retry(self, batch_id):

        # Keep the pending batch intact.
        # Never create a new UUID on retry.

        async with self._condition:

            batch = self._require_inflight(
                batch_id
            )

            self._returned_batches += 1

            self._condition.notify_all()

            return batch

    async def wait_for_capacity(
        self,
        required_bytes=1,
        timeout=None
    ):

        if (
            type(required_bytes) is not int
            or required_bytes < 1
            or required_bytes > self.max_bytes
        ):

            raise CollectorValidationError(
                "Invalid required capacity"
            )

        if timeout is not None:

            if (
                isinstance(timeout, bool)
                or not isinstance(
                    timeout, (int, float)
                )
                or not math.isfinite(timeout)
                or timeout < 0
            ):

                raise CollectorValidationError(
                    "Invalid capacity timeout"
                )

        deadline = (
            None
            if timeout is None
            else time.monotonic() + timeout
        )

        async with self._condition:

            while True:

                if self._closed:

                    return False

                if (
                    self._count
                        < self.max_measurements

                    and self._bytes + required_bytes
                        <= self.max_bytes
                ):

                    return True

                if deadline is None:

                    await self._condition.wait()

                    continue

                remaining = (
                    deadline - time.monotonic()
                )

                if remaining <= 0:

                    return False

                try:

                    await asyncio.wait_for(
                        self._condition.wait(),
                        timeout=remaining
                    )

                except asyncio.TimeoutError:

                    return False

    async def close(self):

        # Stop accepting new measurements.
        # Existing batches remain available.

        async with self._condition:

            self._closed = True

            self._condition.notify_all()

    async def get_status(self):

        async with self._condition:

            count_ratio = (
                self._count
                / self.max_measurements
            )

            bytes_ratio = (
                self._bytes
                / self.max_bytes
            )

            fill_ratio = max(
                count_ratio,
                bytes_ratio
            )

            if fill_ratio >= 1:

                level = "full"

            elif fill_ratio >= self.critical_level:

                level = "critical"

            elif fill_ratio >= self.warning_level:

                level = "warning"

            else:

                level = "normal"

            inflight_count = (
                self._inflight.count
                if self._inflight is not None
                else 0
            )

            oldest = None

            if self._inflight is not None:

                oldest = (
                    self._inflight.entries[0]
                    .enqueued_at
                )

            elif self._queue:

                oldest = (
                    self._queue[0].enqueued_at
                )

            oldest_age = (
                max(
                    0.0,
                    time.monotonic() - oldest
                )
                if oldest is not None
                else None
            )

            return {
                "version": self.version,

                "closed": self._closed,

                "empty": self._count == 0,

                "level": level,

                "measurements": self._count,

                "queued": len(self._queue),

                "inflight": inflight_count,

                "estimated_bytes": self._bytes,

                "max_measurements":
                    self.max_measurements,

                "max_bytes": self.max_bytes,

                "batch_size": self.batch_size,

                "flush_seconds":
                    self.flush_seconds,

                "fill_percent":
                    round(fill_ratio * 100, 2),

                "oldest_age_seconds":
                    oldest_age,

                "accepted": self._accepted,

                "acknowledged":
                    self._acknowledged,

                "rejected_full":
                    self._rejected_full,

                "rejected_closed":
                    self._rejected_closed,

                "rejected_invalid":
                    self._rejected_invalid,

                "rejected_oversized":
                    self._rejected_oversized,

                "created_batches":
                    self._created_batches,

                "acknowledged_batches":
                    self._acknowledged_batches,

                "retried_batches":
                    self._returned_batches,

                "peak_measurements":
                    self._peak_count,

                "peak_estimated_bytes":
                    self._peak_bytes,

                "inflight_batch_id": (
                    self._inflight.batch_id
                    if self._inflight is not None
                    else None
                ),

                "durable": False
            }

    def get_capabilities(self):

        return {
            "version": self.version,

            "bounded_measurements": True,

            "bounded_estimated_bytes": True,

            "fifo_admission_order": True,

            "immutable_payload": True,

            "stable_batch_identifier": True,

            "explicit_acknowledgement": True,

            "retry_without_repacking": True,

            "single_consumer_required": True,

            "silent_overwrite": False,

            "graceful_close": True,

            "durable_storage": False,

            "experimental": True,

            "automatic_activation": False,

            "legacy_poller_modified": False
        }
