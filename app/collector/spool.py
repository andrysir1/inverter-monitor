
# FILE: app/collector/spool.py
# VERSION: 1.0.0

import asyncio
import hashlib
import json
import os
import sqlite3

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.collector.base import (
    DeviceKey,
    PollResult,
    CollectorValidationError,
    CollectorStateError
)

from app.collector.buffer import BufferedBatch

from app.collector.idempotency import (
    collector_idempotency
)


VERSION = "1.0.0"

SCHEMA_VERSION = 1

PAYLOAD_FORMAT_VERSION = 1

DEFAULT_MAX_BYTES = 1024 * 1024 * 1024


class SpoolError(CollectorStateError):
    pass


class SpoolFullError(SpoolError):
    pass


class SpoolIntegrityError(SpoolError):
    pass


class SpoolClosedError(SpoolError):
    pass


class SpoolConflictError(SpoolError):
    pass


@dataclass(frozen=True)
class SpoolBatch:

    writer_id: str

    sequence: int

    batch_id: str

    payload: bytes

    payload_hash: str

    measurement_count: int

    created_at: str

    @property
    def payload_bytes(self):

        return len(self.payload)

    def to_results(self):

        if hashlib.sha256(
            self.payload
        ).hexdigest() != self.payload_hash:

            raise SpoolIntegrityError(
                "Stored payload hash mismatch"
            )

        try:

            data = json.loads(self.payload)

            if (
                data["format_version"]
                != PAYLOAD_FORMAT_VERSION
            ):

                raise SpoolIntegrityError(
                    "Unsupported payload format"
                )

            measurements = data["measurements"]

            if (
                not isinstance(measurements, list)

                or len(measurements)
                != self.measurement_count
            ):

                raise SpoolIntegrityError(
                    "Measurement count mismatch"
                )

            results = tuple(

                PollResult(
                    key=DeviceKey(
                        user_id=item["user_id"],
                        device_id=item["device_id"]
                    ),
                    success=True,
                    measured_at=datetime.fromisoformat(
                        item["measured_at"]
                    ),
                    values=item["values"],
                    response_ms=item["response_ms"]
                )

                for item in measurements
            )

            normalized = (
                collector_idempotency.prepare_payload(
                    results
                )
            )

            calculated = (
                collector_idempotency.calculate_hash(
                    normalized
                )
            )

            if calculated != self.payload_hash:

                raise SpoolIntegrityError(
                    "Normalized payload hash mismatch"
                )

            return results

        except SpoolIntegrityError:

            raise

        except Exception:

            raise SpoolIntegrityError(
                "Stored payload cannot be decoded"
            ) from None


