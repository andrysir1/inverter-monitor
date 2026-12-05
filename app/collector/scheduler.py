import asyncio
import time
import heapq
import itertools
import hashlib

from dataclasses import dataclass
from typing import Dict, Optional

from app.collector.base import (
    DeviceKey,
    PollPolicy,
    PollTarget,
    PollJob,
    PollRuntime,
    PollResult,
    PollState,
    PollPriority,
    CollectorValidationError,
    CollectorStateError,
    validate_identifier,
    validate_number,
    utc_now
)

from app.collector.presence import (
    CollectorPresence
)


@dataclass
class ScheduledDevice:

    target: PollTarget

    runtime: PollRuntime

    generation: int = 0

    running: bool = False

    removed: bool = False

    last_started: Optional[float] = None

    last_finished: Optional[float] = None

    active_job: Optional[PollJob] = None


class CollectorScheduler:

    version = "1.0.0"

    def __init__(
        self,
        policy=None,
        presence=None,
        max_concurrent=4,
        max_per_account=1,
        clock=None
    ):

        self.policy = (
            policy if policy is not None
            else PollPolicy()
        )

        if not isinstance(
            self.policy,
            PollPolicy
        ):

            raise CollectorValidationError(
                "Invalid scheduler policy"
            )

        self.presence = (
            presence if presence is not None
            else CollectorPresence(
                policy=self.policy
            )
        )

        if not isinstance(
            self.presence,
            CollectorPresence
        ):

            raise CollectorValidationError(
                "Invalid presence service"
            )

        if self.presence.policy != self.policy:

            raise CollectorValidationError(
                "Presence policy mismatch"
            )

        for value in (
            max_concurrent,
            max_per_account
        ):

            if (
                type(value) is not int
                or value < 1
                or value > 1000
            ):

                raise CollectorValidationError(
                    "Invalid concurrency limit"
                )

        self.max_concurrent = max_concurrent

        self.max_per_account = max_per_account

        self._clock = (
            clock if clock is not None
            else time.monotonic
        )

        if not callable(self._clock):

            raise CollectorValidationError(
                "Invalid scheduler clock"
            )

        self._devices: Dict[
            DeviceKey, ScheduledDevice
        ] = {}

        self._queue = []

        self._sequence = itertools.count()

        self._generations = itertools.count(1)

        self._account_running = {}

        self._running_count = 0

        self._condition = asyncio.Condition()

        self._closed = False

    def _now(self):

        return validate_number(
            self._clock(),
            minimum=0
        )

    @staticmethod
    def _account_key(target):

        if target.cloud_account_id is None:

            return None

        return (

            target.key.user_id,

            target.provider_id,

            target.cloud_account_id
        )

    def _interval(self, target):

        return self.presence.get_poll_interval(

            target.key.user_id,

            target.minimum_interval
        )

    def _priority(self, target):

        if self.presence.is_active(
            target.key.user_id
        ):

            return PollPriority.ACTIVE

        return PollPriority.BACKGROUND

    @staticmethod
    def _initial_delay(key, interval):

        raw = (

            key.user_id
            + "\x00"
            + key.device_id

        ).encode("utf-8")

        digest = hashlib.sha256(raw).digest()

        fraction = (

            int.from_bytes(
                digest[:8],
                "big"
            )

            / float(2 ** 64)
        )

        return fraction * interval

    def _schedule_locked(
        self,
        entry,
        due_at,
        priority=None
    ):

        if (
            self._closed
            or entry.removed
            or not entry.target.enabled
            or entry.running
        ):

            return None

        entry.generation = next(
            self._generations
        )

        if priority is None:

            priority = self._priority(
                entry.target
            )

        job = PollJob(

            key=entry.target.key,

            due_at=due_at,

            priority=priority,

            attempt=(
                entry.runtime.consecutive_errors
            ),

            generation=entry.generation
        )

        heapq.heappush(

            self._queue,

            (
                job.due_at,
                job.priority.value,
                next(self._sequence),
                job
            )
        )

        entry.runtime.next_poll_at = due_at

        entry.runtime.state = (

            PollState.BACKOFF

            if entry.runtime.consecutive_errors

            else PollState.QUEUED
        )

        self._compact_locked()

        return job

    def _valid_job_locked(self, job):

        entry = self._devices.get(job.key)

        return (

            entry is not None

            and not entry.removed

            and entry.target.enabled

            and not entry.running

            and entry.generation
                == job.generation
        )

    def _compact_locked(self):

        limit = max(
            128,
            len(self._devices) * 4
        )

        if len(self._queue) <= limit:

            return

        self._queue = [

            item

            for item in self._queue

            if self._valid_job_locked(
                item[3]
            )
        ]

        heapq.heapify(self._queue)

    def _can_start_locked(self, entry):

        if (
            self._running_count
            >= self.max_concurrent
        ):

            return False

        account_key = self._account_key(
            entry.target
        )

        if account_key is None:

            return True

        return (

            self._account_running.get(
                account_key,
                0
            )

            < self.max_per_account
        )

    async def add_target(
        self,
        target,
        stagger=True
    ):

        if not isinstance(
            target,
            PollTarget
        ):

            raise CollectorValidationError(
                "Invalid poll target"
            )

        if type(stagger) is not bool:

            raise CollectorValidationError(
                "Invalid stagger flag"
            )

        async with self._condition:

            if self._closed:

                raise CollectorStateError(
                    "Scheduler closed"
                )

            if target.key in self._devices:

                raise CollectorStateError(
                    "Poll target already registered"
                )

            entry = ScheduledDevice(

                target=target,

                runtime=PollRuntime(
                    key=target.key
                )
            )

            self._devices[target.key] = entry

            if target.enabled:

                delay = (

                    self._initial_delay(
                        target.key,
                        self._interval(target)
                    )

                    if stagger

                    else 0.0
                )

                self._schedule_locked(

                    entry,

                    self._now() + delay
                )

            else:

                entry.runtime.state = (
                    PollState.DISABLED
                )

            self._condition.notify_all()

            return entry.runtime.to_dict()

    async def remove_target(self, key):

        if not isinstance(key, DeviceKey):

            raise CollectorValidationError(
                "Invalid device key"
            )

        async with self._condition:

            entry = self._devices.get(key)

            if entry is None:

                return False

            entry.removed = True

            entry.generation = next(
                self._generations
            )

            entry.runtime.next_poll_at = None

            if not entry.running:

                self._devices.pop(
                    key,
                    None
                )

            self._compact_locked()

            self._condition.notify_all()

            return True

    def _start_locked(
        self,
        entry,
        job,
        now
    ):

        entry.running = True

        entry.active_job = job

        entry.last_started = now

        entry.runtime.state = (
            PollState.POLLING
        )

        entry.runtime.total_requests += 1

        entry.runtime.last_attempt = utc_now()

        entry.runtime.next_poll_at = None

        self._running_count += 1

        account_key = self._account_key(
            entry.target
        )

        if account_key is not None:

            self._account_running[
                account_key
            ] = (

                self._account_running.get(
                    account_key,
                    0
                )

                + 1
            )

        return job

    def _release_locked(self, entry):

        if not entry.running:

            raise CollectorStateError(
                "Device is not running"
            )

        entry.running = False

        entry.active_job = None

        entry.last_finished = self._now()

        self._running_count -= 1

        account_key = self._account_key(
            entry.target
        )

        if account_key is not None:

            count = (

                self._account_running.get(
                    account_key,
                    0
                )

                - 1
            )

            if count <= 0:

                self._account_running.pop(
                    account_key,
                    None
                )

            else:

                self._account_running[
                    account_key
                ] = count

    def _take_locked(self):

        if (
            self._running_count
            >= self.max_concurrent
        ):

            return None, None

        now = self._now()

        blocked = []

        selected = None

        next_due = None

        try:

            while self._queue:

                item = heapq.heappop(
                    self._queue
                )

                job = item[3]

                if not self._valid_job_locked(
                    job
                ):

                    continue

                if job.due_at > now:

                    heapq.heappush(
                        self._queue,
                        item
                    )

                    next_due = job.due_at

                    break

                entry = self._devices[
                    job.key
                ]

                if not self._can_start_locked(
                    entry
                ):

                    blocked.append(item)

                    continue

                selected = self._start_locked(

                    entry,

                    job,

                    now
                )

                break

        finally:

            for item in blocked:

                heapq.heappush(
                    self._queue,
                    item
                )

        return selected, next_due

    async def acquire(self):

        async with self._condition:

            while not self._closed:

                job, next_due = (
                    self._take_locked()
                )

                if job is not None:

                    return job

                if next_due is None:

                    await self._condition.wait()

                else:

                    delay = max(

                        0.001,

                        next_due - self._now()
                    )

                    try:

                        await asyncio.wait_for(

                            self._condition.wait(),

                            timeout=delay
                        )

                    except asyncio.TimeoutError:

                        pass

            return None

    async def acquire_ready(self):

        async with self._condition:

            if self._closed:

                return None

            job, _ = self._take_locked()

            return job

    async def complete(
        self,
        job,
        result
    ):

        if not isinstance(job, PollJob):

            raise CollectorValidationError(
                "Invalid completed job"
            )

        if not isinstance(
            result,
            PollResult
        ):

            raise CollectorValidationError(
                "Invalid poll result"
            )

        if result.key != job.key:

            raise CollectorValidationError(
                "Poll result device mismatch"
            )

        async with self._condition:

            entry = self._devices.get(
                job.key
            )

            if (
                entry is None
                or not entry.running
                or entry.active_job != job
            ):

                raise CollectorStateError(
                    "Unknown or expired poll job"
                )

            self._release_locked(entry)

            runtime = entry.runtime

            runtime.response_ms = (
                result.response_ms
            )

            now = self._now()

            if result.success:

                runtime.successful_requests += 1

                runtime.consecutive_errors = 0

                runtime.last_success = (
                    result.measured_at
                )

                runtime.last_error = None

                runtime.latest_values = dict(
                    result.values
                )

                runtime.state = PollState.ONLINE

                interval = self._interval(
                    entry.target
                )

                due_at = max(

                    now,

                    entry.last_started + interval
                )

                priority = self._priority(
                    entry.target
                )

            else:

                runtime.failed_requests += 1

                runtime.consecutive_errors += 1

                runtime.last_error = (
                    result.error_type
                )

                runtime.state = PollState.OFFLINE

                interval = max(

                    self.policy.get_retry_interval(
                        runtime.consecutive_errors
                    ),

                    entry.target.minimum_interval
                )

                due_at = now + interval

                priority = PollPriority.RETRY

            if entry.removed:

                self._devices.pop(
                    job.key,
                    None
                )

            elif self._closed:

                runtime.state = (
                    PollState.STOPPED
                )

            else:

                self._schedule_locked(

                    entry,

                    due_at,

                    priority
                )

            self._condition.notify_all()

            return runtime.to_dict()

    async def abandon(self, job):

        if not isinstance(job, PollJob):

            raise CollectorValidationError(
                "Invalid abandoned job"
            )

        async with self._condition:

            entry = self._devices.get(
                job.key
            )

            if (
                entry is None
                or not entry.running
                or entry.active_job != job
            ):

                return False

            self._release_locked(entry)

            entry.runtime.failed_requests += 1

            entry.runtime.consecutive_errors += 1

            entry.runtime.last_error = (
                "PollCancelled"
            )

            if entry.removed:

                self._devices.pop(
                    job.key,
                    None
                )

            elif self._closed:

                entry.runtime.state = (
                    PollState.STOPPED
                )

            else:

                delay = max(

                    self.policy.get_retry_interval(
                        entry.runtime.consecutive_errors
                    ),

                    entry.target.minimum_interval
                )

                self._schedule_locked(

                    entry,

                    self._now() + delay,

                    PollPriority.RETRY
                )

            self._condition.notify_all()

            return True

    async def refresh_user(self, user_id):

        validate_identifier(user_id)

        async with self._condition:

            if self._closed:

                return 0

            now = self._now()

            updated = 0

            for entry in self._devices.values():

                if (
                    entry.target.key.user_id
                    != user_id
                ):

                    continue

                if (
                    entry.running
                    or entry.removed
                    or not entry.target.enabled
                    or entry.runtime.consecutive_errors
                ):

                    continue

                interval = self._interval(
                    entry.target
                )

                if entry.last_started is None:

                    due_at = min(

                        entry.runtime.next_poll_at
                        if entry.runtime.next_poll_at
                        is not None else now,

                        now + interval
                    )

                    due_at = max(
                        now,
                        due_at
                    )

                else:

                    due_at = max(

                        now,

                        entry.last_started + interval
                    )

                self._schedule_locked(

                    entry,

                    due_at
                )

                updated += 1

            self._condition.notify_all()

            return updated

    async def record_storage(
        self,
        key,
        outcome
    ):

        if not isinstance(key, DeviceKey):

            raise CollectorValidationError(
                "Invalid storage device key"
            )

        if outcome not in (
            "saved",
            "unchanged",
            "error"
        ):

            raise CollectorValidationError(
                "Invalid storage outcome"
            )

        async with self._condition:

            entry = self._devices.get(key)

            if entry is None:

                return False

            runtime = entry.runtime

            if outcome == "saved":

                runtime.saved_records += 1

                runtime.last_saved = utc_now()

            elif outcome == "unchanged":

                runtime.unchanged_records += 1

            else:

                runtime.storage_errors += 1

            return True

    async def get_target(self, key):

        async with self._condition:

            entry = self._devices.get(key)

            if entry is None or entry.removed:

                raise CollectorStateError(
                    "Unknown poll target"
                )

            return entry.target

    async def get_device_status(self, key):

        async with self._condition:

            entry = self._devices.get(key)

            if entry is None or entry.removed:

                raise CollectorStateError(
                    "Unknown poll target"
                )

            result = entry.runtime.to_dict()

            result["running"] = entry.running

            result["next_poll_in_seconds"] = (

                max(

                    0.0,

                    entry.runtime.next_poll_at
                    - self._now()
                )

                if entry.runtime.next_poll_at
                is not None

                else None
            )

            return result

    async def list_user_devices(self, user_id):

        validate_identifier(user_id)

        async with self._condition:

            return [

                entry.runtime.to_dict()

                for entry in self._devices.values()

                if (

                    entry.target.key.user_id
                    == user_id

                    and not entry.removed
                )
            ]

    async def get_info(self):

        async with self._condition:

            queued = sum(

                self._valid_job_locked(item[3])

                for item in self._queue
            )

            return {

                "version": self.version,

                "registered_devices": sum(

                    not entry.removed

                    for entry
                    in self._devices.values()
                ),

                "queued_jobs": queued,

                "running_jobs":
                    self._running_count,

                "active_cloud_accounts":
                    len(self._account_running),

                "max_concurrent":
                    self.max_concurrent,

                "max_per_account":
                    self.max_per_account,

                "closed":
                    self._closed,

                "control_allowed": False
            }

    async def close(self):

        async with self._condition:

            self._closed = True

            self._queue.clear()

            for entry in self._devices.values():

                entry.runtime.next_poll_at = None

                if not entry.running:

                    entry.runtime.state = (
                        PollState.STOPPED
                    )

            self._condition.notify_all()

            return {

                "closed": True,

                "running_jobs":
                    self._running_count
            }
