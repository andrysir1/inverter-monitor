
# FILE: app/tests/collector_spool_test.py
# VERSION: 1.0.0

import asyncio
import os
import sqlite3
import sys
import tempfile

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.collector.base import (
    DeviceKey,
    PollResult,
    CollectorValidationError
)

from app.collector.buffer import CollectorBuffer

from app.collector.idempotency import (
    collector_idempotency
)

from app.collector.spool import (
    CollectorSpool,
    SpoolFullError,
    SpoolConflictError,
    SpoolIntegrityError,
    SpoolClosedError
)


VERSION = "1.0.0"


async def make_batch(index=0, count=3, power=250):

    buffer = CollectorBuffer(
        batch_size=count
    )

    base_time = datetime(
        2026, 12, 5,
        tzinfo=timezone.utc
    )

    for offset in range(count):

        result = PollResult(
            key=DeviceKey(
                user_id=f"spool_user_{offset}",
                device_id=f"spool_device_{offset}"
            ),
            success=True,
            measured_at=(
                base_time
                + timedelta(
                    seconds=index * 10 + offset
                )
            ),
            values={
                "operating_mode": "Off-Grid Mode",
                "grid_voltage": 230.0,
                "grid_frequency": 50.0,
                "grid_power": 0,
                "output_voltage": 230.0,
                "output_frequency": 50.0,
                "load_power": power,
                "load_percent": 10,
                "battery_voltage": 25.8,
                "battery_current": -8.0,
                "battery_power": -150,
                "battery_charge_power": 0,
                "battery_discharge_power": 150,
                "solar_voltage": 80.0,
                "solar_current": 2.0,
                "solar_power": 100,
                "dc_temperature": 35,
                "inverter_temperature": 40
            },
            response_ms=2000.0
        )

        await buffer.put(result)

    return await buffer.get_batch(force=True)


async def crash_child(path):

    spool = CollectorSpool(path)

    await spool.initialize()

    for index in range(5):

        batch = await make_batch(
            index=index,
            count=3
        )

        await spool.enqueue(batch)

    print(
        "CHILD COMMITTED 5 BATCHES",
        flush=True
    )

    # Deliberately bypass cleanup and close.
    os._exit(73)


