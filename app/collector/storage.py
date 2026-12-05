import asyncio
import json
import math

from typing import Optional

from app.database import database

from app.core.transactions import transactions

from app.collector.base import (
    DeviceKey,
    PollPolicy,
    PollResult,
    CollectorValidationError,
    CollectorStateError,
    validate_number,
    validate_timestamp
)


class CollectorStorage:

    version = "1.0.0"

    def __init__(
        self,
        policy: Optional[PollPolicy] = None,
        max_confirmation_gap=30.0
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
                "Invalid storage policy"
            )

        self.max_confirmation_gap = (
            validate_number(
                max_confirmation_gap,
                minimum=5,
                maximum=3600
            )
        )

        self._initialized = False

        self._init_lock = asyncio.Lock()

    async def initialize(self):

        async with self._init_lock:

            if self._initialized:

                return False

            await database.connect()

            async with transactions.transaction():

                await transactions.execute(
                    """
                    CREATE TABLE IF NOT EXISTS
                        collector_measurements
                    (
                        id BIGSERIAL PRIMARY KEY,

                        user_id TEXT NOT NULL,

                        device_id TEXT NOT NULL,

                        measured_at TIMESTAMPTZ
                            NOT NULL,

                        last_confirmed_at
                            TIMESTAMPTZ NOT NULL,

                        values_json JSONB NOT NULL,

                        response_ms DOUBLE PRECISION,

                        record_type TEXT NOT NULL,

                        confirmation_count INTEGER
                            NOT NULL DEFAULT 1,

                        gap_before BOOLEAN
                            NOT NULL DEFAULT FALSE,

                        created_at TIMESTAMPTZ
                            NOT NULL DEFAULT NOW(),

                        UNIQUE (
                            user_id,
                            device_id,
                            measured_at
                        ),

                        CHECK (
                            last_confirmed_at
                            >= measured_at
                        ),

                        CHECK (
                            confirmation_count >= 1
                        ),

                        CHECK (
                            record_type IN (
                                'initial',
                                'changed',
                                'heartbeat',
                                'recovered',
                                'sample'
                            )
                        )
                    )
                    """
                )

                await transactions.execute(
                    """
                    CREATE INDEX IF NOT EXISTS
                        collector_measurements_time_idx

                    ON collector_measurements (
                        user_id,
                        device_id,
                        measured_at DESC
                    )
                    """
                )

            self._initialized = True

            return True

    @staticmethod
    def _normalize_values(values):

        if (
            not isinstance(values, dict)
            or not values
        ):

            raise CollectorValidationError(
                "Invalid measurement values"
            )

        if len(values) > 256:

            raise CollectorValidationError(
                "Too many measurement fields"
            )

        normalized = {}

        forbidden = {

            "password",

            "password_hash",

            "token",

            "secret",

            "authorization",

            "credential",

            "credentials",

            "api_key",

            "access_token",

            "refresh_token"
        }

        for key, value in values.items():

            if (
                not isinstance(key, str)
                or not key.strip()
                or len(key) > 128
            ):

                raise CollectorValidationError(
                    "Invalid measurement field"
                )

            if key.lower() in forbidden:

                raise CollectorValidationError(
                    "Forbidden measurement field"
                )

            if value is None:

                normalized[key] = None

            elif type(value) is bool:

                normalized[key] = value

            elif isinstance(
                value,
                (int, float)
            ):

                try:

                    valid = math.isfinite(value)

                except (OverflowError, ValueError):

                    valid = False

                if not valid:

                    raise CollectorValidationError(
                        "Non-finite measurement"
                    )

                normalized[key] = value

            elif isinstance(value, str):

                if len(value) > 256:

                    raise CollectorValidationError(
                        "Measurement text too long"
                    )

                normalized[key] = value

            else:

                raise CollectorValidationError(
                    "Unsupported measurement type"
                )

        return normalized

    @staticmethod
    def _encode_values(values):

        return json.dumps(

            values,

            sort_keys=True,

            ensure_ascii=False,

            allow_nan=False,

            separators=(",", ":")
        )

    @staticmethod
    def _decode_values(value):

        if isinstance(value, str):

            value = json.loads(value)

        if not isinstance(value, dict):

            raise CollectorStateError(
                "Invalid stored measurement"
            )

        return value

    @staticmethod
    def _lock_key(key):

        return json.dumps(

            [
                key.user_id,
                key.device_id
            ],

            ensure_ascii=False,

            separators=(",", ":")
        )

    async def _lock_device(self, key):

        await transactions.execute(
            """
            SELECT pg_advisory_xact_lock(
                hashtextextended($1, 0)
            )
            """,

            self._lock_key(key)
        )

    async def _check_device(
        self,
        key,
        require_enabled=True
    ):

        row = await transactions.fetchrow(
            """
            SELECT
                d.enabled AS device_enabled,

                u.is_active AS user_active

            FROM registered_devices d

            JOIN users u
                ON u.id = d.user_id

            WHERE d.user_id = $1

                AND d.device_id = $2

            FOR SHARE OF d, u
            """,

            key.user_id,

            key.device_id
        )

        if row is None:

            raise CollectorStateError(
                "Registered device unavailable"
            )

        if not row["user_active"]:

            raise CollectorStateError(
                "User unavailable"
            )

        if (
            require_enabled
            and not row["device_enabled"]
        ):

            raise CollectorStateError(
                "Device disabled"
            )

    async def _get_latest_locked(self, key):

        return await transactions.fetchrow(
            """
            SELECT
                id,

                measured_at,

                last_confirmed_at,

                values_json,

                confirmation_count,

                record_type,

                gap_before

            FROM collector_measurements

            WHERE user_id = $1

                AND device_id = $2

            ORDER BY measured_at DESC

            LIMIT 1

            FOR UPDATE
            """,

            key.user_id,

            key.device_id
        )

    async def _insert(
        self,
        result,
        encoded,
        record_type,
        gap_before
    ):

        row = await transactions.fetchrow(
            """
            INSERT INTO collector_measurements
            (
                user_id,

                device_id,

                measured_at,

                last_confirmed_at,

                values_json,

                response_ms,

                record_type,

                confirmation_count,

                gap_before
            )

            VALUES (
                $1,
                $2,
                $3,
                $3,
                $4::jsonb,
                $5,
                $6,
                1,
                $7
            )

            ON CONFLICT (
                user_id,
                device_id,
                measured_at
            )

            DO NOTHING

            RETURNING id
            """,

            result.key.user_id,

            result.key.device_id,

            result.measured_at,

            encoded,

            result.response_ms,

            record_type,

            gap_before
        )

        if row is None:

            raise CollectorStateError(
                "Measurement insert conflict"
            )

        return "saved"

    async def save_result(self, result):

        if not isinstance(
            result,
            PollResult
        ):

            raise CollectorValidationError(
                "Invalid collector result"
            )

        if not result.success:

            raise CollectorValidationError(
                "Cannot save failed measurement"
            )

        values = self._normalize_values(
            result.values
        )

        encoded = self._encode_values(
            values
        )

        await self.initialize()

        async with transactions.transaction():

            await transactions.execute(
                """
                SET LOCAL statement_timeout
                    = '10000ms'
                """
            )

            await transactions.execute(
                """
                SET LOCAL lock_timeout
                    = '5000ms'
                """
            )

            await self._lock_device(
                result.key
            )

            await self._check_device(
                result.key
            )

            latest = await (
                self._get_latest_locked(
                    result.key
                )
            )

            if latest is None:

                return await self._insert(

                    result,

                    encoded,

                    "initial",

                    False
                )

            measured_at = result.measured_at

            confirmed_at = latest[
                "last_confirmed_at"
            ]

            previous_values = (
                self._decode_values(
                    latest["values_json"]
                )
            )

            previous_encoded = (
                self._encode_values(
                    previous_values
                )
            )

            unchanged = (
                encoded == previous_encoded
            )

            if measured_at < confirmed_at:

                raise CollectorStateError(
                    "Out-of-order measurement"
                )

            if measured_at == confirmed_at:

                if unchanged:

                    return "unchanged"

                raise CollectorStateError(
                    "Conflicting measurement timestamp"
                )

            confirmation_gap = (

                measured_at - confirmed_at

            ).total_seconds()

            elapsed = (

                measured_at
                - latest["measured_at"]

            ).total_seconds()

            gap_before = (

                confirmation_gap
                > self.max_confirmation_gap
            )

            if gap_before:

                return await self._insert(

                    result,

                    encoded,

                    "recovered",

                    True
                )

            if not self.policy.change_only:

                return await self._insert(

                    result,

                    encoded,

                    "sample",

                    False
                )

            if not unchanged:

                return await self._insert(

                    result,

                    encoded,

                    "changed",

                    False
                )

            if (
                elapsed
                >= self.policy.heartbeat_interval
            ):

                return await self._insert(

                    result,

                    encoded,

                    "heartbeat",

                    False
                )

            await transactions.execute(
                """
                UPDATE collector_measurements

                SET
                    last_confirmed_at = $1,

                    confirmation_count =
                        confirmation_count + 1

                WHERE id = $2

                    AND user_id = $3

                    AND device_id = $4
                """,

                measured_at,

                latest["id"],

                result.key.user_id,

                result.key.device_id
            )

            return "unchanged"

    def _serialize_row(self, row):

        return {

            "id": row["id"],

            "user_id": row["user_id"],

            "device_id": row["device_id"],

            "measured_at":
                row["measured_at"].isoformat(),

            "last_confirmed_at":
                row[
                    "last_confirmed_at"
                ].isoformat(),

            "values": self._decode_values(
                row["values_json"]
            ),

            "response_ms":
                row["response_ms"],

            "record_type":
                row["record_type"],

            "confirmation_count":
                row["confirmation_count"],

            "gap_before":
                row["gap_before"]
        }

    async def get_latest(self, key):

        if not isinstance(key, DeviceKey):

            raise CollectorValidationError(
                "Invalid device key"
            )

        await self.initialize()

        async with transactions.transaction():

            await self._check_device(

                key,

                require_enabled=False
            )

            row = await transactions.fetchrow(
                """
                SELECT *

                FROM collector_measurements

                WHERE user_id = $1

                    AND device_id = $2

                ORDER BY measured_at DESC

                LIMIT 1
                """,

                key.user_id,

                key.device_id
            )

            if row is None:

                return None

            return self._serialize_row(row)

    async def read_range(
        self,
        key,
        start,
        end,
        limit=1000
    ):

        if not isinstance(key, DeviceKey):

            raise CollectorValidationError(
                "Invalid device key"
            )

        start = validate_timestamp(start)

        end = validate_timestamp(end)

        if end <= start:

            raise CollectorValidationError(
                "Invalid measurement period"
            )

        if (
            type(limit) is not int
            or limit < 1
            or limit > 10000
        ):

            raise CollectorValidationError(
                "Invalid measurement limit"
            )

        await self.initialize()

        async with transactions.transaction():

            await self._check_device(

                key,

                require_enabled=False
            )

            rows = await transactions.fetch(
                """
                SELECT *

                FROM collector_measurements

                WHERE user_id = $1

                    AND device_id = $2

                    AND measured_at >= $3

                    AND measured_at < $4

                ORDER BY measured_at ASC

                LIMIT $5
                """,

                key.user_id,

                key.device_id,

                start,

                end,

                limit + 1
            )

            truncated = len(rows) > limit

            rows = rows[:limit]

            return {

                "user_id": key.user_id,

                "device_id": key.device_id,

                "start": start.isoformat(),

                "end": end.isoformat(),

                "count": len(rows),

                "truncated": truncated,

                "next_after": (

                    rows[-1][
                        "measured_at"
                    ].isoformat()

                    if truncated and rows

                    else None
                ),

                "measurements": [

                    self._serialize_row(row)

                    for row in rows
                ]
            }

    async def count(self, key):

        if not isinstance(key, DeviceKey):

            raise CollectorValidationError(
                "Invalid device key"
            )

        await self.initialize()

        async with transactions.transaction():

            await self._check_device(

                key,

                require_enabled=False
            )

            return await transactions.fetchval(
                """
                SELECT COUNT(*)

                FROM collector_measurements

                WHERE user_id = $1

                    AND device_id = $2
                """,

                key.user_id,

                key.device_id
            )

    def get_info(self):

        return {

            "version": self.version,

            "initialized": self._initialized,

            "table": "collector_measurements",

            "multi_user": True,

            "multi_device": True,

            "ownership_validation": True,

            "change_only":
                self.policy.change_only,

            "heartbeat_interval":
                self.policy.heartbeat_interval,

            "max_confirmation_gap":
                self.max_confirmation_gap,

            "statement_timeout_seconds": 10,

            "lock_timeout_seconds": 5,

            "duplicate_protection": True,

            "confirmation_tracking": True,

            "gap_tracking": True,

            "legacy_measurements_modified": False,

            "automatic_deletion": False,

            "control_allowed": False
        }


collector_storage = CollectorStorage()
