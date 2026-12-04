import json

from datetime import datetime, timezone

from app.database import database

from app.energy.aggregation import (
    energy_aggregation
)


# ==========================================
# STORAGE ERRORS
# ==========================================


class EnergyStorageError(RuntimeError):
    pass


class EnergyStorageConflictError(
    EnergyStorageError
):
    pass


# ==========================================
# POSTGRESQL ENERGY STORAGE
# ==========================================


class EnergyStorage:

    storage_version = "1.0.0"

    MAX_BATCH_SIZE = 500

    MAX_READ_LIMIT = 10000

    # ======================================
    # DATABASE CONNECTION
    # ======================================

    @staticmethod
    def get_pool():

        if database.pool is None:

            raise EnergyStorageError(
                "Database not connected"
            )

        return database.pool

    # ======================================
    # CREATE STORAGE TABLES
    # ======================================

    async def create_tables(self):

        pool = self.get_pool()

        async with pool.acquire() as conn:

            async with conn.transaction():

                await conn.execute("""
                    CREATE TABLE IF NOT EXISTS
                    energy_aggregates (

                        user_id TEXT NOT NULL,

                        device_id TEXT NOT NULL,

                        resolution TEXT NOT NULL,

                        period_start
                            TIMESTAMPTZ NOT NULL,

                        period_end
                            TIMESTAMPTZ NOT NULL,

                        configuration_key
                            TEXT NOT NULL,

                        schema_version
                            INTEGER NOT NULL,

                        payload JSONB NOT NULL,

                        source_cutoff
                            TIMESTAMPTZ NOT NULL,

                        finalized
                            BOOLEAN NOT NULL
                            DEFAULT FALSE,

                        revision
                            BIGINT NOT NULL
                            DEFAULT 1,

                        created_at
                            TIMESTAMPTZ NOT NULL
                            DEFAULT NOW(),

                        updated_at
                            TIMESTAMPTZ NOT NULL
                            DEFAULT NOW(),

                        PRIMARY KEY (
                            user_id,
                            device_id,
                            resolution,
                            configuration_key,
                            period_start
                        ),

                        CHECK (
                            resolution IN (
                                '5_minutes',
                                '1_hour',
                                '1_day'
                            )
                        ),

                        CHECK (
                            period_end
                            > period_start
                        ),

                        CHECK (
                            schema_version >= 1
                        ),

                        CHECK (
                            revision >= 1
                        ),

                        CHECK (
                            jsonb_typeof(payload)
                            = 'object'
                        ),

                        CHECK (
                            NOT finalized
                            OR source_cutoff
                               >= period_end
                        )
                    )
                """)

                await conn.execute("""
                    CREATE INDEX IF NOT EXISTS
                    idx_energy_aggregates_pending
                    ON energy_aggregates (
                        user_id,
                        device_id,
                        configuration_key,
                        resolution,
                        period_start
                    )
                    WHERE finalized = FALSE
                """)

                await conn.execute("""
                    CREATE TABLE IF NOT EXISTS
                    energy_aggregation_state (

                        user_id TEXT NOT NULL,

                        device_id TEXT NOT NULL,

                        configuration_key
                            TEXT NOT NULL,

                        resolution TEXT NOT NULL,

                        processed_until
                            TIMESTAMPTZ NOT NULL,

                        updated_at
                            TIMESTAMPTZ NOT NULL
                            DEFAULT NOW(),

                        PRIMARY KEY (
                            user_id,
                            device_id,
                            configuration_key,
                            resolution
                        ),

                        CHECK (
                            resolution IN (
                                '5_minutes',
                                '1_hour',
                                '1_day'
                            )
                        )
                    )
                """)

        return True

    # ======================================
    # CONFIGURATION IDENTITY
    # ======================================

    @staticmethod
    def configuration_key(aggregate):

        import hashlib

        energy_aggregation.validate_aggregate(
            aggregate
        )

        configuration = {
            "schema_version":
                aggregate.schema_version,

            "timezone":
                aggregate.timezone_name,

            "day_start":
                aggregate.day_start,

            "night_start":
                aggregate.night_start,

            "max_gap_seconds":
                float(
                    aggregate.max_gap_seconds
                )
        }

        encoded = json.dumps(
            configuration,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False
        ).encode("utf-8")

        return hashlib.sha256(
            encoded
        ).hexdigest()

    @staticmethod
    def validate_configuration_key(value):

        if (
            not isinstance(value, str)
            or len(value) != 64
            or any(
                char not in "0123456789abcdef"
                for char in value
            )
        ):

            raise ValueError(
                "Invalid configuration key"
            )

        return value

    @staticmethod
    def validate_resolution(value):

        if value not in (
            energy_aggregation.RESOLUTIONS
        ):

            raise ValueError(
                "Invalid resolution"
            )

        return value

    # ======================================
    # VALIDATE STORAGE SCOPE
    # ======================================

    def validate_scope(
        self,
        user_id,
        device_id,
        resolution,
        configuration_key
    ):

        energy_aggregation.validate_identifier(
            user_id
        )

        energy_aggregation.validate_identifier(
            device_id
        )

        self.validate_resolution(
            resolution
        )

        self.validate_configuration_key(
            configuration_key
        )

    # ======================================
    # PREPARE AGGREGATE FOR STORAGE
    # ======================================

    def prepare(
        self,
        aggregate,
        source_cutoff,
        finalized=False
    ):

        energy_aggregation.validate_aggregate(
            aggregate
        )

        cutoff = (
            energy_aggregation.normalize_timestamp(
                source_cutoff
            )
        )

        if cutoff > datetime.now(timezone.utc):

            raise ValueError(
                "Source cutoff is in the future"
            )

        if type(finalized) is not bool:

            raise ValueError(
                "Invalid finalized flag"
            )

        start = (
            energy_aggregation.normalize_timestamp(
                aggregate.start
            )
        )

        end = (
            energy_aggregation.normalize_timestamp(
                aggregate.end
            )
        )

        if cutoff < start:

            raise ValueError(
                "Source cutoff precedes period"
            )

        expected = (
            aggregate.day["expected_seconds"]
            + aggregate.night["expected_seconds"]
        )

        duration = (
            end - start
        ).total_seconds()

        elapsed = (
            min(cutoff, end) - start
        ).total_seconds()

        if expected > elapsed + 0.000001:

            raise ValueError(
                "Aggregate exceeds source cutoff"
            )

        if finalized:

            if cutoff < end:

                raise ValueError(
                    "Period has not ended"
                )

            if abs(
                expected - duration
            ) > 0.000001:

                raise ValueError(
                    "Unfinished aggregate"
                )

        payload = json.dumps(
            energy_aggregation.to_dict(
                aggregate
            ),
            separators=(",", ":"),
            allow_nan=False
        )

        return (
            aggregate.user_id,
            aggregate.device_id,
            aggregate.resolution,
            start,
            end,
            self.configuration_key(
                aggregate
            ),
            aggregate.schema_version,
            payload,
            cutoff,
            finalized
        )

    # ======================================
    # ATOMIC UPSERT
    # ======================================

    UPSERT_QUERY = """
        INSERT INTO energy_aggregates (
            user_id,
            device_id,
            resolution,
            period_start,
            period_end,
            configuration_key,
            schema_version,
            payload,
            source_cutoff,
            finalized
        )

        VALUES (
            $1, $2, $3, $4, $5,
            $6, $7, $8::jsonb, $9, $10
        )

        ON CONFLICT (
            user_id,
            device_id,
            resolution,
            configuration_key,
            period_start
        )

        DO UPDATE SET

            payload = EXCLUDED.payload,

            source_cutoff =
                EXCLUDED.source_cutoff,

            finalized =
                EXCLUDED.finalized,

            revision =
                energy_aggregates.revision + 1,

            updated_at = NOW()

        WHERE

            energy_aggregates.period_end
                = EXCLUDED.period_end

            AND energy_aggregates.schema_version
                = EXCLUDED.schema_version

            AND EXCLUDED.source_cutoff
                >= energy_aggregates.source_cutoff

            AND (
                NOT energy_aggregates.finalized
                OR EXCLUDED.finalized
            )

            AND (
                EXCLUDED.source_cutoff
                    > energy_aggregates.source_cutoff

                OR (
                    EXCLUDED.source_cutoff
                        = energy_aggregates.source_cutoff

                    AND EXCLUDED.payload
                        = energy_aggregates.payload

                    AND EXCLUDED.finalized

                    AND NOT
                        energy_aggregates.finalized
                )
            )

        RETURNING revision
    """

    async def write_prepared(
        self,
        conn,
        prepared
    ):

        revision = await conn.fetchval(
            self.UPSERT_QUERY,
            *prepared
        )

        if revision is not None:

            return {
                "written": True,
                "revision": revision,
                "status": "saved"
            }

        existing = await conn.fetchrow("""
            SELECT
                revision,
                source_cutoff,
                finalized,
                period_end,
                schema_version,
                payload = $6::jsonb
                    AS same_payload
            FROM energy_aggregates
            WHERE user_id = $1
              AND device_id = $2
              AND resolution = $3
              AND configuration_key = $4
              AND period_start = $5
        """,
            prepared[0],
            prepared[1],
            prepared[2],
            prepared[5],
            prepared[3],
            prepared[7]
        )

        if existing is None:

            raise EnergyStorageConflictError(
                "Aggregate conflict"
            )

        if (
            existing["period_end"]
                != prepared[4]

            or existing["schema_version"]
                != prepared[6]
        ):

            raise EnergyStorageConflictError(
                "Incompatible stored aggregate"
            )

        if (
            existing["source_cutoff"]
                == prepared[8]

            and existing["same_payload"]

            and existing["finalized"]
                == prepared[9]
        ):

            return {
                "written": False,

                "revision":
                    existing["revision"],

                "status": "unchanged"
            }

        raise EnergyStorageConflictError(
            "Stale or conflicting aggregate"
        )

    # ======================================
    # SAVE ONE AGGREGATE
    # ======================================

    async def save(
        self,
        aggregate,
        source_cutoff,
        finalized=False
    ):

        prepared = self.prepare(
            aggregate,
            source_cutoff,
            finalized
        )

        pool = self.get_pool()

        async with pool.acquire() as conn:

            async with conn.transaction():

                return await self.write_prepared(
                    conn,
                    prepared
                )

    # ======================================
    # SAVE BATCH
    # ======================================

    async def save_batch(
        self,
        aggregates,
        source_cutoff,
        finalized=False
    ):

        items = list(aggregates)

        if len(items) > self.MAX_BATCH_SIZE:

            raise ValueError(
                "Aggregate batch too large"
            )

        prepared = [
            self.prepare(
                aggregate,
                source_cutoff,
                finalized
            )
            for aggregate in items
        ]

        keys = [
            (
                item[0],
                item[1],
                item[2],
                item[5],
                item[3]
            )
            for item in prepared
        ]

        if len(set(keys)) != len(keys):

            raise ValueError(
                "Duplicate aggregate in batch"
            )

        prepared.sort(
            key=lambda item: (
                item[0],
                item[1],
                item[2],
                item[5],
                item[3]
            )
        )

        results = []

        pool = self.get_pool()

        async with pool.acquire() as conn:

            async with conn.transaction():

                for item in prepared:

                    result = (
                        await self.write_prepared(
                            conn,
                            item
                        )
                    )

                    results.append(result)

        return {
            "received": len(items),

            "written": sum(
                item["written"]
                for item in results
            ),

            "unchanged": sum(
                not item["written"]
                for item in results
            )
        }

    # ======================================
    # DECODE DATABASE RECORD
    # ======================================

    def decode_record(self, row):

        payload = row["payload"]

        if isinstance(payload, str):

            payload = json.loads(payload)

        aggregate = (
            energy_aggregation.from_dict(
                payload
            )
        )

        if (
            aggregate.user_id
                != row["user_id"]

            or aggregate.device_id
                != row["device_id"]

            or aggregate.resolution
                != row["resolution"]

            or aggregate.start
                != row["period_start"]

            or aggregate.end
                != row["period_end"]

            or aggregate.schema_version
                != row["schema_version"]

            or self.configuration_key(
                aggregate
            ) != row["configuration_key"]
        ):

            raise EnergyStorageError(
                "Stored aggregate mismatch"
            )

        return {
            "aggregate": aggregate,

            "source_cutoff":
                row["source_cutoff"],

            "finalized":
                row["finalized"],

            "revision":
                row["revision"],

            "created_at":
                row["created_at"],

            "updated_at":
                row["updated_at"]
        }

    # ======================================
    # READ ONE AGGREGATE
    # ======================================

    async def get(
        self,
        user_id,
        device_id,
        resolution,
        configuration_key,
        period_start
    ):

        self.validate_scope(
            user_id,
            device_id,
            resolution,
            configuration_key
        )

        start = (
            energy_aggregation.normalize_timestamp(
                period_start
            )
        )

        pool = self.get_pool()

        async with pool.acquire() as conn:

            row = await conn.fetchrow("""
                SELECT *
                FROM energy_aggregates
                WHERE user_id = $1
                  AND device_id = $2
                  AND resolution = $3
                  AND configuration_key = $4
                  AND period_start = $5
            """,
                user_id,
                device_id,
                resolution,
                configuration_key,
                start
            )

        if row is None:

            return None

        return self.decode_record(row)

    # ======================================
    # READ HISTORICAL PERIOD
    # ======================================

    async def read_range(
        self,
        user_id,
        device_id,
        resolution,
        configuration_key,
        start,
        end,
        finalized_only=False,
        limit=10000
    ):

        self.validate_scope(
            user_id,
            device_id,
            resolution,
            configuration_key
        )

        start = (
            energy_aggregation.normalize_timestamp(
                start
            )
        )

        end = (
            energy_aggregation.normalize_timestamp(
                end
            )
        )

        if end <= start:

            raise ValueError(
                "Invalid period"
            )

        if (
            type(limit) is not int
            or not 1 <= limit
                <= self.MAX_READ_LIMIT
        ):

            raise ValueError(
                "Invalid read limit"
            )

        if type(finalized_only) is not bool:

            raise ValueError(
                "Invalid finalized filter"
            )

        pool = self.get_pool()

        async with pool.acquire() as conn:

            rows = await conn.fetch("""
                SELECT *
                FROM energy_aggregates
                WHERE user_id = $1
                  AND device_id = $2
                  AND resolution = $3
                  AND configuration_key = $4
                  AND period_start >= $5
                  AND period_start < $6
                  AND period_end <= $6
                  AND (
                      NOT $7::boolean
                      OR finalized = TRUE
                  )
                ORDER BY period_start
                LIMIT $8
            """,
                user_id,
                device_id,
                resolution,
                configuration_key,
                start,
                end,
                finalized_only,
                limit + 1
            )

        if len(rows) > limit:

            raise EnergyStorageError(
                "Read limit exceeded"
            )

        return [
            self.decode_record(row)
            for row in rows
        ]

    # ======================================
    # READ PROCESSING CHECKPOINT
    # ======================================

    async def get_checkpoint(
        self,
        user_id,
        device_id,
        resolution,
        configuration_key
    ):

        self.validate_scope(
            user_id,
            device_id,
            resolution,
            configuration_key
        )

        pool = self.get_pool()

        async with pool.acquire() as conn:

            return await conn.fetchval("""
                SELECT processed_until
                FROM energy_aggregation_state
                WHERE user_id = $1
                  AND device_id = $2
                  AND resolution = $3
                  AND configuration_key = $4
            """,
                user_id,
                device_id,
                resolution,
                configuration_key
            )

    # ======================================
    # SAVE FINALIZED CONTIGUOUS BATCH
    # AND CHECKPOINT IN ONE TRANSACTION
    # ======================================

    async def save_progress(
        self,
        aggregates,
        source_cutoff,
        expected_checkpoint=None
    ):

        items = list(aggregates)

        if (
            not items
            or len(items) > self.MAX_BATCH_SIZE
        ):

            raise ValueError(
                "Invalid progress batch size"
            )

        prepared = [
            self.prepare(
                aggregate,
                source_cutoff,
                finalized=True
            )
            for aggregate in items
        ]

        prepared.sort(
            key=lambda item: item[3]
        )

        first = prepared[0]

        scope = (
            first[0],
            first[1],
            first[2],
            first[5]
        )

        previous_end = first[3]

        for item in prepared:

            if (
                item[0],
                item[1],
                item[2],
                item[5]
            ) != scope:

                raise ValueError(
                    "Mixed aggregate scopes"
                )

            if item[3] != previous_end:

                raise ValueError(
                    "Non-contiguous progress batch"
                )

            previous_end = item[4]

        if expected_checkpoint is not None:

            expected_checkpoint = (
                energy_aggregation.normalize_timestamp(
                    expected_checkpoint
                )
            )

            if first[3] != expected_checkpoint:

                raise ValueError(
                    "Batch does not start at checkpoint"
                )

        lock_key = json.dumps(
            scope,
            separators=(",", ":")
        )

        pool = self.get_pool()

        async with pool.acquire() as conn:

            async with conn.transaction():

                await conn.execute("""
                    SELECT pg_advisory_xact_lock(
                        hashtextextended($1, 0)
                    )
                """, lock_key)

                current = await conn.fetchval("""
                    SELECT processed_until
                    FROM energy_aggregation_state
                    WHERE user_id = $1
                      AND device_id = $2
                      AND resolution = $3
                      AND configuration_key = $4
                    FOR UPDATE
                """, *scope)

                if current != expected_checkpoint:

                    raise EnergyStorageConflictError(
                        "Checkpoint has changed"
                    )

                for item in prepared:

                    await self.write_prepared(
                        conn,
                        item
                    )

                await conn.execute("""
                    INSERT INTO
                    energy_aggregation_state (
                        user_id,
                        device_id,
                        resolution,
                        configuration_key,
                        processed_until
                    )

                    VALUES (
                        $1, $2, $3, $4, $5
                    )

                    ON CONFLICT (
                        user_id,
                        device_id,
                        configuration_key,
                        resolution
                    )

                    DO UPDATE SET

                        processed_until =
                            EXCLUDED.processed_until,

                        updated_at = NOW()
                """,
                    *scope,
                    previous_end
                )

        return {
            "processed": len(prepared),

            "processed_until":
                previous_end
        }

    # ======================================
    # STORAGE SUMMARY
    # ======================================

    async def get_summary(
        self,
        user_id,
        device_id,
        configuration_key
    ):

        energy_aggregation.validate_identifier(
            user_id
        )

        energy_aggregation.validate_identifier(
            device_id
        )

        self.validate_configuration_key(
            configuration_key
        )

        pool = self.get_pool()

        async with pool.acquire() as conn:

            rows = await conn.fetch("""
                SELECT
                    resolution,

                    COUNT(*) AS records,

                    COUNT(*) FILTER (
                        WHERE finalized
                    ) AS finalized_records,

                    COUNT(*) FILTER (
                        WHERE NOT finalized
                    ) AS pending_records,

                    MIN(period_start)
                        AS first_period,

                    MAX(period_end)
                        AS last_period

                FROM energy_aggregates

                WHERE user_id = $1
                  AND device_id = $2
                  AND configuration_key = $3

                GROUP BY resolution

                ORDER BY resolution
            """,
                user_id,
                device_id,
                configuration_key
            )

        return [
            dict(row)
            for row in rows
        ]

    # ======================================
    # CAPABILITIES
    # ======================================

    def get_capabilities(self):

        return {
            "postgresql_storage": True,

            "five_minute_aggregates": True,

            "hourly_aggregates": True,

            "daily_aggregates": True,

            "configuration_isolation": True,

            "user_device_scope": True,

            "duplicate_prevention": True,

            "stale_write_protection": True,

            "atomic_batch_writes": True,

            "processing_checkpoints": True,

            "atomic_checkpoint_updates": True,

            "finalized_period_protection": True,

            "raw_measurement_modification": False,

            "automatic_deletion": False,

            "public_access": False
        }

    def get_info(self):

        return {
            "version":
                self.storage_version,

            "max_batch_size":
                self.MAX_BATCH_SIZE,

            "max_read_limit":
                self.MAX_READ_LIMIT,

            "capabilities":
                self.get_capabilities()
        }


# ==========================================
# GLOBAL ENERGY STORAGE
# ==========================================


energy_storage = EnergyStorage()
