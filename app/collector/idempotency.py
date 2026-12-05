# app/collector/idempotency.py
# Version: 1.0.0

import asyncio
import hashlib
import json

from uuid import UUID, uuid4

from app.core.transactions import transactions

from app.collector.base import (
    CollectorValidationError,
    CollectorStateError
)

from app.collector.batch_storage import (
    collector_batch_storage
)


class CollectorIdempotency:

    version = "1.0.0"

    def __init__(self, storage=None):

        self.storage = (
            storage
            if storage is not None
            else collector_batch_storage
        )

        self._initialized = False

        self._initialize_lock = asyncio.Lock()

    @staticmethod
    def new_batch_id():

        return str(uuid4())

    @staticmethod
    def validate_batch_id(batch_id):

        if not isinstance(batch_id, str):

            raise CollectorValidationError(
                "Invalid batch identifier"
            )

        try:

            parsed = UUID(batch_id)

        except (ValueError, TypeError):

            raise CollectorValidationError(
                "Invalid batch identifier"
            ) from None

        if (
            parsed.version != 4
            or str(parsed) != batch_id
        ):

            raise CollectorValidationError(
                "Invalid batch identifier format"
            )

        return batch_id

    @staticmethod
    def encode_json(value):

        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":")
        )

    def prepare_payload(self, results):

        prepared = self.storage._prepare(results)

        if not prepared:

            raise CollectorValidationError(
                "Empty idempotent batch"
            )

        payload = []

        for item in sorted(
            prepared,
            key=lambda row: row["index"]
        ):

            result = item["result"]

            payload.append({
                "user_id": result.key.user_id,
                "device_id": result.key.device_id,
                "measured_at":
                    result.measured_at.isoformat(),
                "values": item["values"],
                "response_ms": result.response_ms
            })

        return payload

    def calculate_hash(self, payload):

        encoded = self.encode_json({
            "format_version": 1,
            "measurements": payload
        })

        return hashlib.sha256(
            encoded.encode("utf-8")
        ).hexdigest()

    def decode_result(self, value):

        if isinstance(value, str):

            value = json.loads(value)

        if not isinstance(value, dict):

            raise CollectorStateError(
                "Invalid stored batch receipt"
            )

        return value

    async def initialize(self):

        if self._initialized:

            return

        async with self._initialize_lock:

            if self._initialized:

                return

            await self.storage.initialize()

            if transactions.in_transaction():

                raise CollectorStateError(
                    "Initialization requires root context"
                )

            async with transactions.transaction():

                await transactions.execute(
                    """
                    CREATE TABLE IF NOT EXISTS
                    collector_batch_receipts
                    (
                        batch_id UUID PRIMARY KEY,

                        payload_hash TEXT NOT NULL,

                        measurement_count INTEGER
                            NOT NULL,

                        result_json JSONB,

                        created_at TIMESTAMPTZ
                            NOT NULL DEFAULT NOW(),

                        committed_at TIMESTAMPTZ,

                        CHECK (
                            length(payload_hash) = 64
                        ),

                        CHECK (
                            measurement_count > 0
                        ),

                        CHECK (
                            (
                                result_json IS NULL
                                AND committed_at IS NULL
                            )
                            OR
                            (
                                result_json IS NOT NULL
                                AND committed_at IS NOT NULL
                            )
                        )
                    )
                    """
                )

            self._initialized = True

    async def save_batch(
        self,
        batch_id,
        results
    ):

        batch_id = self.validate_batch_id(
            batch_id
        )

        payload = self.prepare_payload(results)

        payload_hash = self.calculate_hash(
            payload
        )

        measurement_count = len(payload)

        # Create an independent snapshot so that
        # caller-side changes cannot alter the
        # measurements while awaiting PostgreSQL.

        from datetime import datetime

        from app.collector.base import (
            DeviceKey,
            PollResult
        )

        snapshot = tuple(

            PollResult(
                key=DeviceKey(
                    user_id=item["user_id"],
                    device_id=item["device_id"]
                ),
                success=True,
                measured_at=datetime.fromisoformat(
                    item["measured_at"]
                ),
                values=dict(item["values"]),
                response_ms=item["response_ms"]
            )

            for item in payload
        )

        if transactions.in_transaction():

            raise CollectorStateError(
                "Batch requires root transaction"
            )

        await self.initialize()

        replayed = False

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

            await transactions.execute(
                """
                SET LOCAL synchronous_commit = on
                """
            )

            inserted = await transactions.fetchval(
                """
                INSERT INTO collector_batch_receipts
                (
                    batch_id,
                    payload_hash,
                    measurement_count
                )
                VALUES ($1, $2, $3)

                ON CONFLICT (batch_id)
                DO NOTHING

                RETURNING batch_id
                """,
                UUID(batch_id),
                payload_hash,
                measurement_count
            )

            if inserted is None:

                receipt = await transactions.fetchrow(
                    """
                    SELECT
                        payload_hash,
                        measurement_count,
                        result_json,
                        committed_at

                    FROM collector_batch_receipts

                    WHERE batch_id = $1
                    """,
                    UUID(batch_id)
                )

                if receipt is None:

                    raise CollectorStateError(
                        "Batch receipt unavailable"
                    )

                if (
                    receipt["payload_hash"]
                    != payload_hash

                    or receipt["measurement_count"]
                    != measurement_count
                ):

                    raise CollectorStateError(
                        "Batch identifier conflict"
                    )

                if (
                    receipt["committed_at"] is None

                    or receipt["result_json"] is None
                ):

                    raise CollectorStateError(
                        "Incomplete batch receipt"
                    )

                result = self.decode_result(
                    receipt["result_json"]
                )

                replayed = True

            else:

                # Existing batch storage uses a nested
                # transaction on the same connection.
                # The outer transaction controls commit.

                result = await self.storage.save_batch(
                    snapshot
                )

                if (
                    result["total"]
                    != measurement_count
                ):

                    raise CollectorStateError(
                        "Batch result count mismatch"
                    )

                updated = await transactions.fetchval(
                    """
                    UPDATE collector_batch_receipts

                    SET
                        result_json = $2::jsonb,
                        committed_at = NOW()

                    WHERE batch_id = $1

                        AND committed_at IS NULL

                    RETURNING batch_id
                    """,
                    UUID(batch_id),
                    self.encode_json(result)
                )

                if updated is None:

                    raise CollectorStateError(
                        "Batch receipt update failed"
                    )

        # Return only after the root transaction
        # has successfully committed.

        return {
            **result,
            "batch_id": batch_id,
            "replayed": replayed
        }

    def get_info(self):

        return {
            "version": self.version,
            "initialized": self._initialized,
            "batch_id_format": "uuid4",
            "payload_hash": "sha256",
            "payload_format_version": 1,
            "atomic_receipt": True,
            "duplicate_batch_protection": True,
            "payload_conflict_detection": True,
            "automatic_receipt_deletion": False,
            "durable_queue_implemented": False,
            "experimental": True,
            "automatic_activation": False,
            "legacy_poller_modified": False
        }


collector_idempotency = CollectorIdempotency()