class SpoolTest:

    def __init__(self, directory):

        self.directory = Path(directory)

        self.passed = 0

        self.failed = 0

    def check(self, name, condition):

        if condition:

            self.passed += 1

            print(
                f"PASS: {name}",
                flush=True
            )

        else:

            self.failed += 1

            print(
                f"FAIL: {name}",
                flush=True
            )

    async def expect_error(
        self,
        name,
        error_type,
        operation
    ):

        try:

            await operation()

        except error_type:

            self.check(name, True)

        except Exception as error:

            self.check(
                f"{name}: unexpected "
                f"{type(error).__name__}",
                False
            )

        else:

            self.check(name, False)

    async def acknowledge(self, spool, batch):

        return await spool.acknowledge(
            batch.sequence,
            batch.batch_id,
            batch.payload_hash
        )

    async def test_configuration(self):

        invalid_configs = [
            {"path": ""},
            {"path": ":memory:"},
            {
                "path": self.directory / "invalid.db",
                "max_bytes": 100
            },
            {
                "path": self.directory / "invalid.db",
                "warning_level": 0.95
            }
        ]

        for index, config in enumerate(
            invalid_configs
        ):

            rejected = False

            try:

                spool = CollectorSpool(**config)

            except CollectorValidationError:

                rejected = True

            else:

                await spool.close()

            self.check(
                f"Invalid configuration {index + 1}",
                rejected
            )

        spool = CollectorSpool(
            self.directory / "configuration.db"
        )

        try:

            writer_id = await spool.initialize()

            status = await spool.get_status()

            self.check(
                "Writer UUID initialized",
                collector_idempotency.validate_batch_id(
                    writer_id
                ) == writer_id
            )

            self.check(
                "Default disk budget is 1 GiB",
                status["max_bytes"] == 1073741824
            )

            self.check(
                "SQLite WAL enabled",
                status["journal_mode"] == "wal"
            )

            self.check(
                "SQLite FULL synchronization",
                status["synchronous"] == "full"
            )

            self.check(
                "Disk reserve configured",
                status["reserve_bytes"] > 0
                and status["data_budget"]
                + status["reserve_bytes"]
                == status["max_bytes"]
            )

            self.check(
                "Initial queue empty",
                status["empty"]
                and status["batches"] == 0
                and status["measurements"] == 0
            )

            self.check(
                "Initial sequence correct",
                status["next_sequence"] == 1
                and status["local_ack_sequence"] == 0
                and status["remote_ack_sequence"] == 0
            )

            self.check(
                "Empty peek returns None",
                await spool.peek() is None
            )

            self.check(
                "Persistent volume not claimed",
                status["persistent_volume_verified"]
                is False
            )

        finally:

            await spool.close()

        await self.expect_error(
            "Closed spool rejects operations",
            SpoolClosedError,
            spool.peek
        )

    async def test_payload_and_replay(self):

        spool = CollectorSpool(
            self.directory / "payload.db"
        )

        try:

            batch = await make_batch()

            receipt = await spool.enqueue(batch)

            self.check(
                "First sequence assigned",
                receipt["sequence"] == 1
            )

            self.check(
                "RAM UUID preserved",
                receipt["batch_id"] == batch.batch_id
            )

            self.check(
                "First enqueue not replayed",
                receipt["replayed"] is False
            )

            self.check(
                "Measurement count preserved",
                receipt["measurement_count"] == 3
            )

            expected_hash = (
                collector_idempotency.calculate_hash(
                    collector_idempotency.prepare_payload(
                        batch.to_results()
                    )
                )
            )

            self.check(
                "PostgreSQL SHA-256 compatibility",
                receipt["payload_hash"]
                == expected_hash
            )

            stored = await spool.peek()

            self.check(
                "Stored hash preserved",
                stored.payload_hash == expected_hash
            )

            original = batch.to_results()

            decoded = stored.to_results()

            self.check(
                "All measurement values preserved",
                len(decoded) == len(original)
                and all(
                    left.key == right.key
                    and left.measured_at
                    == right.measured_at
                    and left.values == right.values
                    and left.response_ms
                    == right.response_ms

                    for left, right
                    in zip(original, decoded)
                )
            )

            decoded[0].values["load_power"] = 999

            self.check(
                "Decoded mutation cannot alter payload",
                stored.to_results()[0]
                .values["load_power"] == 250
            )

            replay = await spool.enqueue(batch)

            self.check(
                "Duplicate UUID recognized",
                replay["replayed"] is True
            )

            self.check(
                "Duplicate sequence preserved",
                replay["sequence"] == 1
            )

            status = await spool.get_status()

            self.check(
                "Duplicate creates no extra batch",
                status["batches"] == 1
                and status["measurements"] == 3
                and status["next_sequence"] == 2
            )

            conflict = await make_batch(
                power=999
            )

            conflict = replace(
                conflict,
                batch_id=batch.batch_id
            )

            await self.expect_error(
                "Conflicting UUID rejected",
                SpoolConflictError,
                lambda: spool.enqueue(conflict)
            )

            status = await spool.get_status()

            self.check(
                "Conflict preserves original batch",
                status["batches"] == 1
                and status["next_sequence"] == 2
                and (await spool.peek()).payload_hash
                == expected_hash
            )

            integrity = await spool.verify_integrity()

            self.check(
                "Payload integrity verified",
                integrity["valid"]
                and integrity["batches_verified"] == 1
                and integrity["measurements_verified"] == 3
            )

        finally:

            await spool.close()

    async def test_fifo_and_ack(self):

        spool = CollectorSpool(
            self.directory / "fifo.db"
        )

        try:

            receipts = []

            for index in range(3):

                batch = await make_batch(index)

                receipts.append(
                    await spool.enqueue(batch)
                )

            self.check(
                "Contiguous sequence assignment",
                [
                    item["sequence"]
                    for item in receipts
                ] == [1, 2, 3]
            )

            first = await spool.peek()

            second = receipts[1]

            self.check(
                "FIFO head is first sequence",
                first.sequence == 1
            )

            await self.expect_error(
                "Out-of-order acknowledgement rejected",
                SpoolConflictError,
                lambda: spool.acknowledge(
                    second["sequence"],
                    second["batch_id"],
                    second["payload_hash"]
                )
            )

            await self.expect_error(
                "Wrong acknowledgement UUID rejected",
                SpoolConflictError,
                lambda: spool.acknowledge(
                    first.sequence,
                    second["batch_id"],
                    first.payload_hash
                )
            )

            await self.expect_error(
                "Wrong acknowledgement hash rejected",
                SpoolConflictError,
                lambda: spool.acknowledge(
                    first.sequence,
                    first.batch_id,
                    "0" * 64
                )
            )

            status = await spool.get_status()

            self.check(
                "Rejected acknowledgements retain data",
                status["batches"] == 3
                and status["local_ack_sequence"] == 0
            )

            result = await self.acknowledge(
                spool,
                first
            )

            self.check(
                "Local acknowledgement advances",
                result["local_ack_sequence"] == 1
            )

            self.check(
                "Acknowledged batch removed",
                (await spool.get_status())
                ["batches"] == 2
            )

            self.check(
                "Next FIFO batch available",
                (await spool.peek()).sequence == 2
            )

            await self.expect_error(
                "Duplicate local acknowledgement rejected",
                SpoolConflictError,
                lambda: self.acknowledge(
                    spool,
                    first
                )
            )

            await self.expect_error(
                "Remote acknowledgement cannot exceed local",
                SpoolConflictError,
                lambda: spool.confirm_remote_ack(2)
            )

            confirmed = (
                await spool.confirm_remote_ack(1)
            )

            self.check(
                "Remote acknowledgement recorded",
                confirmed == 1
            )

            self.check(
                "Remote acknowledgement replay accepted",
                await spool.confirm_remote_ack(1) == 1
            )

            await self.expect_error(
                "Remote acknowledgement regression rejected",
                SpoolConflictError,
                lambda: spool.confirm_remote_ack(0)
            )

            for expected in (2, 3):

                batch = await spool.peek()

                self.check(
                    f"FIFO sequence {expected}",
                    batch.sequence == expected
                )

                await self.acknowledge(
                    spool,
                    batch
                )

            status = await spool.get_status()

            self.check(
                "All batches acknowledged",
                status["empty"]
                and status["local_ack_sequence"] == 3
            )

            self.check(
                "Unsent remote acknowledgement retained",
                status["remote_ack_sequence"] == 1
                and status["pending_acknowledgements"] == 2
            )

            await spool.confirm_remote_ack(3)

            state = await spool.get_ack_state()

            self.check(
                "Acknowledgement state synchronized",
                state["local_ack_sequence"] == 3
                and state["remote_ack_sequence"] == 3
                and state["pending_acknowledgements"] == 0
            )

            batch = await make_batch(index=4)

            receipt = await spool.enqueue(batch)

            self.check(
                "Sequence not reused after draining",
                receipt["sequence"] == 4
            )

        finally:

            await spool.close()

    async def test_reopen(self):

        path = self.directory / "reopen.db"

        spool = CollectorSpool(path)

        try:

            writer_id = await spool.initialize()

            for index in range(4):

                await spool.enqueue(
                    await make_batch(index)
                )

            first = await spool.peek()

            await self.acknowledge(
                spool,
                first
            )

            pending = await spool.peek()

        finally:

            await spool.close()

        restored = CollectorSpool(path)

        try:

            restored_id = await restored.initialize()

            self.check(
                "Writer UUID survives reopen",
                restored_id == writer_id
            )

            status = await restored.get_status()

            self.check(
                "Pending batches survive reopen",
                status["batches"] == 3
                and status["measurements"] == 9
            )

            self.check(
                "Sequence survives reopen",
                status["next_sequence"] == 5
            )

            self.check(
                "Local acknowledgement survives reopen",
                status["local_ack_sequence"] == 1
            )

            self.check(
                "Pending remote acknowledgement survives",
                status["remote_ack_sequence"] == 0
                and status["pending_acknowledgements"] == 1
            )

            head = await restored.peek()

            self.check(
                "Pending UUID survives reopen",
                head.batch_id == pending.batch_id
            )

            self.check(
                "Pending payload survives reopen",
                head.payload == pending.payload
                and head.payload_hash
                == pending.payload_hash
            )

            integrity = (
                await restored.verify_integrity()
            )

            self.check(
                "Restored queue integrity",
                integrity["valid"]
                and integrity["batches_verified"] == 3
            )

            await restored.confirm_remote_ack(1)

        finally:

            await restored.close()

    async def test_crash_recovery(self):

        path = self.directory / "crash.db"

        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.tests.collector_spool_test",
            "--crash-child",
            str(path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )

        try:

            stdout, stderr = await asyncio.wait_for(
                process.communicate(),
                timeout=60
            )

        except asyncio.TimeoutError:

            process.kill()

            await process.communicate()

            self.check(
                "Crash child completed",
                False
            )

            return

        print(
            stdout.decode(
                "utf-8",
                errors="replace"
            ).strip()
        )

        if stderr:

            print(
                stderr.decode(
                    "utf-8",
                    errors="replace"
                ).strip()
            )

        self.check(
            "Child exited without SQLite close",
            process.returncode == 73
        )

        self.check(
            "Child reported durable commits",
            b"CHILD COMMITTED 5 BATCHES" in stdout
        )

        wal_path = Path(
            str(path) + "-wal"
        )

        wal_bytes = (
            wal_path.stat().st_size
            if wal_path.exists()
            else 0
        )

        print(
            f"CRASH WAL BYTES: {wal_bytes}"
        )

        self.check(
            "WAL exists after abrupt exit",
            wal_bytes > 0
        )

        if process.returncode != 73:

            return

        spool = CollectorSpool(path)

        try:

            await spool.initialize()

            status = await spool.get_status()

            self.check(
                "Crash recovery restores all batches",
                status["batches"] == 5
            )

            self.check(
                "Crash recovery restores all measurements",
                status["measurements"] == 15
            )

            self.check(
                "Crash recovery restores sequence",
                status["next_sequence"] == 6
            )

            integrity = await spool.verify_integrity()

            self.check(
                "Crash recovery integrity verified",
                integrity["valid"]
                and integrity["measurements_verified"] == 15
            )

            order_ok = True

            drained = 0

            for expected in range(1, 6):

                batch = await spool.peek()

                if batch is None:

                    order_ok = False

                    break

                if batch.sequence != expected:

                    order_ok = False

                drained += batch.measurement_count

                await self.acknowledge(
                    spool,
                    batch
                )

            self.check(
                "Crash recovery FIFO preserved",
                order_ok
            )

            self.check(
                "All recovered measurements drained",
                drained == 15
                and await spool.peek() is None
            )

        finally:

            await spool.close()

    async def test_corruption(self):

        path = self.directory / "corruption.db"

        spool = CollectorSpool(path)

        try:

            await spool.enqueue(
                await make_batch()
            )

        finally:

            await spool.close()

        # Deliberate corruption of isolated test data.
        # Keep the same payload length so that
        # SQLite CHECK constraints remain satisfied.

        connection = sqlite3.connect(str(path))

        try:

            payload = connection.execute(
                """
                SELECT payload
                FROM spool_batches
                WHERE sequence = 1
                """
            ).fetchone()[0]

            corrupted = bytearray(payload)

            corrupted[0] ^= 1

            connection.execute(
                """
                UPDATE spool_batches
                SET payload = ?
                WHERE sequence = 1
                """,
                (bytes(corrupted),)
            )

            connection.commit()

        finally:

            connection.close()

        restored = CollectorSpool(path)

        try:

            await self.expect_error(
                "Corrupted payload rejected on read",
                SpoolIntegrityError,
                restored.peek
            )

            await self.expect_error(
                "Corruption detected by integrity scan",
                SpoolIntegrityError,
                restored.verify_integrity
            )

            status = await restored.get_status()

            self.check(
                "Corrupted batch not silently deleted",
                status["batches"] == 1
                and status["local_ack_sequence"] == 0
            )

        finally:

            await restored.close()

    async def test_missing_sequence(self):

        path = self.directory / "missing.db"

        spool = CollectorSpool(path)

        try:

            for index in range(3):

                await spool.enqueue(
                    await make_batch(index)
                )

        finally:

            await spool.close()

        connection = sqlite3.connect(str(path))

        try:

            connection.execute(
                """
                DELETE FROM spool_batches
                WHERE sequence = 2
                """
            )

            connection.commit()

        finally:

            connection.close()

        restored = CollectorSpool(path)

        try:

            await self.expect_error(
                "Missing sequence detected on startup",
                SpoolIntegrityError,
                restored.initialize
            )

        finally:

            await restored.close()

    async def test_disk_budget(self):

        path = self.directory / "capacity.db"

        budget = 1024 * 1024

        spool = CollectorSpool(
            path,
            max_bytes=budget
        )

        accepted = 0

        rejected = False

        rejected_batch = None

        expected_ids = []

        try:

            for index in range(200):

                batch = await make_batch(
                    index=index,
                    count=50
                )

                try:

                    await spool.enqueue(batch)

                except SpoolFullError:

                    rejected = True

                    rejected_batch = batch

                    break

                accepted += 1

                expected_ids.append(
                    batch.batch_id
                )

            status = await spool.get_status()

            print()
            print("=" * 48)
            print("SQLITE DISK BUDGET TEST")
            print("=" * 48)

            print(f"BUDGET BYTES: {budget}")
            print(f"ACCEPTED BATCHES: {accepted}")

            print(
                f"ACCEPTED MEASUREMENTS: "
                f"{accepted * 50}"
            )

            print(
                f"DATABASE BYTES: "
                f"{status['database_bytes']}"
            )

            print(
                f"WAL BYTES: "
                f"{status['wal_bytes']}"
            )

            print(
                f"SHM BYTES: "
                f"{status['shm_bytes']}"
            )

            print(
                f"TOTAL BYTES: "
                f"{status['total_bytes']}"
            )

            print(
                f"PAYLOAD BYTES: "
                f"{status['payload_bytes']}"
            )

            self.check(
                "Disk capacity accepts measurements",
                accepted > 0
            )

            self.check(
                "Disk capacity explicitly rejects overflow",
                rejected
            )

            self.check(
                "Rejected batch consumes no sequence",
                status["next_sequence"]
                == accepted + 1
            )

            self.check(
                "All accepted batches retained",
                status["batches"] == accepted
                and status["measurements"]
                == accepted * 50
            )

            self.check(
                "Observed disk usage within budget",
                status["total_bytes"] <= budget
            )

            integrity = await spool.verify_integrity()

            self.check(
                "Full queue integrity verified",
                integrity["valid"]
                and integrity["batches_verified"]
                == accepted
            )

            drained = 0

            order_ok = True

            for expected_id in expected_ids:

                batch = await spool.peek()

                if batch is None:

                    order_ok = False

                    break

                if batch.batch_id != expected_id:

                    order_ok = False

                await self.acknowledge(
                    spool,
                    batch
                )

                drained += 1

            self.check(
                "Overflow did not overwrite old batches",
                order_ok
            )

            self.check(
                "All accepted batches drained",
                drained == accepted
                and await spool.peek() is None
            )

            await spool.checkpoint()

            status = await spool.get_status()

            print(
                f"REUSABLE BYTES: "
                f"{status['reusable_bytes']}"
            )

            self.check(
                "SQLite pages available for reuse",
                status["reusable_bytes"] > 0
            )

            if rejected_batch is not None:

                receipt = await spool.enqueue(
                    rejected_batch
                )

                self.check(
                    "Previously rejected batch accepted "
                    "after draining",
                    receipt["sequence"] == accepted + 1
                )

                head = await spool.peek()

                self.check(
                    "Previously rejected UUID preserved",
                    head.batch_id
                    == rejected_batch.batch_id
                )

                await self.acknowledge(
                    spool,
                    head
                )

        finally:

            await spool.close()

    async def test_ram_handoff(self):

        spool = CollectorSpool(
            self.directory / "handoff.db"
        )

        buffer = CollectorBuffer(
            batch_size=1
        )

        try:

            original = await make_batch(
                count=1
            )

            await buffer.put(
                original.to_results()[0]
            )

            batch = await buffer.get_batch()

            first = await spool.enqueue(batch)

            # Simulate lost SQLite response.
            # RAM still owns the same pending batch.

            retry = await buffer.retry(
                batch.batch_id
            )

            second = await spool.enqueue(retry)

            self.check(
                "RAM handoff retry keeps UUID",
                first["batch_id"]
                == second["batch_id"]
            )

            self.check(
                "RAM handoff retry keeps sequence",
                first["sequence"]
                == second["sequence"]
                and second["replayed"]
            )

            self.check(
                "RAM retains data before acknowledgement",
                (await buffer.get_status())
                ["measurements"] == 1
            )

            await buffer.acknowledge(
                batch.batch_id
            )

            self.check(
                "RAM released after SQLite commit",
                (await buffer.get_status())["empty"]
            )

            self.check(
                "SQLite contains exactly one copy",
                (await spool.get_status())
                ["measurements"] == 1
            )

            stored = await spool.peek()

            self.check(
                "Handoff payload matches original",
                stored.to_results()[0].values
                == original.to_results()[0].values
            )

        finally:

            await buffer.close()

            await spool.close()

    async def run(self):

        scenarios = [
            self.test_configuration,
            self.test_payload_and_replay,
            self.test_fifo_and_ack,
            self.test_reopen,
            self.test_crash_recovery,
            self.test_corruption,
            self.test_missing_sequence,
            self.test_disk_budget,
            self.test_ram_handoff
        ]

        for scenario in scenarios:

            print()
            print(
                f"SCENARIO: {scenario.__name__}",
                flush=True
            )

            try:

                await scenario()

            except Exception as error:

                self.check(
                    f"{scenario.__name__}: "
                    f"{type(error).__name__}: {error}",
                    False
                )

        return self.failed == 0