class CollectorSpool:

    version = VERSION

    def __init__(
        self,
        path,
        max_bytes=DEFAULT_MAX_BYTES,
        warning_level=0.75,
        critical_level=0.90
    ):

        if (
            not isinstance(path, (str, os.PathLike))

            or not str(path).strip()

            or str(path) == ":memory:"
        ):

            raise CollectorValidationError(
                "Persistent SQLite path required"
            )

        if (
            type(max_bytes) is not int

            or max_bytes < 1024 * 1024
        ):

            raise CollectorValidationError(
                "Spool budget must be at least 1 MiB"
            )

        if not (
            0 < warning_level
            < critical_level
            <= 1
        ):

            raise CollectorValidationError(
                "Invalid spool thresholds"
            )

        self.path = Path(path).resolve()

        self.max_bytes = max_bytes

        self.warning_level = warning_level

        self.critical_level = critical_level

        # Reserve space for WAL and metadata updates.

        self.reserve_bytes = max(
            256 * 1024,
            min(
                64 * 1024 * 1024,
                max_bytes // 10
            )
        )

        self.data_budget = (
            max_bytes - self.reserve_bytes
        )

        self._executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="collector-spool"
        )

        self._lock = asyncio.Lock()

        self._connection = None

        self._initialized = False

        self._closed = False

        self._writer_id = None

    async def _run(self, operation, *args):

        async with self._lock:

            if self._closed:

                raise SpoolClosedError(
                    "Spool is closed"
                )

            loop = asyncio.get_running_loop()

            future = loop.run_in_executor(
                self._executor,
                operation,
                *args
            )

            # A cancelled coroutine must not interrupt
            # an already running SQLite transaction.

            try:

                return await asyncio.shield(future)

            except asyncio.CancelledError:

                try:

                    await asyncio.shield(future)

                except Exception:

                    pass

                raise

    @staticmethod
    def _now():

        return datetime.now(
            timezone.utc
        ).isoformat()

    def _require_connection(self):

        if self._connection is None:

            raise SpoolError(
                "Spool is not initialized"
            )

        return self._connection

    @contextmanager
    def _transaction(self):

        connection = self._require_connection()

        connection.execute("BEGIN IMMEDIATE")

        try:

            yield connection

            connection.execute("COMMIT")

        except BaseException:

            if connection.in_transaction:

                connection.execute("ROLLBACK")

            raise

    def _disk_usage(self):

        result = {}

        for name, suffix in (
            ("database_bytes", ""),
            ("wal_bytes", "-wal"),
            ("shm_bytes", "-shm"),
            ("journal_bytes", "-journal")
        ):

            try:

                size = Path(
                    str(self.path) + suffix
                ).stat().st_size

            except FileNotFoundError:

                size = 0

            result[name] = size

        result["total_bytes"] = sum(
            result.values()
        )

        return result

    def _checkpoint(self):

        connection = self._require_connection()

        result = connection.execute(
            "PRAGMA wal_checkpoint(TRUNCATE)"
        ).fetchone()

        return {
            "busy": int(result[0]),
            "log_pages": int(result[1]),
            "checkpointed_pages": int(result[2])
        }

    def _initialize_sync(self):

        if self._initialized:

            return self._writer_id

        self.path.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        connection = sqlite3.connect(
            str(self.path),
            timeout=5.0,
            isolation_level=None
        )

        connection.row_factory = sqlite3.Row

        self._connection = connection

        try:

            connection.execute(
                "PRAGMA busy_timeout = 5000"
            )

            mode = connection.execute(
                "PRAGMA journal_mode = WAL"
            ).fetchone()[0]

            if str(mode).lower() != "wal":

                raise SpoolError(
                    "SQLite WAL mode unavailable"
                )

            connection.execute(
                "PRAGMA synchronous = FULL"
            )

            synchronous = connection.execute(
                "PRAGMA synchronous"
            ).fetchone()[0]

            if synchronous != 2:

                raise SpoolError(
                    "SQLite FULL synchronization unavailable"
                )

            connection.execute(
                "PRAGMA foreign_keys = ON"
            )

            connection.execute(
                "PRAGMA wal_autocheckpoint = 256"
            )

            connection.execute(
                f"PRAGMA journal_size_limit = "
                f"{self.reserve_bytes}"
            )

            page_size = connection.execute(
                "PRAGMA page_size"
            ).fetchone()[0]

            page_limit = max(
                1,
                self.data_budget // page_size
            )

            connection.execute(
                f"PRAGMA max_page_count = {page_limit}"
            )

            integrity = connection.execute(
                "PRAGMA quick_check"
            ).fetchall()

            if (
                len(integrity) != 1

                or integrity[0][0] != "ok"
            ):

                raise SpoolIntegrityError(
                    "SQLite integrity check failed"
                )

            with self._transaction() as tx:

                tx.execute(
                    """
                    CREATE TABLE IF NOT EXISTS
                    spool_metadata
                    (
                        id INTEGER PRIMARY KEY
                            CHECK (id = 1),

                        schema_version INTEGER
                            NOT NULL,

                        writer_id TEXT NOT NULL,

                        next_sequence INTEGER
                            NOT NULL
                            CHECK (next_sequence >= 1),

                        created_at TEXT NOT NULL
                    )
                    """
                )

                tx.execute(
                    """
                    CREATE TABLE IF NOT EXISTS
                    spool_batches
                    (
                        sequence INTEGER PRIMARY KEY
                            CHECK (sequence >= 1),

                        batch_id TEXT NOT NULL UNIQUE,

                        payload BLOB NOT NULL,

                        payload_hash TEXT NOT NULL
                            CHECK (length(payload_hash) = 64),

                        format_version INTEGER
                            NOT NULL,

                        measurement_count INTEGER
                            NOT NULL
                            CHECK (measurement_count > 0),

                        payload_bytes INTEGER
                            NOT NULL
                            CHECK (payload_bytes > 0),

                        created_at TEXT NOT NULL,

                        CHECK (
                            length(payload) = payload_bytes
                        )
                    )
                    """
                )

                tx.execute(
                    """
                    CREATE TABLE IF NOT EXISTS
                    spool_ack_state
                    (
                        id INTEGER PRIMARY KEY
                            CHECK (id = 1),

                        local_ack_sequence INTEGER
                            NOT NULL
                            CHECK (local_ack_sequence >= 0),

                        remote_ack_sequence INTEGER
                            NOT NULL
                            CHECK (remote_ack_sequence >= 0),

                        updated_at TEXT NOT NULL,

                        CHECK (
                            remote_ack_sequence
                            <= local_ack_sequence
                        )
                    )
                    """
                )

                metadata = tx.execute(
                    """
                    SELECT *
                    FROM spool_metadata
                    WHERE id = 1
                    """
                ).fetchone()

                if metadata is None:

                    existing_batches = tx.execute(
                        """
                        SELECT COUNT(*)
                        FROM spool_batches
                        """
                    ).fetchone()[0]

                    existing_ack = tx.execute(
                        """
                        SELECT COUNT(*)
                        FROM spool_ack_state
                        """
                    ).fetchone()[0]

                    if existing_batches or existing_ack:

                        raise SpoolIntegrityError(
                            "Missing spool metadata"
                        )

                    writer_id = str(uuid4())

                    tx.execute(
                        """
                        INSERT INTO spool_metadata
                        (
                            id,
                            schema_version,
                            writer_id,
                            next_sequence,
                            created_at
                        )
                        VALUES (1, ?, ?, 1, ?)
                        """,
                        (
                            SCHEMA_VERSION,
                            writer_id,
                            self._now()
                        )
                    )

                    tx.execute(
                        """
                        INSERT INTO spool_ack_state
                        (
                            id,
                            local_ack_sequence,
                            remote_ack_sequence,
                            updated_at
                        )
                        VALUES (1, 0, 0, ?)
                        """,
                        (self._now(),)
                    )

                else:

                    if (
                        metadata["schema_version"]
                        != SCHEMA_VERSION
                    ):

                        raise SpoolIntegrityError(
                            "Unsupported spool schema"
                        )

                    writer_id = metadata["writer_id"]

                    collector_idempotency.validate_batch_id(
                        writer_id
                    )

                self._writer_id = writer_id

                self._verify_sequence(tx)

            self._checkpoint()

            self._initialized = True

            return self._writer_id

        except BaseException:

            connection.close()

            self._connection = None

            self._writer_id = None

            raise

    async def initialize(self):

        return await self._run(
            self._initialize_sync
        )

    def _read_state(self, connection):

        state = connection.execute(
            """
            SELECT
                m.writer_id,
                m.next_sequence,
                a.local_ack_sequence,
                a.remote_ack_sequence

            FROM spool_metadata AS m

            JOIN spool_ack_state AS a
                ON a.id = m.id

            WHERE m.id = 1
            """
        ).fetchone()

        if state is None:

            raise SpoolIntegrityError(
                "Spool state unavailable"
            )

        return state

    def _verify_sequence(self, connection):

        state = self._read_state(connection)

        row = connection.execute(
            """
            SELECT
                COUNT(*) AS batch_count,
                MIN(sequence) AS first_sequence,
                MAX(sequence) AS last_sequence

            FROM spool_batches
            """
        ).fetchone()

        next_sequence = state["next_sequence"]

        local_ack = state["local_ack_sequence"]

        remote_ack = state["remote_ack_sequence"]

        if not (
            0 <= remote_ack
            <= local_ack
            < next_sequence
        ):

            raise SpoolIntegrityError(
                "Invalid acknowledgement state"
            )

        expected = (
            next_sequence - local_ack - 1
        )

        if row["batch_count"] != expected:

            raise SpoolIntegrityError(
                "Missing spool sequence"
            )

        if expected:

            if (
                row["first_sequence"] != local_ack + 1

                or row["last_sequence"]
                != next_sequence - 1
            ):

                raise SpoolIntegrityError(
                    "Invalid spool sequence range"
                )

        return state

    @staticmethod
    def _prepare_batch(batch):

        if not isinstance(batch, BufferedBatch):

            raise CollectorValidationError(
                "Invalid RAM batch"
            )

        collector_idempotency.validate_batch_id(
            batch.batch_id
        )

        if not 1 <= batch.count <= 50:

            raise CollectorValidationError(
                "Spool batch must contain 1 to 50 measurements"
            )

        measurements = (
            collector_idempotency.prepare_payload(
                batch.to_results()
            )
        )

        encoded = (
            collector_idempotency.encode_json({
                "format_version":
                    PAYLOAD_FORMAT_VERSION,

                "measurements":
                    measurements
            }).encode("utf-8")
        )

        payload_hash = (
            collector_idempotency.calculate_hash(
                measurements
            )
        )

        if (
            hashlib.sha256(encoded).hexdigest()
            != payload_hash
        ):

            raise SpoolIntegrityError(
                "Payload serialization mismatch"
            )

        return (
            batch.batch_id,
            encoded,
            payload_hash,
            len(measurements)
        )

    def _check_capacity(self, payload_size):

        connection = self._require_connection()

        usage = self._disk_usage()

        page_size = connection.execute(
            "PRAGMA page_size"
        ).fetchone()[0]

        free_pages = connection.execute(
            "PRAGMA freelist_count"
        ).fetchone()[0]

        reusable = free_pages * page_size

        # Conservative allowance for B-tree pages,
        # indexes and temporary WAL growth.

        required = (
            payload_size * 2
            + page_size * 16
        )

        projected = (
            usage["total_bytes"]
            + max(0, required - reusable)
            + required
        )

        if projected > self.max_bytes:

            self._checkpoint()

            usage = self._disk_usage()

            projected = (
                usage["total_bytes"]
                + max(0, required - reusable)
                + required
            )

        if projected > self.max_bytes:

            raise SpoolFullError(
                "Spool disk budget exceeded"
            )

    def _row_to_batch(self, row):

        if row is None:

            return None

        if (
            row["format_version"]
            != PAYLOAD_FORMAT_VERSION
        ):

            raise SpoolIntegrityError(
                "Unsupported stored payload format"
            )

        payload = bytes(row["payload"])

        if len(payload) != row["payload_bytes"]:

            raise SpoolIntegrityError(
                "Stored payload length mismatch"
            )

        batch = SpoolBatch(
            writer_id=self._writer_id,
            sequence=row["sequence"],
            batch_id=row["batch_id"],
            payload=payload,
            payload_hash=row["payload_hash"],
            measurement_count=row["measurement_count"],
            created_at=row["created_at"]
        )

        # Validate before returning any stored batch.

        batch.to_results()

        return batch

    def _enqueue_sync(
        self,
        batch_id,
        payload,
        payload_hash,
        measurement_count
    ):

        self._initialize_sync()

        connection = self._require_connection()

        try:

            with self._transaction() as tx:

                existing = tx.execute(
                    """
                    SELECT *
                    FROM spool_batches
                    WHERE batch_id = ?
                    """,
                    (batch_id,)
                ).fetchone()

                if existing is not None:

                    if (
                        existing["payload_hash"]
                        != payload_hash

                        or existing["measurement_count"]
                        != measurement_count

                        or bytes(existing["payload"])
                        != payload
                    ):

                        raise SpoolConflictError(
                            "Existing batch identifier conflict"
                        )

                    stored = self._row_to_batch(
                        existing
                    )

                    return {
                        "writer_id": stored.writer_id,
                        "sequence": stored.sequence,
                        "batch_id": stored.batch_id,
                        "measurement_count":
                            stored.measurement_count,
                        "payload_hash": stored.payload_hash,
                        "replayed": True
                    }

            # Checkpoint must run outside a transaction.

            self._check_capacity(len(payload))

            with self._transaction() as tx:

                state = self._read_state(tx)

                sequence = state["next_sequence"]

                tx.execute(
                    """
                    INSERT INTO spool_batches
                    (
                        sequence,
                        batch_id,
                        payload,
                        payload_hash,
                        format_version,
                        measurement_count,
                        payload_bytes,
                        created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sequence,
                        batch_id,
                        sqlite3.Binary(payload),
                        payload_hash,
                        PAYLOAD_FORMAT_VERSION,
                        measurement_count,
                        len(payload),
                        self._now()
                    )
                )

                updated = tx.execute(
                    """
                    UPDATE spool_metadata

                    SET next_sequence = ?

                    WHERE id = 1
                        AND next_sequence = ?
                    """,
                    (
                        sequence + 1,
                        sequence
                    )
                )

                if updated.rowcount != 1:

                    raise SpoolIntegrityError(
                        "Sequence update failed"
                    )

            # Return only after successful SQLite commit.

            return {
                "writer_id": self._writer_id,
                "sequence": sequence,
                "batch_id": batch_id,
                "measurement_count":
                    measurement_count,
                "payload_hash": payload_hash,
                "replayed": False
            }

        except sqlite3.Error as error:

            code = getattr(
                error,
                "sqlite_errorcode",
                None
            )

            if (
                code is not None
                and code & 255 == sqlite3.SQLITE_FULL
            ):

                raise SpoolFullError(
                    "SQLite storage is full"
                ) from None

            raise SpoolError(
                "SQLite enqueue failed"
            ) from None

    async def enqueue(self, batch):

        prepared = self._prepare_batch(batch)

        return await self._run(
            self._enqueue_sync,
            *prepared
        )

    def _peek_sync(self):

        self._initialize_sync()

        connection = self._require_connection()

        state = self._read_state(connection)

        row = connection.execute(
            """
            SELECT *
            FROM spool_batches

            ORDER BY sequence ASC

            LIMIT 1
            """
        ).fetchone()

        if row is None:

            if (
                state["next_sequence"]
                != state["local_ack_sequence"] + 1
            ):

                raise SpoolIntegrityError(
                    "Expected spool batch missing"
                )

            return None

        if (
            row["sequence"]
            != state["local_ack_sequence"] + 1
        ):

            raise SpoolIntegrityError(
                "Unexpected head sequence"
            )

        return self._row_to_batch(row)

    async def peek(self):

        return await self._run(
            self._peek_sync
        )

    def _acknowledge_sync(
        self,
        sequence,
        batch_id,
        payload_hash
    ):

        self._initialize_sync()

        with self._transaction() as tx:

            state = self._read_state(tx)

            local_ack = state["local_ack_sequence"]

            if sequence <= local_ack:

                raise SpoolConflictError(
                    "Sequence already acknowledged"
                )

            if sequence != local_ack + 1:

                raise SpoolConflictError(
                    "Out-of-order acknowledgement"
                )

            row = tx.execute(
                """
                SELECT *
                FROM spool_batches
                WHERE sequence = ?
                """,
                (sequence,)
            ).fetchone()

            if row is None:

                raise SpoolIntegrityError(
                    "Acknowledged batch missing"
                )

            if (
                row["batch_id"] != batch_id

                or row["payload_hash"] != payload_hash
            ):

                raise SpoolConflictError(
                    "Acknowledgement identity mismatch"
                )

            batch = self._row_to_batch(row)

            deleted = tx.execute(
                """
                DELETE FROM spool_batches

                WHERE sequence = ?
                    AND batch_id = ?
                    AND payload_hash = ?
                """,
                (
                    sequence,
                    batch_id,
                    payload_hash
                )
            )

            if deleted.rowcount != 1:

                raise SpoolIntegrityError(
                    "Batch deletion failed"
                )

            updated = tx.execute(
                """
                UPDATE spool_ack_state

                SET
                    local_ack_sequence = ?,
                    updated_at = ?

                WHERE id = 1
                    AND local_ack_sequence = ?
                """,
                (
                    sequence,
                    self._now(),
                    local_ack
                )
            )

            if updated.rowcount != 1:

                raise SpoolIntegrityError(
                    "Acknowledgement update failed"
                )

        return {
            "writer_id": self._writer_id,
            "sequence": sequence,
            "batch_id": batch_id,
            "measurement_count":
                batch.measurement_count,
            "local_ack_sequence": sequence
        }

    async def acknowledge(
        self,
        sequence,
        batch_id,
        payload_hash
    ):

        # Caller must verify durable PostgreSQL
        # confirmation before invoking this method.

        if type(sequence) is not int or sequence < 1:

            raise CollectorValidationError(
                "Invalid acknowledgement sequence"
            )

        collector_idempotency.validate_batch_id(
            batch_id
        )

        if (
            not isinstance(payload_hash, str)

            or len(payload_hash) != 64

            or any(
                char not in "0123456789abcdef"
                for char in payload_hash
            )
        ):

            raise CollectorValidationError(
                "Invalid acknowledgement hash"
            )

        return await self._run(
            self._acknowledge_sync,
            sequence,
            batch_id,
            payload_hash
        )

    def _confirm_remote_ack_sync(
        self,
        sequence
    ):

        self._initialize_sync()

        with self._transaction() as tx:

            state = self._read_state(tx)

            local_ack = state["local_ack_sequence"]

            remote_ack = state["remote_ack_sequence"]

            if sequence > local_ack:

                raise SpoolConflictError(
                    "Remote acknowledgement exceeds local state"
                )

            if sequence < remote_ack:

                raise SpoolConflictError(
                    "Remote acknowledgement regression"
                )

            if sequence == remote_ack:

                return remote_ack

            updated = tx.execute(
                """
                UPDATE spool_ack_state

                SET
                    remote_ack_sequence = ?,
                    updated_at = ?

                WHERE id = 1
                    AND remote_ack_sequence = ?
                """,
                (
                    sequence,
                    self._now(),
                    remote_ack
                )
            )

            if updated.rowcount != 1:

                raise SpoolIntegrityError(
                    "Remote acknowledgement update failed"
                )

        return sequence

    async def confirm_remote_ack(self, sequence):

        # Only call after PostgreSQL confirms
        # its durable acknowledgement watermark.

        if type(sequence) is not int or sequence < 0:

            raise CollectorValidationError(
                "Invalid remote acknowledgement"
            )

        return await self._run(
            self._confirm_remote_ack_sync,
            sequence
        )

    def _get_ack_state_sync(self):

        self._initialize_sync()

        connection = self._require_connection()

        state = self._read_state(connection)

        return {
            "writer_id": state["writer_id"],
            "next_sequence": state["next_sequence"],
            "local_ack_sequence":
                state["local_ack_sequence"],
            "remote_ack_sequence":
                state["remote_ack_sequence"],
            "pending_acknowledgements": (
                state["local_ack_sequence"]
                - state["remote_ack_sequence"]
            )
        }

    async def get_ack_state(self):

        return await self._run(
            self._get_ack_state_sync
        )

    def _verify_integrity_sync(self):

        self._initialize_sync()

        connection = self._require_connection()

        integrity = connection.execute(
            "PRAGMA quick_check"
        ).fetchall()

        if (
            len(integrity) != 1
            or integrity[0][0] != "ok"
        ):

            raise SpoolIntegrityError(
                "SQLite integrity check failed"
            )

        state = self._verify_sequence(connection)

        cursor = connection.execute(
            """
            SELECT *
            FROM spool_batches
            ORDER BY sequence
            """
        )

        expected = state["local_ack_sequence"] + 1

        batches = 0

        measurements = 0

        for row in cursor:

            if row["sequence"] != expected:

                raise SpoolIntegrityError(
                    "Non-contiguous spool sequence"
                )

            batch = self._row_to_batch(row)

            batches += 1

            measurements += batch.measurement_count

            expected += 1

        if expected != state["next_sequence"]:

            raise SpoolIntegrityError(
                "Spool sequence verification failed"
            )

        return {
            "valid": True,
            "writer_id": self._writer_id,
            "batches_verified": batches,
            "measurements_verified": measurements
        }

    async def verify_integrity(self):

        return await self._run(
            self._verify_integrity_sync
        )

    def _get_status_sync(self):

        self._initialize_sync()

        connection = self._require_connection()

        state = self._read_state(connection)

        row = connection.execute(
            """
            SELECT
                COUNT(*) AS batch_count,

                COALESCE(
                    SUM(measurement_count), 0
                ) AS measurement_count,

                COALESCE(
                    SUM(payload_bytes), 0
                ) AS payload_bytes,

                MIN(created_at) AS oldest_created_at

            FROM spool_batches
            """
        ).fetchone()

        usage = self._disk_usage()

        page_size = connection.execute(
            "PRAGMA page_size"
        ).fetchone()[0]

        free_pages = connection.execute(
            "PRAGMA freelist_count"
        ).fetchone()[0]

        reusable_bytes = (
            free_pages * page_size
        )

        fill_ratio = (
            usage["total_bytes"] / self.max_bytes
        )

        effective_bytes = max(
            0,
            usage["total_bytes"] - reusable_bytes
        )

        effective_ratio = (
            effective_bytes / self.max_bytes
        )

        if fill_ratio >= 1:

            level = "full"

        elif fill_ratio >= self.critical_level:

            level = "critical"

        elif fill_ratio >= self.warning_level:

            level = "warning"

        else:

            level = "normal"

        oldest_age = None

        if row["oldest_created_at"]:

            oldest = datetime.fromisoformat(
                row["oldest_created_at"]
            )

            oldest_age = max(
                0.0,
                (
                    datetime.now(timezone.utc)
                    - oldest
                ).total_seconds()
            )

        return {
            "version": self.version,

            "schema_version": SCHEMA_VERSION,

            "writer_id": self._writer_id,

            "journal_mode": "wal",

            "synchronous": "full",

            "max_bytes": self.max_bytes,

            "reserve_bytes": self.reserve_bytes,

            "data_budget": self.data_budget,

            **usage,

            "reusable_bytes": reusable_bytes,

            "effective_bytes": effective_bytes,

            "fill_percent":
                round(fill_ratio * 100, 2),

            "effective_fill_percent":
                round(effective_ratio * 100, 2),

            "level": level,

            "batches": row["batch_count"],

            "measurements": row["measurement_count"],

            "payload_bytes": row["payload_bytes"],

            "oldest_age_seconds": oldest_age,

            "next_sequence": state["next_sequence"],

            "local_ack_sequence":
                state["local_ack_sequence"],

            "remote_ack_sequence":
                state["remote_ack_sequence"],

            "pending_acknowledgements": (
                state["local_ack_sequence"]
                - state["remote_ack_sequence"]
            ),

            "empty": row["batch_count"] == 0,

            "durable_sqlite_commit": True,

            "persistent_volume_verified": False
        }

    async def get_status(self):

        return await self._run(
            self._get_status_sync
        )

    def _checkpoint_sync(self):

        self._initialize_sync()

        return self._checkpoint()

    async def checkpoint(self):

        return await self._run(
            self._checkpoint_sync
        )

    def _close_sync(self):

        if self._connection is not None:

            try:

                self._checkpoint()

            finally:

                self._connection.close()

                self._connection = None

                self._initialized = False

    async def close(self):

        async with self._lock:

            if self._closed:

                return

            self._closed = True

            loop = asyncio.get_running_loop()

            future = loop.run_in_executor(
                self._executor,
                self._close_sync
            )

            try:

                await asyncio.shield(future)

            except asyncio.CancelledError:

                await asyncio.shield(future)

                raise

            finally:

                self._executor.shutdown(
                    wait=True
                )

    def get_capabilities(self):

        return {
            "version": self.version,

            "schema_version": SCHEMA_VERSION,

            "payload_format_version":
                PAYLOAD_FORMAT_VERSION,

            "sqlite_wal": True,

            "sqlite_synchronous_full": True,

            "dedicated_sqlite_thread": True,

            "stable_writer_identifier": True,

            "monotonic_batch_sequence": True,

            "atomic_sequence_assignment": True,

            "atomic_local_acknowledgement": True,

            "pending_uuid_replay_protection": True,

            "payload_hash_verification": True,

            "fifo_delivery": True,

            "disk_usage_monitoring": True,

            "conservative_disk_admission": True,

            "hard_total_disk_quota": False,

            "age_based_data_deletion": False,

            "single_instance_required": True,

            "remote_sequence_fencing": False,

            "automatic_receipt_cleanup": False,

            "persistent_volume_verified": False,

            "experimental": True,

            "automatic_activation": False,

            "legacy_poller_modified": False
        }
