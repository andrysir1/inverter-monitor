
# FILE: app/collector/receipt_cleanup.py
# VERSION: 1.0.0

import asyncio
import math

from app.core.transactions import transactions

from app.collector.base import (
    CollectorValidationError,
    CollectorStateError
)

from app.collector.sequence import (
    collector_sequence
)


VERSION = "1.0.0"

DEFAULT_RETENTION_HOURS = 24
DEFAULT_INTERVAL_SECONDS = 900
DEFAULT_BATCH_LIMIT = 1000

DEFAULT_WARNING_BYTES = 512 * 1024 * 1024
DEFAULT_CRITICAL_BYTES = 1024 * 1024 * 1024


class ReceiptCleanupError(CollectorStateError):
    pass


class CollectorReceiptCleanup:

    version = VERSION

    def __init__(
        self,
        sequence_service=None,
        retention_hours=DEFAULT_RETENTION_HOURS,
        interval_seconds=DEFAULT_INTERVAL_SECONDS,
        batch_limit=DEFAULT_BATCH_LIMIT,
        warning_bytes=DEFAULT_WARNING_BYTES,
        critical_bytes=DEFAULT_CRITICAL_BYTES
    ):

        if (
            type(retention_hours) not in (int, float)
            or not math.isfinite(retention_hours)
            or retention_hours < 24
        ):

            raise CollectorValidationError(
                "Receipt retention must be at least 24 hours"
            )

        if (
            type(interval_seconds) is not int
            or interval_seconds < 900
        ):

            raise CollectorValidationError(
                "Cleanup interval must be at least 900 seconds"
            )

        if (
            type(batch_limit) is not int
            or not 1 <= batch_limit <= 1000
        ):

            raise CollectorValidationError(
                "Invalid cleanup batch limit"
            )

        if (
            type(warning_bytes) is not int
            or type(critical_bytes) is not int
            or not 0 < warning_bytes < critical_bytes
        ):

            raise CollectorValidationError(
                "Invalid receipt storage thresholds"
            )

        self.sequence_service = (
            sequence_service
            if sequence_service is not None
            else collector_sequence
        )

        self.retention_hours = retention_hours
        self.interval_seconds = interval_seconds
        self.batch_limit = batch_limit

        self.warning_bytes = warning_bytes
        self.critical_bytes = critical_bytes

        self._lock = asyncio.Lock()

        self._completed_runs = 0
        self._failed_runs = 0
        self._deleted_receipts = 0

    @staticmethod
    def _require_root():

        if transactions.in_transaction():

            raise ReceiptCleanupError(
                "Cleanup requires root transaction"
            )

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

    async def cleanup_once(self):

        self._require_root()

        async with self._lock:

            try:

                await self.sequence_service.initialize()

                async with transactions.transaction():

                    await self._configure_transaction()

                    candidates = await transactions.fetch(
                        """
                        SELECT
                            s.writer_id,
                            s.sequence,
                            s.batch_id

                        FROM collector_sequence_receipts s

                        JOIN collector_writer_state w
                            ON w.writer_id = s.writer_id

                        JOIN collector_batch_receipts r
                            ON r.batch_id = s.batch_id

                        WHERE
                            s.acknowledged_at IS NOT NULL

                            AND s.acknowledged_at
                                <= clock_timestamp()
                                - (
                                    $1::double precision
                                    * INTERVAL '1 hour'
                                )

                            AND s.sequence
                                <= w.acknowledged_sequence

                            AND s.sequence
                                <= w.committed_sequence

                            AND r.committed_at IS NOT NULL

                            AND r.result_json IS NOT NULL

                        ORDER BY
                            s.acknowledged_at,
                            s.writer_id,
                            s.sequence

                        LIMIT $2

                        FOR UPDATE OF s SKIP LOCKED
                        """,
                        float(self.retention_hours),
                        self.batch_limit
                    )

                    batch_ids = [
                        row["batch_id"]
                        for row in candidates
                    ]

                    expected = len(batch_ids)

                    deleted_sequences = 0
                    deleted_receipts = 0

                    if expected:

                        deleted_sequences = (
                            await transactions.fetchval(
                                """
                                WITH removed AS
                                (
                                    DELETE FROM
                                    collector_sequence_receipts

                                    WHERE batch_id
                                        = ANY($1::uuid[])

                                    AND acknowledged_at
                                        IS NOT NULL

                                    AND acknowledged_at
                                        <= clock_timestamp()
                                        - (
                                            $2::double precision
                                            * INTERVAL '1 hour'
                                        )

                                    RETURNING batch_id
                                )

                                SELECT COUNT(*)
                                FROM removed
                                """,
                                batch_ids,
                                float(self.retention_hours)
                            )
                        )

                        if deleted_sequences != expected:

                            raise ReceiptCleanupError(
                                "Sequence receipt deletion mismatch"
                            )

                        deleted_receipts = (
                            await transactions.fetchval(
                                """
                                WITH removed AS
                                (
                                    DELETE FROM
                                    collector_batch_receipts

                                    WHERE batch_id
                                        = ANY($1::uuid[])

                                    AND committed_at
                                        IS NOT NULL

                                    AND result_json
                                        IS NOT NULL

                                    RETURNING batch_id
                                )

                                SELECT COUNT(*)
                                FROM removed
                                """,
                                batch_ids
                            )
                        )

                        if deleted_receipts != expected:

                            raise ReceiptCleanupError(
                                "Batch receipt deletion mismatch"
                            )

                # Update counters only after root commit.

                self._completed_runs += 1

                self._deleted_receipts += (
                    deleted_receipts
                )

                return {
                    "deleted_receipts":
                        deleted_receipts,

                    "deleted_sequence_receipts":
                        deleted_sequences,

                    "retention_hours":
                        self.retention_hours,

                    "batch_limit":
                        self.batch_limit,

                    "batch_limit_reached":
                        expected == self.batch_limit,

                    "durable_commit": True
                }

            except Exception:

                self._failed_runs += 1

                raise

    async def get_status(self):

        self._require_root()

        await self.sequence_service.initialize()

        async with transactions.transaction():

            await self._configure_transaction()

            counts = await transactions.fetchrow(
                """
                SELECT
                    COUNT(*) AS sequence_receipts,

                    COUNT(*) FILTER (
                        WHERE acknowledged_at IS NULL
                    ) AS unacknowledged_receipts,

                    COUNT(*) FILTER (
                        WHERE acknowledged_at IS NOT NULL
                    ) AS acknowledged_receipts,

                    MIN(acknowledged_at)
                        AS oldest_acknowledged_at

                FROM collector_sequence_receipts
                """
            )

            batch_counts = await transactions.fetchrow(
                """
                SELECT
                    COUNT(*) AS batch_receipts,

                    COUNT(*) FILTER (
                        WHERE committed_at IS NULL
                        OR result_json IS NULL
                    ) AS incomplete_receipts,

                    MIN(created_at)
                        AS oldest_receipt_at

                FROM collector_batch_receipts
                """
            )

            eligible = await transactions.fetchval(
                """
                SELECT COUNT(*)

                FROM collector_sequence_receipts s

                JOIN collector_writer_state w
                    ON w.writer_id = s.writer_id

                JOIN collector_batch_receipts r
                    ON r.batch_id = s.batch_id

                WHERE
                    s.acknowledged_at IS NOT NULL

                    AND s.acknowledged_at
                        <= clock_timestamp()
                        - (
                            $1::double precision
                            * INTERVAL '1 hour'
                        )

                    AND s.sequence
                        <= w.acknowledged_sequence

                    AND s.sequence
                        <= w.committed_sequence

                    AND r.committed_at IS NOT NULL

                    AND r.result_json IS NOT NULL
                """,
                float(self.retention_hours)
            )

            orphan_receipts = (
                await transactions.fetchval(
                    """
                    SELECT COUNT(*)

                    FROM collector_batch_receipts r

                    LEFT JOIN collector_sequence_receipts s
                        ON s.batch_id = r.batch_id

                    WHERE s.batch_id IS NULL
                    """
                )
            )

            oldest_unacknowledged = (
                await transactions.fetchval(
                    """
                    SELECT MIN(r.created_at)

                    FROM collector_sequence_receipts s

                    JOIN collector_batch_receipts r
                        ON r.batch_id = s.batch_id

                    WHERE s.acknowledged_at IS NULL
                    """
                )
            )

            sizes = await transactions.fetchrow(
                """
                SELECT

                    pg_total_relation_size(
                        'collector_batch_receipts'
                        ::regclass
                    ) AS batch_receipt_bytes,

                    pg_total_relation_size(
                        'collector_sequence_receipts'
                        ::regclass
                    ) AS sequence_receipt_bytes
                """
            )

        total_bytes = (
            sizes["batch_receipt_bytes"]
            + sizes["sequence_receipt_bytes"]
        )

        if total_bytes >= self.critical_bytes:

            level = "critical"

        elif total_bytes >= self.warning_bytes:

            level = "warning"

        else:

            level = "normal"

        def format_time(value):

            return (
                value.isoformat()
                if value is not None
                else None
            )

        return {
            "version": self.version,

            "level": level,

            "batch_receipts":
                batch_counts["batch_receipts"],

            "sequence_receipts":
                counts["sequence_receipts"],

            "acknowledged_receipts":
                counts["acknowledged_receipts"],

            "unacknowledged_receipts":
                counts["unacknowledged_receipts"],

            "incomplete_receipts":
                batch_counts["incomplete_receipts"],

            "unlinked_batch_receipts":
                orphan_receipts,

            "eligible_receipts": eligible,

            "oldest_receipt_at":
                format_time(
                    batch_counts["oldest_receipt_at"]
                ),

            "oldest_acknowledged_at":
                format_time(
                    counts["oldest_acknowledged_at"]
                ),

            "oldest_unacknowledged_at":
                format_time(
                    oldest_unacknowledged
                ),

            "batch_receipt_bytes":
                sizes["batch_receipt_bytes"],

            "sequence_receipt_bytes":
                sizes["sequence_receipt_bytes"],

            "total_receipt_bytes": total_bytes,

            "total_receipt_mib":
                round(
                    total_bytes / 1024 / 1024,
                    3
                ),

            "warning_bytes":
                self.warning_bytes,

            "critical_bytes":
                self.critical_bytes,

            "retention_hours":
                self.retention_hours,

            "interval_seconds":
                self.interval_seconds,

            "batch_limit":
                self.batch_limit,

            "completed_runs":
                self._completed_runs,

            "failed_runs":
                self._failed_runs,

            "deleted_receipts_since_start":
                self._deleted_receipts,

            "automatic_activation": False
        }

    def get_info(self):

        return {
            "version": self.version,

            "retention_hours":
                self.retention_hours,

            "interval_seconds":
                self.interval_seconds,

            "batch_limit":
                self.batch_limit,

            "warning_bytes":
                self.warning_bytes,

            "critical_bytes":
                self.critical_bytes,

            "atomic_receipt_pair_deletion": True,

            "acknowledgement_required": True,

            "sequence_watermark_required": True,

            "unacknowledged_deletion": False,

            "unlinked_receipt_deletion": False,

            "forced_size_based_deletion": False,

            "measurement_deletion": False,

            "writer_state_deletion": False,

            "vacuum_full_automatic": False,

            "automatic_activation": False,

            "experimental": True,

            "legacy_poller_modified": False
        }


collector_receipt_cleanup = (
    CollectorReceiptCleanup()
)
