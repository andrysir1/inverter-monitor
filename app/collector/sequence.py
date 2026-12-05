
# FILE: app/collector/sequence.py
# VERSION: 1.0.0

import asyncio

from uuid import UUID

from app.core.transactions import transactions

from app.collector.base import (
    CollectorValidationError,
    CollectorStateError
)

from app.collector.idempotency import (
    collector_idempotency
)

from app.collector.spool import SpoolBatch


VERSION = "1.0.0"

MAX_SEQUENCE = 9223372036854775807


class SequenceError(CollectorStateError):
    pass


class SequenceGapError(SequenceError):
    pass


class SequenceConflictError(SequenceError):
    pass


class SequenceExpiredError(SequenceError):
    pass


class SequenceRecoveryError(SequenceError):
    pass


class CollectorSequence:

    version = VERSION

    def __init__(self, idempotency=None):

        self.idempotency = (
            idempotency
            if idempotency is not None
            else collector_idempotency
        )

        self._initialized = False
        self._initialize_lock = asyncio.Lock()

    @staticmethod
    def _validate_sequence(
        sequence,
        allow_zero=False
    ):

        minimum = 0 if allow_zero else 1

        if (
            type(sequence) is not int
            or sequence < minimum
            or sequence > MAX_SEQUENCE
        ):

            raise CollectorValidationError(
                "Invalid sequence number"
            )

        return sequence

    def _validate_writer(self, writer_id):

        return UUID(
            self.idempotency.validate_batch_id(
                writer_id
            )
        )

    @staticmethod
    def _require_root():

        if transactions.in_transaction():

            raise SequenceError(
                "Root transaction required"
            )

    async def initialize(self):

        if self._initialized:
            return

        self._require_root()

        async with self._initialize_lock:

            if self._initialized:
                return

            await self.idempotency.initialize()

            async with transactions.transaction():

                await transactions.execute(
                    """
                    CREATE TABLE IF NOT EXISTS
                    collector_writer_state
                    (
                        writer_id UUID PRIMARY KEY,

                        committed_sequence BIGINT
                            NOT NULL DEFAULT 0,

                        acknowledged_sequence BIGINT
                            NOT NULL DEFAULT 0,

                        created_at TIMESTAMPTZ
                            NOT NULL DEFAULT NOW(),

                        updated_at TIMESTAMPTZ
                            NOT NULL DEFAULT NOW(),

                        CHECK (
                            committed_sequence >= 0
                        ),

                        CHECK (
                            acknowledged_sequence >= 0
                        ),

                        CHECK (
                            acknowledged_sequence
                            <= committed_sequence
                        )
                    )
                    """
                )

                await transactions.execute(
                    """
                    CREATE TABLE IF NOT EXISTS
                    collector_sequence_receipts
                    (
                        writer_id UUID NOT NULL,

                        sequence BIGINT NOT NULL,

                        batch_id UUID NOT NULL UNIQUE,

                        acknowledged_at TIMESTAMPTZ,

                        PRIMARY KEY (
                            writer_id,
                            sequence
                        ),

                        FOREIGN KEY (writer_id)
                            REFERENCES
                            collector_writer_state
                            (writer_id),

                        FOREIGN KEY (batch_id)
                            REFERENCES
                            collector_batch_receipts
                            (batch_id),

                        CHECK (sequence >= 1)
                    )
                    """
                )

                await transactions.execute(
                    """
                    CREATE INDEX IF NOT EXISTS
                    collector_sequence_ack_idx

                    ON collector_sequence_receipts
                    (acknowledged_at)

                    WHERE acknowledged_at IS NOT NULL
                    """
                )

            self._initialized = True

    @staticmethod
    async def _configure_transaction():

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

    @staticmethod
    async def _lock_writer(writer_id):

        return await transactions.fetchrow(
            """
            SELECT
                writer_id,
                committed_sequence,
                acknowledged_sequence

            FROM collector_writer_state

            WHERE writer_id = $1

            FOR UPDATE
            """,
            writer_id
        )

    @staticmethod
    def _state_result(row):

        return {
            "writer_id": str(row["writer_id"]),

            "committed_sequence":
                row["committed_sequence"],

            "acknowledged_sequence":
                row["acknowledged_sequence"]
        }

    async def register_writer(self, writer_id):

        self._require_root()

        writer = self._validate_writer(writer_id)

        await self.initialize()

        async with transactions.transaction():

            await self._configure_transaction()

            await transactions.execute(
                """
                INSERT INTO collector_writer_state
                (writer_id)

                VALUES ($1)

                ON CONFLICT (writer_id)
                DO NOTHING
                """,
                writer
            )

            state = await self._lock_writer(
                writer
            )

            if state is None:

                raise SequenceError(
                    "Writer registration failed"
                )

            result = self._state_result(state)

        return result

    async def get_writer_state(self, writer_id):

        self._require_root()

        writer = self._validate_writer(writer_id)

        await self.initialize()

        row = await transactions.fetchrow(
            """
            SELECT
                writer_id,
                committed_sequence,
                acknowledged_sequence

            FROM collector_writer_state

            WHERE writer_id = $1
            """,
            writer
        )

        if row is None:
            return None

        return self._state_result(row)

    async def verify_recovery(
        self,
        writer_id,
        next_sequence,
        local_ack_sequence,
        remote_ack_sequence
    ):

        self._require_root()

        self._validate_sequence(next_sequence)

        self._validate_sequence(
            local_ack_sequence,
            allow_zero=True
        )

        self._validate_sequence(
            remote_ack_sequence,
            allow_zero=True
        )

        if not (
            remote_ack_sequence
            <= local_ack_sequence
            < next_sequence
        ):

            raise SequenceRecoveryError(
                "Invalid local sequence state"
            )

        state = await self.get_writer_state(
            writer_id
        )

        if state is None:

            if (
                local_ack_sequence != 0
                or remote_ack_sequence != 0
            ):

                raise SequenceRecoveryError(
                    "Previously acknowledged writer missing"
                )

            state = await self.register_writer(
                writer_id
            )

        committed = state["committed_sequence"]

        acknowledged = state[
            "acknowledged_sequence"
        ]

        if committed < local_ack_sequence:

            raise SequenceRecoveryError(
                "PostgreSQL state is older than SQLite"
            )

        if acknowledged < remote_ack_sequence:

            raise SequenceRecoveryError(
                "PostgreSQL acknowledgement regression"
            )

        if acknowledged > local_ack_sequence:

            raise SequenceRecoveryError(
                "SQLite acknowledgement state is outdated"
            )

        if committed >= next_sequence:

            raise SequenceRecoveryError(
                "SQLite sequence state is outdated"
            )

        return {
            **state,

            "next_sequence": next_sequence,

            "local_ack_sequence":
                local_ack_sequence,

            "remote_ack_sequence":
                remote_ack_sequence,

            "pending_remote_acknowledgements":
                local_ack_sequence - acknowledged,

            "recovery_valid": True
        }

    async def save_batch(self, batch):

        self._require_root()

        if not isinstance(batch, SpoolBatch):

            raise CollectorValidationError(
                "SpoolBatch required"
            )

        writer = self._validate_writer(
            batch.writer_id
        )

        sequence = self._validate_sequence(
            batch.sequence
        )

        batch_uuid = UUID(
            self.idempotency.validate_batch_id(
                batch.batch_id
            )
        )

        if (
            type(batch.measurement_count) is not int
            or not 1 <= batch.measurement_count <= 50
        ):

            raise CollectorValidationError(
                "Invalid spool measurement count"
            )

        # Validate stored bytes and SHA-256 before
        # opening the PostgreSQL transaction.

        results = batch.to_results()

        payload = self.idempotency.prepare_payload(
            results
        )

        calculated_hash = (
            self.idempotency.calculate_hash(
                payload
            )
        )

        if calculated_hash != batch.payload_hash:

            raise SequenceConflictError(
                "Payload hash mismatch"
            )

        if len(results) != batch.measurement_count:

            raise SequenceConflictError(
                "Measurement count mismatch"
            )

        await self.initialize()

        async with transactions.transaction():

            await self._configure_transaction()

            state = await self._lock_writer(
                writer
            )

            if state is None:

                raise SequenceRecoveryError(
                    "Writer is not registered"
                )

            committed = state[
                "committed_sequence"
            ]

            acknowledged = state[
                "acknowledged_sequence"
            ]

            if sequence > committed + 1:

                raise SequenceGapError(
                    "Previous sequence is missing"
                )

            if sequence <= committed:

                receipt = await transactions.fetchrow(
                    """
                    SELECT
                        s.batch_id,
                        r.payload_hash,
                        r.measurement_count,
                        r.result_json,
                        r.committed_at

                    FROM collector_sequence_receipts s

                    JOIN collector_batch_receipts r
                        ON r.batch_id = s.batch_id

                    WHERE s.writer_id = $1
                        AND s.sequence = $2
                    """,
                    writer,
                    sequence
                )

                if receipt is None:

                    if sequence <= acknowledged:

                        raise SequenceExpiredError(
                            "Old sequence receipt unavailable"
                        )

                    raise SequenceRecoveryError(
                        "Unacknowledged receipt missing"
                    )

                if (
                    receipt["batch_id"] != batch_uuid

                    or receipt["payload_hash"]
                    != batch.payload_hash

                    or receipt["measurement_count"]
                    != batch.measurement_count
                ):

                    raise SequenceConflictError(
                        "Existing sequence identity conflict"
                    )

                if (
                    receipt["committed_at"] is None
                    or receipt["result_json"] is None
                ):

                    raise SequenceRecoveryError(
                        "Incomplete sequence receipt"
                    )

                result = (
                    self.idempotency.decode_result(
                        receipt["result_json"]
                    )
                )

                if (
                    result.get("total")
                    != batch.measurement_count
                ):

                    raise SequenceRecoveryError(
                        "Stored result count mismatch"
                    )

                replayed = True

            else:

                existing = await transactions.fetchval(
                    """
                    SELECT batch_id

                    FROM collector_batch_receipts

                    WHERE batch_id = $1
                    """,
                    batch_uuid
                )

                if existing is not None:

                    raise SequenceConflictError(
                        "Batch identifier already used"
                    )

                result = (
                    await self.idempotency
                    .save_batch_in_transaction(
                        batch.batch_id,
                        results,
                        expected_payload_hash=(
                            batch.payload_hash
                        )
                    )
                )

                if result.get("replayed"):

                    raise SequenceConflictError(
                        "Unexpected batch replay"
                    )

                if (
                    result.get("total")
                    != batch.measurement_count
                ):

                    raise SequenceError(
                        "Batch result count mismatch"
                    )

                await transactions.execute(
                    """
                    INSERT INTO
                    collector_sequence_receipts
                    (
                        writer_id,
                        sequence,
                        batch_id
                    )

                    VALUES ($1, $2, $3)
                    """,
                    writer,
                    sequence,
                    batch_uuid
                )

                updated = await transactions.fetchval(
                    """
                    UPDATE collector_writer_state

                    SET
                        committed_sequence = $2,
                        updated_at = NOW()

                    WHERE writer_id = $1

                        AND committed_sequence = $3

                    RETURNING committed_sequence
                    """,
                    writer,
                    sequence,
                    committed
                )

                if updated != sequence:

                    raise SequenceError(
                        "Writer sequence update failed"
                    )

                committed = sequence
                replayed = False

        # The root transaction has committed.
        # Only now is local acknowledgement allowed.

        result = dict(result)

        result.pop("transaction_pending", None)

        return {
            **result,

            "writer_id": batch.writer_id,

            "sequence": sequence,

            "batch_id": batch.batch_id,

            "payload_hash": batch.payload_hash,

            "measurement_count":
                batch.measurement_count,

            "committed_sequence": committed,

            "acknowledged_sequence":
                acknowledged,

            "replayed": replayed,

            "transaction_pending": False,

            "durable_commit": True
        }

    async def acknowledge(
        self,
        writer_id,
        sequence
    ):

        # Call only after durable SQLite commit.

        self._require_root()

        writer = self._validate_writer(
            writer_id
        )

        sequence = self._validate_sequence(
            sequence,
            allow_zero=True
        )

        await self.initialize()

        async with transactions.transaction():

            await self._configure_transaction()

            state = await self._lock_writer(
                writer
            )

            if state is None:

                raise SequenceRecoveryError(
                    "Writer is not registered"
                )

            committed = state[
                "committed_sequence"
            ]

            previous = state[
                "acknowledged_sequence"
            ]

            if sequence > committed:

                raise SequenceConflictError(
                    "Acknowledgement exceeds committed state"
                )

            if sequence <= previous:

                result = {
                    "writer_id": writer_id,

                    "committed_sequence":
                        committed,

                    "acknowledged_sequence":
                        previous,

                    "newly_acknowledged": 0,

                    "replayed": True
                }

            else:

                count = await transactions.fetchval(
                    """
                    WITH updated AS
                    (
                        UPDATE
                        collector_sequence_receipts

                        SET acknowledged_at =
                            clock_timestamp()

                        WHERE writer_id = $1

                            AND sequence > $2

                            AND sequence <= $3

                            AND acknowledged_at IS NULL

                        RETURNING sequence
                    )

                    SELECT COUNT(*)
                    FROM updated
                    """,
                    writer,
                    previous,
                    sequence
                )

                expected = sequence - previous

                if count != expected:

                    raise SequenceRecoveryError(
                        "Acknowledgement receipt range mismatch"
                    )

                updated = await transactions.fetchval(
                    """
                    UPDATE collector_writer_state

                    SET
                        acknowledged_sequence = $2,
                        updated_at = NOW()

                    WHERE writer_id = $1

                        AND acknowledged_sequence = $3

                    RETURNING acknowledged_sequence
                    """,
                    writer,
                    sequence,
                    previous
                )

                if updated != sequence:

                    raise SequenceError(
                        "Acknowledgement update failed"
                    )

                result = {
                    "writer_id": writer_id,

                    "committed_sequence":
                        committed,

                    "acknowledged_sequence":
                        sequence,

                    "newly_acknowledged":
                        expected,

                    "replayed": False
                }

        return {
            **result,
            "durable_commit": True
        }

    def get_info(self):

        return {
            "version": self.version,

            "initialized": self._initialized,

            "stable_writer_state": True,

            "explicit_writer_registration": True,

            "monotonic_sequence": True,

            "atomic_sequence_commit": True,

            "sequence_gap_detection": True,

            "sequence_conflict_detection": True,

            "expired_sequence_protection": True,

            "cumulative_acknowledgement": True,

            "recovery_state_validation": True,

            "automatic_receipt_cleanup": False,

            "automatic_activation": False,

            "experimental": True,

            "legacy_poller_modified": False
        }


collector_sequence = CollectorSequence()