async def main():

    if (
        len(sys.argv) == 3
        and sys.argv[1] == "--crash-child"
    ):

        await crash_child(sys.argv[2])

        return

    print("=" * 48)
    print("COLLECTOR SQLITE SPOOL TEST")
    print(f"VERSION: {VERSION}")
    print(f"SQLITE VERSION: {sqlite3.sqlite_version}")
    print("=" * 48)

    with tempfile.TemporaryDirectory(
        prefix="collector_spool_test_"
    ) as directory:

        test = SpoolTest(directory)

        passed = await test.run()

    cleanup_ok = not Path(directory).exists()

    print()
    print("=" * 48)
    print("COLLECTOR SPOOL TEST SUMMARY")
    print(f"PASSED: {test.passed}")
    print(f"FAILED: {test.failed}")
    print(f"TOTAL: {test.passed + test.failed}")

    print(
        "TEMPORARY FILE CLEANUP:",
        "YES" if cleanup_ok else "NO"
    )

    print("POSTGRESQL CONNECTION: NO")
    print("CLOUD REQUESTS: NO")
    print("LEGACY DATA MODIFIED: NO")

    print(
        "RESULT:",
        "PASS"
        if passed and cleanup_ok
        else "FAIL"
    )

    print("=" * 48)

    if not passed or not cleanup_ok:

        raise SystemExit(1)


if __name__ == "__main__":

    asyncio.run(main())
