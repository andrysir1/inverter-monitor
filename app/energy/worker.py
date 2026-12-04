import asyncio
import logging

from datetime import (
    datetime,
    timedelta,
    timezone
)

from app.database import database

from app.energy.history import EnergyHistory

from app.energy.aggregation import (
    energy_aggregation
)

from app.energy.storage import (
    energy_storage,
    EnergyStorageConflictError
)


logger = logging.getLogger(__name__)

UTC = timezone.utc


# ==========================================
# ENERGY AGGREGATION WORKER
# ==========================================


class EnergyWorker:

    worker_version = "1.0.0"

    # Temporary identifiers for the existing
    # single-inverter measurements table.

    LEGACY_USER_ID = "legacy_owner"

    LEGACY_DEVICE_ID = "legacy_inverter"

    FIVE_MINUTES = timedelta(minutes=5)

    ONE_HOUR = timedelta(hours=1)

    # Conservative limits for the current server.

    BATCH_SIZE = 12

    MAX_ROLLUPS_PER_CYCLE = 24

    BACKFILL_PAUSE = 5

    NORMAL_PAUSE = 60

    ERROR_PAUSE = 60

    FINALIZATION_DELAY = 60

    def __init__(self):

        self.history = EnergyHistory()

        self.storage = energy_storage

        self.aggregation = energy_aggregation

        self.user_id = self.LEGACY_USER_ID

        self.device_id = self.LEGACY_DEVICE_ID

        self.task = None

        self.running = False

        self.lock = asyncio.Lock()

        self.cycles = 0

        self.failed_cycles = 0

        self.processed_buckets = 0

        self.processed_hours = 0

        self.processed_days = 0

        self.last_success = None

        self.last_error = None

        self.configuration = None

    # ======================================
    # TIME HELPERS
    # ======================================

    @staticmethod
    def now():

        return datetime.now(UTC)

    def floor_five_minutes(self, timestamp):

        local = timestamp.astimezone(
            self.history.tz
        )

        local = local.replace(
            minute=(local.minute // 5) * 5,
            second=0,
            microsecond=0
        )

        return local.astimezone(UTC)

    def floor_hour(self, timestamp):

        local = timestamp.astimezone(
            self.history.tz
        )

        local = local.replace(
            minute=0,
            second=0,
            microsecond=0
        )

        return local.astimezone(UTC)

    def floor_day(self, timestamp):

        local_date = timestamp.astimezone(
            self.history.tz
        ).date()

        return self.history.local_midnight(
            local_date
        )

    def next_day(self, timestamp):

        local_date = timestamp.astimezone(
            self.history.tz
        ).date()

        return self.history.local_midnight(
            local_date + timedelta(days=1)
        )

    # ======================================
    # CREATE AGGREGATE FROM BUCKET
    # ======================================

    def create_aggregate(
        self,
        bucket,
        resolution
    ):

        return self.aggregation.create(
            user_id=self.user_id,

            device_id=self.device_id,

            start=bucket["start"],

            end=bucket["end"],

            resolution=resolution,

            day=bucket["day"],

            night=bucket["night"],

            timezone_name=str(
                self.history.tz
            ),

            day_start=self.history.day_start,

            night_start=self.history.night_start,

            max_gap_seconds=(
                self.history.integrator.max_gap
            )
        )

    def get_configuration_key(self):

        if self.configuration is not None:

            return self.configuration

        start = self.floor_five_minutes(
            self.now()
        )

        end = start + self.FIVE_MINUTES

        buckets = self.history.create_buckets(
            [start, end],
            end
        )

        aggregate = self.create_aggregate(
            buckets[0],
            "5_minutes"
        )

        self.configuration = (
            self.storage.configuration_key(
                aggregate
            )
        )

        return self.configuration

    # ======================================
    # INITIALIZE STORAGE
    # ======================================

    async def initialize(self):

        if database.pool is None:

            raise RuntimeError(
                "Database not connected"
            )

        await self.storage.create_tables()

        self.get_configuration_key()

    # ======================================
    # SOURCE MEASUREMENT RANGE
    # ======================================

    async def get_source_range(self):

        async with database.pool.acquire() as conn:

            row = await conn.fetchrow("""
                SELECT
                    MIN(measured_at) AS first_sample,
                    MAX(measured_at) AS last_sample
                FROM measurements
            """)

        return {
            "first_sample": row["first_sample"],

            "last_sample": row["last_sample"]
        }

    # ======================================
    # CHECKPOINT HELPERS
    # ======================================

    async def get_checkpoint(
        self,
        resolution
    ):

        return await self.storage.get_checkpoint(
            self.user_id,

            self.device_id,

            resolution,

            self.get_configuration_key()
        )

    async def read_aggregates(
        self,
        resolution,
        start,
        end
    ):

        return await self.storage.read_range(
            user_id=self.user_id,

            device_id=self.device_id,

            resolution=resolution,

            configuration_key=(
                self.get_configuration_key()
            ),

            start=start,

            end=end,

            finalized_only=True,

            limit=500
        )

    # ======================================
    # FINALIZATION CUTOFF
    # ======================================

    def safe_cutoff(self, now):

        delay = max(
            self.FINALIZATION_DELAY,
            self.history.integrator.max_gap
        )

        return now - timedelta(
            seconds=delay
        )

    # ======================================
    # BUILD FIVE-MINUTE AGGREGATES
    # ======================================

    async def process_five_minutes(
        self,
        source,
        now
    ):

        first_sample = source["first_sample"]

        last_sample = source["last_sample"]

        if (
            first_sample is None
            or last_sample is None
        ):

            return 0

        checkpoint = await self.get_checkpoint(
            "5_minutes"
        )

        if checkpoint is None:

            # Begin at local midnight so that
            # the first day includes missing
            # data before the first measurement.

            start = self.floor_day(
                first_sample
            )

        else:

            start = checkpoint

        safe_end = self.floor_five_minutes(
            self.safe_cutoff(now)
        )

        # Do not finalize beyond the last
        # observed source measurement.

        observed_end = self.floor_five_minutes(
            last_sample
        )

        safe_end = min(
            safe_end,
            observed_end
        )

        if start >= safe_end:

            return 0

        end = min(
            safe_end,

            start + (
                self.FIVE_MINUTES
                * self.BATCH_SIZE
            )
        )

        boundaries = [start]

        while boundaries[-1] < end:

            boundaries.append(
                boundaries[-1]
                + self.FIVE_MINUTES
            )

        buckets = self.history.create_buckets(
            boundaries,
            end
        )

        await self.history.read_history(
            boundaries,
            buckets,
            now
        )

        aggregates = [
            self.create_aggregate(
                bucket,
                "5_minutes"
            )
            for bucket in buckets
        ]

        result = await self.storage.save_progress(
            aggregates=aggregates,

            source_cutoff=now,

            expected_checkpoint=checkpoint
        )

        processed = result["processed"]

        self.processed_buckets += processed

        return processed

    # ======================================
    # VERIFY CONTIGUOUS SOURCE AGGREGATES
    # ======================================

    @staticmethod
    def is_contiguous(
        records,
        start,
        end
    ):

        if not records:

            return False

        cursor = start

        for record in records:

            if not record["finalized"]:

                return False

            aggregate = record["aggregate"]

            if aggregate.start != cursor:

                return False

            if aggregate.end > end:

                return False

            cursor = aggregate.end

        return cursor == end

    # ======================================
    # BUILD HOURLY AGGREGATES
    # ======================================

    async def process_hours(
        self,
        source,
        now
    ):

        if source["first_sample"] is None:

            return 0

        source_checkpoint = (
            await self.get_checkpoint(
                "5_minutes"
            )
        )

        if source_checkpoint is None:

            return 0

        checkpoint = await self.get_checkpoint(
            "1_hour"
        )

        start = (
            checkpoint
            if checkpoint is not None
            else self.floor_day(
                source["first_sample"]
            )
        )

        aggregates = []

        for _ in range(
            self.MAX_ROLLUPS_PER_CYCLE
        ):

            end = start + self.ONE_HOUR

            if end > source_checkpoint:

                break

            records = await self.read_aggregates(
                "5_minutes",
                start,
                end
            )

            if not self.is_contiguous(
                records,
                start,
                end
            ):

                raise RuntimeError(
                    "Missing five-minute aggregate"
                )

            aggregate = self.aggregation.merge(
                aggregates=[
                    record["aggregate"]
                    for record in records
                ],

                start=start,

                end=end,

                resolution="1_hour"
            )

            aggregates.append(aggregate)

            start = end

        if not aggregates:

            return 0

        result = await self.storage.save_progress(
            aggregates=aggregates,

            source_cutoff=now,

            expected_checkpoint=checkpoint
        )

        processed = result["processed"]

        self.processed_hours += processed

        return processed

    # ======================================
    # BUILD DAILY AGGREGATES
    # ======================================

    async def process_days(
        self,
        source,
        now
    ):

        if source["first_sample"] is None:

            return 0

        source_checkpoint = (
            await self.get_checkpoint(
                "1_hour"
            )
        )

        if source_checkpoint is None:

            return 0

        checkpoint = await self.get_checkpoint(
            "1_day"
        )

        start = (
            checkpoint
            if checkpoint is not None
            else self.floor_day(
                source["first_sample"]
            )
        )

        aggregates = []

        for _ in range(
            self.MAX_ROLLUPS_PER_CYCLE
        ):

            end = self.next_day(start)

            if end > source_checkpoint:

                break

            records = await self.read_aggregates(
                "1_hour",
                start,
                end
            )

            if not self.is_contiguous(
                records,
                start,
                end
            ):

                raise RuntimeError(
                    "Missing hourly aggregate"
                )

            aggregate = self.aggregation.merge(
                aggregates=[
                    record["aggregate"]
                    for record in records
                ],

                start=start,

                end=end,

                resolution="1_day"
            )

            aggregates.append(aggregate)

            start = end

        if not aggregates:

            return 0

        result = await self.storage.save_progress(
            aggregates=aggregates,

            source_cutoff=now,

            expected_checkpoint=checkpoint
        )

        processed = result["processed"]

        self.processed_days += processed

        return processed

    # ======================================
    # UPDATE UNFINALIZED FIVE-MINUTE BUCKETS
    # ======================================

    async def update_pending(
        self,
        source,
        now
    ):

        if source["first_sample"] is None:

            return 0

        checkpoint = await self.get_checkpoint(
            "5_minutes"
        )

        if checkpoint is None:

            return 0

        current_start = self.floor_five_minutes(
            now
        )

        # Avoid repeatedly calculating current
        # statistics during historical backfill.

        if (
            current_start - checkpoint
            > self.FIVE_MINUTES * 2
        ):

            return 0

        start = checkpoint

        end = (
            current_start
            + self.FIVE_MINUTES
        )

        if start >= end:

            return 0

        boundaries = [start]

        while boundaries[-1] < end:

            boundaries.append(
                boundaries[-1]
                + self.FIVE_MINUTES
            )

        buckets = self.history.create_buckets(
            boundaries,
            now
        )

        await self.history.read_history(
            boundaries,
            buckets,
            now
        )

        aggregates = [
            self.create_aggregate(
                bucket,
                "5_minutes"
            )
            for bucket in buckets
        ]

        result = await self.storage.save_batch(
            aggregates=aggregates,

            source_cutoff=now,

            finalized=False
        )

        return result["written"]

    # ======================================
    # SINGLE PROCESSING CYCLE
    # ======================================

    async def run_once(self):

        async with self.lock:

            now = self.now()

            source = await self.get_source_range()

            if source["first_sample"] is None:

                self.cycles += 1

                self.last_success = now

                self.last_error = None

                return {
                    "five_minutes": 0,

                    "hours": 0,

                    "days": 0,

                    "pending": 0,

                    "backfill": False
                }

            five_minutes = (
                await self.process_five_minutes(
                    source,
                    now
                )
            )

            # Allow other server tasks to run.

            await asyncio.sleep(0)

            hours = await self.process_hours(
                source,
                now
            )

            await asyncio.sleep(0)

            days = await self.process_days(
                source,
                now
            )

            await asyncio.sleep(0)

            pending = await self.update_pending(
                source,
                now
            )

            checkpoint = await self.get_checkpoint(
                "5_minutes"
            )

            target = min(
                self.floor_five_minutes(
                    self.safe_cutoff(now)
                ),

                self.floor_five_minutes(
                    source["last_sample"]
                )
            )

            backfill = (
                checkpoint is None
                or checkpoint < target
            )

            self.cycles += 1

            self.last_success = self.now()

            self.last_error = None

            return {
                "five_minutes": five_minutes,

                "hours": hours,

                "days": days,

                "pending": pending,

                "backfill": backfill
            }

    # ======================================
    # BACKGROUND LOOP
    # ======================================

    async def run(self):

        try:

            while self.running:

                delay = self.NORMAL_PAUSE

                try:

                    result = await self.run_once()

                    if result["backfill"]:

                        delay = self.BACKFILL_PAUSE

                    if any(
                        result[key] > 0
                        for key in (
                            "five_minutes",
                            "hours",
                            "days",
                            "pending"
                        )
                    ):

                        logger.info(
                            "Energy aggregation: "
                            "5m=%s hours=%s days=%s "
                            "pending=%s backfill=%s",

                            result["five_minutes"],

                            result["hours"],

                            result["days"],

                            result["pending"],

                            result["backfill"]
                        )

                except asyncio.CancelledError:

                    raise

                except EnergyStorageConflictError:

                    self.failed_cycles += 1

                    self.last_error = (
                        "storage_conflict"
                    )

                    delay = self.ERROR_PAUSE

                    logger.warning(
                        "Energy aggregation "
                        "checkpoint conflict"
                    )

                except Exception as error:

                    self.failed_cycles += 1

                    self.last_error = (
                        type(error).__name__
                    )

                    delay = self.ERROR_PAUSE

                    logger.error(
                        "Energy aggregation failed: %s",
                        type(error).__name__
                    )

                await asyncio.sleep(delay)

        finally:

            self.running = False

    # ======================================
    # START / STOP
    # ======================================

    async def start(self):

        async with self.lock:

            if (
                self.task is not None
                and not self.task.done()
            ):

                return False

            await self.initialize()

            self.running = True

            self.task = asyncio.create_task(
                self.run(),
                name="energy-aggregation-worker"
            )

        logger.info(
            "Energy aggregation worker started"
        )

        return True

    async def stop(self):

        self.running = False

        task = self.task

        if task is not None:

            if not task.done():

                task.cancel()

            try:

                await task

            except asyncio.CancelledError:

                pass

            finally:

                self.task = None

        logger.info(
            "Energy aggregation worker stopped"
        )

    # ======================================
    # WORKER STATUS
    # ======================================

    def get_status(self):

        return {
            "version": self.worker_version,

            "running": self.running,

            "cycles": self.cycles,

            "failed_cycles": self.failed_cycles,

            "processed_buckets":
                self.processed_buckets,

            "processed_hours":
                self.processed_hours,

            "processed_days":
                self.processed_days,

            "last_success": (
                self.last_success.isoformat()
                if self.last_success is not None
                else None
            ),

            "last_error": self.last_error,

            "batch_size": self.BATCH_SIZE,

            "backfill_pause":
                self.BACKFILL_PAUSE,

            "normal_pause":
                self.NORMAL_PAUSE,

            "finalization_delay":
                self.FINALIZATION_DELAY,

            "source": "legacy_measurements",

            "configuration_key":
                self.configuration
        }

    async def get_progress(self):

        checkpoints = {}

        for resolution in (
            "5_minutes",
            "1_hour",
            "1_day"
        ):

            value = await self.get_checkpoint(
                resolution
            )

            checkpoints[resolution] = (
                value.isoformat()
                if value is not None
                else None
            )

        return {
            "status": self.get_status(),

            "checkpoints": checkpoints,

            "storage": (
                await self.storage.get_summary(
                    self.user_id,

                    self.device_id,

                    self.get_configuration_key()
                )
            )
        }


# ==========================================
# GLOBAL ENERGY WORKER
# ==========================================


energy_worker = EnergyWorker()
