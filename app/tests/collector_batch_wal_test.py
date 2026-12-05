
# FILE: app/tests/collector_batch_wal_test.py
# VERSION: 1.0.1

import asyncio
import importlib
import re
import uuid

from unittest.mock import patch

from app.database import database

from app.tests.collector_batch_load_test import (
    BatchLoadTest,
    TestTransactions,
    parse_args
)


VERSION = "1.0.1"


class WalTransactions(TestTransactions):

    def __init__(self, connection, prefix):

        super().__init__(connection)

        if not re.fullmatch(
            r"collector_bench_[a-f0-9]{32}",
            prefix
        ):
            raise ValueError(
                "Invalid benchmark prefix"
            )

        self.tables = {
            name: f"{prefix}_{suffix}"
            for name, suffix in (
                ("users", "u"),
                ("registered_devices", "d"),
                ("collector_measurements", "m")
            )
        }

    def rewrite(self, query):

        return re.sub(
            r"\b(users|registered_devices|collector_measurements)\b",
            lambda match: (
                'public."'
                + self.tables[match.group(0)]
                + '"'
            ),
            query
        )

    async def execute(self, query, *args):

        return await self.connection.execute(
            self.rewrite(query),
            *args
        )

    async def fetch(self, query, *args):

        return await self.connection.fetch(
            self.rewrite(query),
            *args
        )

    async def fetchrow(self, query, *args):

        return await self.connection.fetchrow(
            self.rewrite(query),
            *args
        )

    async def fetchval(self, query, *args):

        return await self.connection.fetchval(
            self.rewrite(query),
            *args
        )


