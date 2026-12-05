
# app/collector/batch_storage.py
# Version: 1.0.0

import json

from app.core.transactions import transactions

from app.collector.base import (
    PollResult,
    CollectorValidationError,
    CollectorStateError
)

from app.collector.storage import CollectorStorage


class CollectorBatchStorage(CollectorStorage):

    version = "1.0.0"

    def __init__(
        self,
        policy=None,
        max_confirmation_gap=30.0,
        max_batch_size=100
    ):

        super().__init__(
            policy=policy,
            max_confirmation_gap=max_confirmation_gap
        )

        if (
            type(max_batch_size) is not int
            or max_batch_size < 1
            or max_batch_size > 500
        ):

            raise CollectorValidationError(
                "Invalid batch size"
            )

        self.max_batch_size = max_batch_size

    @staticmethod
    def _json(data):

        return json.dumps(
            data,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":")
        )

    @staticmethod
    def _device_tuple(key):

        return (
            key.user_id,
            key.device_id
        )

    def _prepare(self, results):

        if not isinstance(
            results,
            (list, tuple)
        ):

            raise CollectorValidationError(
                "Invalid batch"
            )

        if len(results) > self.max_batch_size:

            raise CollectorValidationError(
                "Batch size exceeded"
            )

        prepared = []

        for index, result in enumerate(results):

            if not isinstance(result, PollResult):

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

            prepared.append({
                "index": index,
                "result": result,
                "key": self._device_tuple(result.key),
                "values": values,
                "encoded": self._encode_values(values)
            })

        prepared.sort(
            key=lambda item: (
                item["key"],
                item["result"].measured_at,
                item["index"]
            )
        )

        return prepared

    def _prepare_keys(self, prepared):

        keys = {}

        for item in prepared:

            result = item["result"]

            keys[item["key"]] = {
                "user_id": result.key.user_id,
                "device_id": result.key.device_id,
                "lock_key": self._lock_key(result.key)
            }

        return list(keys.values())

    async def _lock_devices_batch(self, keys):

        await transactions.fetch(
            """
            SELECT pg_advisory_xact_lock(
                lock_id
            )
            FROM (
                SELECT DISTINCT
                    hashtextextended(lock_key, 0)
                    AS lock_id
                FROM jsonb_to_recordset($1::jsonb)
                AS k(
                    lock_key TEXT
                )
                ORDER BY lock_id
            ) AS ordered_locks
            """,
            self._json(keys)
        )

    async def _check_devices_batch(self, keys):

        rows = await transactions.fetch(
            """
            SELECT
                d.user_id,
                d.device_id,
                d.enabled AS device_enabled,
                u.is_active AS user_active

            FROM jsonb_to_recordset($1::jsonb)
            AS k(
                user_id TEXT,
                device_id TEXT
            )

            JOIN registered_devices d
                ON d.user_id = k.user_id
                AND d.device_id = k.device_id

            JOIN users u
                ON u.id = d.user_id

            ORDER BY
                d.user_id,
                d.device_id

            FOR SHARE OF d, u
            """,
            self._json(keys)
        )

        if len(rows) != len(keys):

            raise CollectorStateError(
                "Registered device unavailable"
            )

        for row in rows:

            if not row["user_active"]:

                raise CollectorStateError(
                    "User unavailable"
                )

            if not row["device_enabled"]:

                raise CollectorStateError(
                    "Device disabled"
                )

    async def _read_latest_batch(self, keys):

        rows = await transactions.fetch(
            """
            SELECT
                m.id,
                m.user_id,
                m.device_id,
                m.measured_at,
                m.last_confirmed_at,
                m.values_json,
                m.confirmation_count,
                m.record_type,
                m.gap_before

            FROM jsonb_to_recordset($1::jsonb)
            AS k(
                user_id TEXT,
                device_id TEXT
            )

            CROSS JOIN LATERAL (

                SELECT
                    id,
                    user_id,
                    device_id,
                    measured_at,
                    last_confirmed_at,
                    values_json,
                    confirmation_count,
                    record_type,
                    gap_before

                FROM collector_measurements

                WHERE user_id = k.user_id
                    AND device_id = k.device_id

                ORDER BY measured_at DESC

                LIMIT 1

                FOR UPDATE

            ) AS m
            """,
            self._json(keys)
        )

        latest = {}

        for row in rows:

            key = (
                row["user_id"],
                row["device_id"]
            )

            values = self._decode_values(
                row["values_json"]
            )

            latest[key] = {
                "id": row["id"],
                "user_id": row["user_id"],
                "device_id": row["device_id"],
                "measured_at": row["measured_at"],
                "last_confirmed_at":
                    row["last_confirmed_at"],
                "values": values,
                "encoded":
                    self._encode_values(values),
                "confirmation_count":
                    row["confirmation_count"],
                "record_type":
                    row["record_type"],
                "gap_before":
                    row["gap_before"],
                "pending_insert": False
            }

        return latest

    @staticmethod
    def _new_record(
        item,
        record_type,
        gap_before
    ):

        result = item["result"]

        return {
            "id": None,
            "user_id": result.key.user_id,
            "device_id": result.key.device_id,
            "measured_at": result.measured_at,
            "last_confirmed_at": result.measured_at,
            "values": item["values"],
            "encoded": item["encoded"],
            "response_ms": result.response_ms,
            "record_type": record_type,
            "confirmation_count": 1,
            "gap_before": gap_before,
            "pending_insert": True
        }

    def _build_operations(
        self,
        prepared,
        latest
    ):

        inserts = []
        updates = {}

        outcomes = [
            None
            for _ in prepared
        ]

        for item in prepared:

            key = item["key"]

            result = item["result"]

            index = item["index"]

            previous = latest.get(key)

            measured_at = result.measured_at

            record_type = None

            gap_before = False

            if previous is None:

                record_type = "initial"

            else:

                confirmed_at = previous[
                    "last_confirmed_at"
                ]

                unchanged = (
                    item["encoded"]
                    == previous["encoded"]
                )

                if measured_at < confirmed_at:

                    raise CollectorStateError(
                        "Out-of-order measurement"
                    )

                if measured_at == confirmed_at:

                    if unchanged:

                        outcomes[index] = "unchanged"

                        continue

                    raise CollectorStateError(
                        "Conflicting measurement timestamp"
                    )

                confirmation_gap = (
                    measured_at - confirmed_at
                ).total_seconds()

                elapsed = (
                    measured_at
                    - previous["measured_at"]
                ).total_seconds()

                if (
                    confirmation_gap
                    > self.max_confirmation_gap
                ):

                    record_type = "recovered"

                    gap_before = True

                elif not self.policy.change_only:

                    record_type = "sample"

                elif not unchanged:

                    record_type = "changed"

                elif (
                    elapsed
                    >= self.policy.heartbeat_interval
                ):

                    record_type = "heartbeat"

                else:

                    previous[
                        "last_confirmed_at"
                    ] = measured_at

                    previous[
                        "confirmation_count"
                    ] += 1

                    if not previous["pending_insert"]:

                        updates[
                            previous["id"]
                        ] = previous

                    outcomes[index] = "unchanged"

                    continue

            new_record = self._new_record(
                item,
                record_type,
                gap_before
            )

            inserts.append(new_record)

            latest[key] = new_record

            outcomes[index] = "saved"

        return (
            inserts,
            list(updates.values()),
            outcomes
        )

    async def _update_batch(self, updates):

        if not updates:

            return 0

        payload = []

        for row in updates:

            payload.append({
                "id": row["id"],
                "user_id": row["user_id"],
                "device_id": row["device_id"],
                "last_confirmed_at":
                    row["last_confirmed_at"].isoformat(),
                "confirmation_count":
                    row["confirmation_count"]
            })

        rows = await transactions.fetch(
            """
            UPDATE collector_measurements AS m

            SET
                last_confirmed_at =
                    p.last_confirmed_at,

                confirmation_count =
                    p.confirmation_count

            FROM jsonb_to_recordset($1::jsonb)
            AS p(
                id BIGINT,
                user_id TEXT,
                device_id TEXT,
                last_confirmed_at TIMESTAMPTZ,
                confirmation_count INTEGER
            )

            WHERE m.id = p.id

                AND m.user_id = p.user_id

                AND m.device_id = p.device_id

                AND p.last_confirmed_at
                    >= m.last_confirmed_at

                AND p.confirmation_count
                    >= m.confirmation_count

            RETURNING m.id
            """,
            self._json(payload)
        )

        if len(rows) != len(payload):

            raise CollectorStateError(
                "Batch confirmation conflict"
            )

        return len(rows)

    async def _insert_batch(self, inserts):

        if not inserts:

            return 0

        payload = []

        for row in inserts:

            payload.append({
                "user_id": row["user_id"],
                "device_id": row["device_id"],
                "measured_at":
                    row["measured_at"].isoformat(),
                "last_confirmed_at":
                    row["last_confirmed_at"].isoformat(),
                "values_json": row["values"],
                "response_ms": row["response_ms"],
                "record_type": row["record_type"],
                "confirmation_count":
                    row["confirmation_count"],
                "gap_before": row["gap_before"]
            })

        rows = await transactions.fetch(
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

            SELECT
                p.user_id,
                p.device_id,
                p.measured_at,
                p.last_confirmed_at,
                p.values_json,
                p.response_ms,
                p.record_type,
                p.confirmation_count,
                p.gap_before

            FROM jsonb_to_recordset($1::jsonb)
            AS p(
                user_id TEXT,
                device_id TEXT,
                measured_at TIMESTAMPTZ,
                last_confirmed_at TIMESTAMPTZ,
                values_json JSONB,
                response_ms DOUBLE PRECISION,
                record_type TEXT,
                confirmation_count INTEGER,
                gap_before BOOLEAN
            )

            ORDER BY
                p.user_id,
                p.device_id,
                p.measured_at

            ON CONFLICT (
                user_id,
                device_id,
                measured_at
            )

            DO NOTHING

            RETURNING id
            """,
            self._json(payload)
        )

        if len(rows) != len(payload):

            raise CollectorStateError(
                "Batch measurement insert conflict"
            )

        return len(rows)

    async def save_batch(self, results):

        prepared = self._prepare(results)

        if not prepared:

            return {
                "total": 0,
                "saved": 0,
                "unchanged": 0,
                "inserted_rows": 0,
                "updated_rows": 0,
                "outcomes": []
            }

        keys = self._prepare_keys(prepared)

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

            await self._lock_devices_batch(keys)

            await self._check_devices_batch(keys)

            latest = await self._read_latest_batch(
                keys
            )

            (
                inserts,
                updates,
                outcomes
            ) = self._build_operations(
                prepared,
                latest
            )

            updated_rows = await self._update_batch(
                updates
            )

            inserted_rows = await self._insert_batch(
                inserts
            )

        return {
            "total": len(prepared),
            "saved": outcomes.count("saved"),
            "unchanged": outcomes.count("unchanged"),
            "inserted_rows": inserted_rows,
            "updated_rows": updated_rows,
            "outcomes": outcomes
        }

    def get_info(self):

        info = super().get_info()

        info.update({
            "version": self.version,
            "batch_supported": True,
            "max_batch_size": self.max_batch_size,
            "atomic_batch": True,
            "bulk_device_validation": True,
            "bulk_latest_read": True,
            "bulk_insert": True,
            "bulk_confirmation": True,
            "ordered_device_locks": True,
            "multiple_samples_per_device": True,
            "experimental": True,
            "automatic_activation": False,
            "legacy_poller_modified": False
        })

        return info


collector_batch_storage = CollectorBatchStorage()