class WalLoadTest(BatchLoadTest):

    def __init__(self, args, connection):

        super().__init__(args, connection)

        self.prefix = (
            "collector_bench_"
            + uuid.uuid4().hex
        )

        self.transactions = WalTransactions(
            connection,
            self.prefix
        )

        self.created_tables = []

    async def setup(self):

        tx = self.transactions
        conn = self.connection

        print(
            f"TEST PREFIX: {self.prefix}",
            flush=True
        )

        await tx.execute(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY,
                is_active BOOLEAN NOT NULL
            )
            """
        )

        self.created_tables.append(
            tx.tables["users"]
        )

        await tx.execute(
            """
            CREATE TABLE registered_devices (
                user_id TEXT NOT NULL
                    REFERENCES users(id),
                device_id TEXT NOT NULL,
                enabled BOOLEAN NOT NULL,
                PRIMARY KEY (
                    user_id,
                    device_id
                )
            )
            """
        )

        self.created_tables.append(
            tx.tables["registered_devices"]
        )

        await tx.execute(
            """
            CREATE TABLE collector_measurements (
                id BIGSERIAL PRIMARY KEY,
                user_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                measured_at TIMESTAMPTZ NOT NULL,
                last_confirmed_at TIMESTAMPTZ NOT NULL,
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
                    last_confirmed_at >= measured_at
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

        self.created_tables.append(
            tx.tables["collector_measurements"]
        )

        await tx.execute(
            """
            CREATE INDEX
            ON collector_measurements (
                user_id,
                device_id,
                measured_at DESC
            )
            """
        )

        for name in self.created_tables:

            persistence = await conn.fetchval(
                """
                SELECT c.relpersistence::text
                FROM pg_class c
                JOIN pg_namespace n
                    ON n.oid = c.relnamespace
                WHERE n.nspname = 'public'
                    AND c.relname = $1
                """,
                name
            )

            print(
                f"TABLE: {name} "
                f"PERSISTENCE: {persistence!r}"
            )

            if persistence != "p":

                raise RuntimeError(
                    "Permanent table verification failed: "
                    f"{name}, value={persistence!r}"
                )

        await conn.execute(
            "SET synchronous_commit = on"
        )

        sync_commit = await conn.fetchval(
            "SHOW synchronous_commit"
        )

        if sync_commit != "on":

            raise RuntimeError(
                "Synchronous commit unavailable"
            )

        fsync = await conn.fetchval(
            "SHOW fsync"
        )

        wal_level = await conn.fetchval(
            "SHOW wal_level"
        )

        print(f"FSYNC: {fsync}")
        print(f"WAL LEVEL: {wal_level}")

        if fsync != "on":

            raise RuntimeError(
                "PostgreSQL fsync is disabled"
            )

        await conn.executemany(
            tx.rewrite(
                """
                INSERT INTO users (
                    id,
                    is_active
                )
                VALUES ($1, TRUE)
                """
            ),
            [
                (key.user_id,)
                for key in self.keys
            ]
        )

        await conn.executemany(
            tx.rewrite(
                """
                INSERT INTO registered_devices (
                    user_id,
                    device_id,
                    enabled
                )
                VALUES ($1, $2, TRUE)
                """
            ),
            [
                (
                    key.user_id,
                    key.device_id
                )
                for key in self.keys
            ]
        )

        self.storage._initialized = True

        print("TABLE ISOLATION: OK")
        print("PERMANENT TABLES: YES")
        print("WAL ENABLED: YES")
        print("SYNCHRONOUS COMMIT: ON")

    async def verify(self):

        tx = self.transactions

        rows = await tx.fetch(
            """
            SELECT DISTINCT ON (
                user_id,
                device_id
            )
                user_id,
                device_id,
                last_confirmed_at,
                values_json

            FROM collector_measurements

            ORDER BY
                user_id,
                device_id,
                measured_at DESC
            """
        )

        errors = 0
        seen = set()

        for row in rows:

            key = (
                row["user_id"],
                row["device_id"]
            )

            seen.add(key)

            expected = self.expected.get(key)

            if expected is None:

                errors += 1
                continue

            timestamp, values = expected

            actual = self.storage._decode_values(
                row["values_json"]
            )

            if (
                row["last_confirmed_at"] != timestamp
                or actual != values
            ):

                errors += 1

        errors += len(
            set(self.expected) - seen
        )

        counts = await tx.fetch(
            """
            SELECT
                user_id,
                device_id,
                SUM(confirmation_count)
                    AS confirmations

            FROM collector_measurements

            GROUP BY
                user_id,
                device_id
            """
        )

        for row in counts:

            key = (
                row["user_id"],
                row["device_id"]
            )

            if (
                row["confirmations"]
                != self.expected_counts[key]
            ):

                errors += 1

        invalid = await tx.fetchval(
            """
            SELECT COUNT(*)
            FROM (
                SELECT
                    measured_at,

                    LAG(last_confirmed_at) OVER (
                        PARTITION BY
                            user_id,
                            device_id
                        ORDER BY measured_at
                    ) AS previous_end

                FROM collector_measurements

            ) AS history

            WHERE previous_end >= measured_at
            """
        )

        errors += invalid

        row_count = await tx.fetchval(
            """
            SELECT COUNT(*)
            FROM collector_measurements
            """
        )

        table_name = (
            "public."
            + tx.tables["collector_measurements"]
        )

        size = await self.connection.fetchval(
            """
            SELECT pg_total_relation_size(
                $1::regclass
            )
            """,
            table_name
        )

        print(
            f"DB SIZE MIB: "
            f"{size / 1024 / 1024:.3f}"
        )

        return {
            "devices_verified": len(seen),
            "integrity_errors": errors,
            "rows": row_count
        }

    async def cleanup(self):

        conn = self.connection

        for name in reversed(
            self.created_tables
        ):

            if not re.fullmatch(
                re.escape(self.prefix)
                + r"_[udm]",
                name
            ):

                raise RuntimeError(
                    "Unsafe cleanup name"
                )

            await conn.execute(
                f'DROP TABLE IF EXISTS public."{name}"'
            )

        remaining = await conn.fetchval(
            """
            SELECT COUNT(*)
            FROM pg_class c
            JOIN pg_namespace n
                ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
                AND c.relname = ANY($1::text[])
            """,
            self.created_tables
        )

        if remaining != 0:

            raise RuntimeError(
                "Benchmark cleanup incomplete"
            )

        print("TEST TABLES REMOVED: YES")


async def main():

    args = parse_args()

    print("=" * 48)
    print("COLLECTOR BATCH WAL LOAD TEST")
    print(f"VERSION: {VERSION}")
    print(f"DEVICES: {args.devices}")
    print(f"BATCH: {args.batch}")
    print(f"DURATION: {args.duration}")
    print(f"ACTIVE: {args.active}%")
    print(f"CHANGE: {args.change}%")
    print("=" * 48)

    batch_module = importlib.import_module(
        "app.collector.batch_storage"
    )

    storage_module = importlib.import_module(
        "app.collector.storage"
    )

    passed = False

    try:

        await database.connect()

        async with database.pool.acquire() as conn:

            test = WalLoadTest(
                args,
                conn
            )

            try:

                with patch.object(
                    batch_module,
                    "transactions",
                    test.transactions
                ), patch.object(
                    storage_module,
                    "transactions",
                    test.transactions
                ):

                    passed = await test.run()

            finally:

                await test.cleanup()

    finally:

        await database.close()

        print("DATABASE CLOSED: YES")

        print(
            "LEGACY TABLES TARGETED "
            "BY BENCHMARK: NO"
        )

    if not passed:

        raise SystemExit(1)


if __name__ == "__main__":

    asyncio.run(main())
