
# FILE: app/tests/collector_spool_load_test.py
# VERSION: 1.0.0

import argparse
import asyncio
import hashlib
import math
import sqlite3
import tempfile
import time

from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.collector.base import DeviceKey, PollResult
from app.collector.buffer import (
    CollectorBuffer,
    BufferFullError
)
from app.collector.spool import CollectorSpool
from app.collector.idempotency import (
    collector_idempotency
)


VERSION = "1.0.0"

MIB = 1024 * 1024


def percentile(values, percent):

    if not values:
        return 0.0

    ordered = sorted(values)

    index = max(
        0,
        math.ceil(len(ordered) * percent / 100) - 1
    )

    return ordered[index]


def make_values(device, revision):

    load = 200 + device % 300 + revision % 100

    solar = 100 + revision % 200

    battery = solar - load

    return {
        "operating_mode": "Off-Grid Mode",
        "grid_voltage": 230.0,
        "grid_frequency": 50.0,
        "grid_power": 0,
        "output_voltage": 230.0,
        "output_frequency": 50.0,
        "load_power": load,
        "load_percent": 10,
        "battery_voltage": 25.8,
        "battery_current": -8.0,
        "battery_power": battery,
        "battery_charge_power": max(0, battery),
        "battery_discharge_power": max(0, -battery),
        "solar_voltage": 80.0,
        "solar_current": 2.0,
        "solar_power": solar,
        "dc_temperature": 35,
        "inverter_temperature": 40
    }


def measurement_digest(result):

    data = {
        "user_id": result.key.user_id,
        "device_id": result.key.device_id,
        "measured_at": result.measured_at.isoformat(),
        "values": result.values,
        "response_ms": result.response_ms
    }

    encoded = collector_idempotency.encode_json(
        data
    ).encode("utf-8")

    return hashlib.sha256(encoded).digest()


class SpoolLoadTest:

    def __init__(self, args, path):

        self.args = args

        self.path = path

        self.buffer = CollectorBuffer(
            max_measurements=2000,
            max_bytes=16 * MIB,
            batch_size=args.batch,
            flush_seconds=args.flush
        )

        self.spool = CollectorSpool(
            path,
            max_bytes=args.disk_mib * MIB
        )

        self.keys = [
            DeviceKey(
                user_id=f"load_user_{index}",
                device_id=f"load_device_{index}"
            )
            for index in range(args.devices)
        ]

        self.expected_total = (
            args.devices * args.duration // 10
        )

        self.target_rate = args.devices / 10

        self.expected_hash = hashlib.sha256()

        self.actual_hash = hashlib.sha256()

        self.expected_batches = {}

        self.seen_devices = set()

        self.generated = 0

        self.accepted = 0

        self.persisted = 0

        self.drained = 0

        self.failed = 0

        self.backpressure = 0

        self.integrity_errors = 0

        self.batches_written = 0

        self.batches_drained = 0

        self.replayed = 0

        self.peak_ram = 0

        self.peak_disk = 0

        self.peak_spool_measurements = 0

        self.peak_wal = 0

        self.write_latencies = []

        self.read_latencies = []

        self.ack_latencies = []

        self.queue_latencies = []

        self.producer_done = False

        self.writer_done = False

        self.finished = False

        self.abort = asyncio.Event()

        self.spool_changed = asyncio.Event()

        self.started_at = None

        self.base_timestamp = None

        self.deadline_persisted = 0

        self.deadline_pending = 0

        self.deadline_observed = False

        self.admission_finished_at = None

        self.writer_finished_at = None

        self.drain_finished_at = None

        self.writer_id = None

        self.recovery_ok = False

        self.final_state = None

        self.accumulated_status = None

    def make_result(self, index):

        device = index % self.args.devices

        revision = index // self.args.devices

        return PollResult(
            key=self.keys[device],
            success=True,
            measured_at=(
                self.base_timestamp
                + timedelta(
                    seconds=index / self.target_rate
                )
            ),
            values=make_values(
                device,
                revision
            ),
            response_ms=2000.0
        )

    async def producer(self):

        try:

            for index in range(self.expected_total):

                if self.abort.is_set():
                    break

                due_at = (
                    self.started_at
                    + index / self.target_rate
                )

                delay = due_at - time.monotonic()

                if delay > 0:
                    await asyncio.sleep(delay)

                result = self.make_result(index)

                self.generated += 1

                while not self.abort.is_set():

                    try:

                        await self.buffer.put(result)

                    except BufferFullError:

                        self.backpressure += 1

                        available = (
                            await self.buffer.wait_for_capacity(
                                timeout=1.0
                            )
                        )

                        if not available:
                            continue

                        await asyncio.sleep(0.01)

                    else:

                        self.expected_hash.update(
                            measurement_digest(result)
                        )

                        self.accepted += 1

                        break

        finally:

            self.producer_done = True

            self.admission_finished_at = (
                time.monotonic()
            )

            await self.buffer.close()

    async def writer(self):

        try:

            while not self.abort.is_set():

                batch = await self.buffer.get_batch()

                if batch is None:
                    break

                started = time.monotonic()

                receipt = await self.spool.enqueue(
                    batch
                )

                elapsed = (
                    time.monotonic() - started
                ) * 1000

                self.write_latencies.append(elapsed)

                expected_payload = (
                    collector_idempotency.prepare_payload(
                        batch.to_results()
                    )
                )

                expected_hash = (
                    collector_idempotency.calculate_hash(
                        expected_payload
                    )
                )

                if (
                    receipt["batch_id"]
                    != batch.batch_id

                    or receipt["payload_hash"]
                    != expected_hash

                    or receipt["measurement_count"]
                    != batch.count

                    or receipt["writer_id"]
                    != self.writer_id

                    or receipt["sequence"]
                    != self.batches_written + 1

                    or receipt["replayed"]
                ):

                    self.integrity_errors += 1

                    raise RuntimeError(
                        "SQLite receipt mismatch"
                    )

                self.expected_batches[
                    receipt["sequence"]
                ] = (
                    batch.batch_id,
                    expected_hash,
                    batch.count
                )

                # Simulate a lost enqueue response
                # for every tenth batch, before
                # releasing RAM ownership.

                if (
                    self.batches_written + 1
                ) % 10 == 0:

                    replay = await self.spool.enqueue(
                        batch
                    )

                    if (
                        not replay["replayed"]

                        or replay["sequence"]
                        != receipt["sequence"]

                        or replay["batch_id"]
                        != receipt["batch_id"]

                        or replay["payload_hash"]
                        != expected_hash
                    ):

                        self.integrity_errors += 1

                        raise RuntimeError(
                            "SQLite replay mismatch"
                        )

                    self.replayed += 1

                confirmed_at = time.monotonic()

                self.queue_latencies.extend(
                    (
                        confirmed_at
                        - entry.enqueued_at
                    ) * 1000

                    for entry in batch.entries
                )

                await self.buffer.acknowledge(
                    batch.batch_id
                )

                self.persisted += batch.count

                self.batches_written += 1

                # Consumer receives notification only
                # after RAM ownership is released.

                self.spool_changed.set()

        finally:

            self.writer_done = True

            self.writer_finished_at = (
                time.monotonic()
            )

            self.spool_changed.set()

    async def drain_one(self):

        started = time.monotonic()

        batch = await self.spool.peek()

        if batch is None:
            return False

        results = batch.to_results()

        self.read_latencies.append(
            (time.monotonic() - started) * 1000
        )

        expected = self.expected_batches.get(
            batch.sequence
        )

        if (
            batch.sequence
            != self.batches_drained + 1

            or batch.writer_id != self.writer_id

            or expected is None

            or expected != (
                batch.batch_id,
                batch.payload_hash,
                batch.measurement_count
            )
        ):

            self.integrity_errors += 1

            raise RuntimeError(
                "FIFO or payload identity mismatch"
            )

        for offset, result in enumerate(results):

            expected_result = self.make_result(
                self.drained + offset
            )

            actual_digest = measurement_digest(
                result
            )

            if actual_digest != measurement_digest(
                expected_result
            ):

                self.integrity_errors += 1

                raise RuntimeError(
                    "Historical measurement mismatch"
                )

            self.actual_hash.update(actual_digest)

            self.seen_devices.add(
                result.key.device_id
            )

        # Simulated downstream confirmation.
        # No PostgreSQL connection is opened.

        started = time.monotonic()

        await self.spool.acknowledge(
            batch.sequence,
            batch.batch_id,
            batch.payload_hash
        )

        self.ack_latencies.append(
            (time.monotonic() - started) * 1000
        )

        self.drained += batch.measurement_count

        self.batches_drained += 1

        del self.expected_batches[batch.sequence]

        if self.batches_drained % 10 == 0:

            await self.spool.confirm_remote_ack(
                batch.sequence
            )

        return True

    async def consumer(self):

        while not self.abort.is_set():

            self.spool_changed.clear()

            # Do not drain a batch before the
            # writer has released RAM ownership.

            if (
                self.batches_drained
                < self.batches_written
            ):

                if not await self.drain_one():

                    raise RuntimeError(
                        "Expected batch unavailable"
                    )

                continue

            if self.writer_done:
                break

            await self.spool_changed.wait()

        if not self.abort.is_set():

            await self.spool.confirm_remote_ack(
                self.batches_drained
            )

        self.drain_finished_at = (
            time.monotonic()
        )

    async def sample_status(self):

        ram = await self.buffer.get_status()

        disk = await self.spool.get_status()

        self.peak_ram = max(
            self.peak_ram,
            ram["measurements"],
            ram["peak_measurements"]
        )

        self.peak_disk = max(
            self.peak_disk,
            disk["total_bytes"]
        )

        self.peak_wal = max(
            self.peak_wal,
            disk["wal_bytes"]
        )

        self.peak_spool_measurements = max(
            self.peak_spool_measurements,
            disk["measurements"]
        )

        return ram, disk

    async def monitor(self):

        next_report = 10

        while not self.finished:

            ram, disk = await self.sample_status()

            elapsed = (
                time.monotonic()
                - self.started_at
            )

            if elapsed >= next_report:

                print(
                    f"TIME {elapsed:.1f}s | "
                    f"generated={self.generated} | "
                    f"persisted={self.persisted} | "
                    f"drained={self.drained} | "
                    f"RAM={ram['measurements']} | "
                    f"SQLite={disk['measurements']} | "
                    f"disk={disk['total_bytes'] / MIB:.3f} MiB",
                    flush=True
                )

                next_report += 10

            await asyncio.sleep(0.25)

    async def observe_deadline(self):

        delay = (
            self.started_at
            + self.args.duration
            - time.monotonic()
        )

        if delay > 0:
            await asyncio.sleep(delay)

        self.deadline_persisted = self.persisted

        self.deadline_pending = (
            self.accepted - self.persisted
        )

        self.deadline_observed = True

    async def guarded(self, operation):

        try:

            await operation()

        except Exception:

            self.failed += 1

            self.abort.set()

            self.spool_changed.set()

            await self.buffer.close()

            raise

    async def reopen_and_verify(self):

        previous = await self.spool.get_ack_state()

        await self.spool.close()

        self.spool = CollectorSpool(
            self.path,
            max_bytes=self.args.disk_mib * MIB
        )

        restored_id = await self.spool.initialize()

        restored = await self.spool.get_ack_state()

        if (
            restored_id != self.writer_id

            or previous != restored
        ):

            self.integrity_errors += 1

            raise RuntimeError(
                "Reopened spool state mismatch"
            )

        integrity = await self.spool.verify_integrity()

        expected_pending = (
            self.persisted - self.drained
        )

        if (
            not integrity["valid"]

            or integrity["measurements_verified"]
            != expected_pending

            or integrity["batches_verified"]
            != len(self.expected_batches)
        ):

            self.integrity_errors += 1

            raise RuntimeError(
                "Reopened spool integrity mismatch"
            )

        self.recovery_ok = True

    async def run(self):

        self.writer_id = await self.spool.initialize()

        self.base_timestamp = datetime.now(
            timezone.utc
        )

        self.started_at = time.monotonic()

        tasks = []

        monitor_task = None

        try:

            monitor_task = asyncio.create_task(
                self.guarded(self.monitor)
            )

            tasks = [
                asyncio.create_task(
                    self.guarded(self.producer)
                ),
                asyncio.create_task(
                    self.guarded(self.writer)
                ),
                asyncio.create_task(
                    self.observe_deadline()
                )
            ]

            if self.args.mode == "stream":

                tasks.append(
                    asyncio.create_task(
                        self.guarded(self.consumer)
                    )
                )

            await asyncio.wait_for(
                asyncio.gather(*tasks),
                timeout=self.args.duration + 120
            )

            self.finished = True

            await monitor_task

            await self.sample_status()

            self.accumulated_status = (
                await self.spool.get_status()
            )

            print()
            print("REOPENING SQLITE...", flush=True)

            await self.reopen_and_verify()

            if self.args.mode == "accumulate":

                print(
                    "DRAINING SQLITE...",
                    flush=True
                )

                await asyncio.wait_for(
                    self.consumer(),
                    timeout=300
                )

            await self.sample_status()

            await self.spool.checkpoint()

            self.final_state = (
                await self.spool.get_status()
            )

            final_integrity = (
                await self.spool.verify_integrity()
            )

            if (
                not final_integrity["valid"]

                or final_integrity["batches_verified"]
                != 0
            ):

                self.integrity_errors += 1

            return self.is_pass()

        finally:

            self.finished = True

            self.abort.set()

            self.spool_changed.set()

            await self.buffer.close()

            for task in tasks:

                if not task.done():
                    task.cancel()

            if tasks:

                await asyncio.gather(
                    *tasks,
                    return_exceptions=True
                )

            if monitor_task is not None:

                if not monitor_task.done():
                    monitor_task.cancel()

                await asyncio.gather(
                    monitor_task,
                    return_exceptions=True
                )

            await self.spool.close()

    def is_pass(self):

        if self.final_state is None:
            return False

        return (
            self.failed == 0

            and self.integrity_errors == 0

            and self.generated == self.expected_total

            and self.accepted == self.expected_total

            and self.persisted == self.expected_total

            and self.drained == self.expected_total

            and len(self.seen_devices)
            == self.args.devices

            and self.expected_hash.digest()
            == self.actual_hash.digest()

            and self.batches_written
            == self.batches_drained

            and self.replayed
            == self.batches_written // 10

            and not self.expected_batches

            and self.recovery_ok

            and self.deadline_observed

            and self.deadline_persisted
            >= self.expected_total * 0.98

            and self.peak_ram <= 100

            and self.peak_disk
            <= self.args.disk_mib * MIB

            and self.final_state["empty"]

            and self.final_state[
                "pending_acknowledgements"
            ] == 0

            and self.final_state[
                "local_ack_sequence"
            ] == self.batches_written

            and self.final_state[
                "remote_ack_sequence"
            ] == self.batches_written
        )

    def report_latency(self, name, values):

        print(
            f"{name} P50 MS: "
            f"{percentile(values, 50):.3f}"
        )

        print(
            f"{name} P95 MS: "
            f"{percentile(values, 95):.3f}"
        )

        print(
            f"{name} P99 MS: "
            f"{percentile(values, 99):.3f}"
        )

        print(
            f"{name} MAX MS: "
            f"{max(values, default=0):.3f}"
        )

    def report(self):

        print()
        print("=" * 60)
        print("COLLECTOR SQLITE LOAD TEST SUMMARY")
        print("=" * 60)

        print(f"VERSION: {VERSION}")

        print(f"MODE: {self.args.mode}")

        print(f"DEVICES: {self.args.devices}")

        print(f"DURATION: {self.args.duration}s")

        print(f"TARGET RATE: {self.target_rate:.3f}/s")

        print(f"EXPECTED: {self.expected_total}")

        print(f"GENERATED: {self.generated}")

        print(f"ACCEPTED: {self.accepted}")

        print(f"PERSISTED: {self.persisted}")

        print(f"DRAINED: {self.drained}")

        print(f"FAILED: {self.failed}")

        print(f"BACKPRESSURE EVENTS: {self.backpressure}")

        print(f"INTEGRITY ERRORS: {self.integrity_errors}")

        print(
            f"VERIFIED DEVICES: "
            f"{len(self.seen_devices)}"
        )

        print(
            f"DEADLINE PERSISTED: "
            f"{self.deadline_persisted}"
        )

        print(
            f"DEADLINE RATE: "
            f"{self.deadline_persisted / self.args.duration:.3f}/s"
        )

        print(
            f"DEADLINE PENDING RAM: "
            f"{self.deadline_pending}"
        )

        print(
            f"BATCHES WRITTEN: "
            f"{self.batches_written}"
        )

        print(
            f"BATCHES DRAINED: "
            f"{self.batches_drained}"
        )

        print(
            f"REPLAY CHECKS: {self.replayed}"
        )

        print(
            f"AVERAGE BATCH SIZE: "
            f"{self.persisted / max(1, self.batches_written):.2f}"
        )

        print(f"PEAK RAM QUEUE: {self.peak_ram}")

        print(
            f"PEAK SQLITE MEASUREMENTS: "
            f"{self.peak_spool_measurements}"
        )

        print(
            f"OBSERVED PEAK DISK MIB: "
            f"{self.peak_disk / MIB:.3f}"
        )

        print(
            f"OBSERVED PEAK WAL MIB: "
            f"{self.peak_wal / MIB:.3f}"
        )

        if self.writer_finished_at:

            elapsed = (
                self.writer_finished_at
                - self.started_at
            )

            print(
                f"TOTAL WRITE SECONDS: {elapsed:.3f}"
            )

            print(
                f"TOTAL WRITE RATE: "
                f"{self.persisted / max(elapsed, 0.001):.3f}/s"
            )

        if self.accumulated_status:

            status = self.accumulated_status

            print(
                f"ACCUMULATED DATABASE MIB: "
                f"{status['database_bytes'] / MIB:.3f}"
            )

            print(
                f"ACCUMULATED WAL MIB: "
                f"{status['wal_bytes'] / MIB:.3f}"
            )

            print(
                f"ACCUMULATED TOTAL MIB: "
                f"{status['total_bytes'] / MIB:.3f}"
            )

            print(
                f"ACCUMULATED PAYLOAD MIB: "
                f"{status['payload_bytes'] / MIB:.3f}"
            )

            if status["measurements"]:

                print(
                    f"DISK BYTES PER MEASUREMENT: "
                    f"{status['total_bytes'] / status['measurements']:.2f}"
                )

        if (
            self.args.mode == "accumulate"

            and self.drain_finished_at

            and self.writer_finished_at
        ):

            elapsed = (
                self.drain_finished_at
                - self.writer_finished_at
            )

            print(
                f"RECOVERY AND DRAIN SECONDS: "
                f"{elapsed:.3f}"
            )

            print(
                f"RECOVERY AND DRAIN RATE: "
                f"{self.drained / max(elapsed, 0.001):.3f}/s"
            )

        print()

        self.report_latency(
            "SQLITE WRITE",
            self.write_latencies
        )

        self.report_latency(
            "SQLITE READ",
            self.read_latencies
        )

        self.report_latency(
            "SQLITE ACK",
            self.ack_latencies
        )

        self.report_latency(
            "RAM TO SQLITE",
            self.queue_latencies
        )

        print()

        print(
            "FULL HISTORY HASH MATCH:",
            "YES"
            if self.expected_hash.digest()
            == self.actual_hash.digest()
            else "NO"
        )

        print(
            "REOPEN RECOVERY:",
            "YES" if self.recovery_ok else "NO"
        )

        if self.final_state:

            print(
                "FINAL QUEUE EMPTY:",
                "YES"
                if self.final_state["empty"]
                else "NO"
            )

            print(
                "PENDING ACKNOWLEDGEMENTS:",
                self.final_state[
                    "pending_acknowledgements"
                ]
            )

            print(
                "FINAL REUSABLE MIB:",
                round(
                    self.final_state[
                        "reusable_bytes"
                    ] / MIB,
                    3
                )
            )

        print("POSTGRESQL CONNECTION: NO")

        print("CLOUD REQUESTS: NO")

        print("LEGACY DATA MODIFIED: NO")


def parse_args():

    parser = argparse.ArgumentParser(
        description="Collector SQLite load test"
    )

    parser.add_argument(
        "--devices",
        type=int,
        default=1000
    )

    parser.add_argument(
        "--duration",
        type=int,
        default=90
    )

    parser.add_argument(
        "--batch",
        type=int,
        default=50
    )

    parser.add_argument(
        "--flush",
        type=float,
        default=1.0
    )

    parser.add_argument(
        "--disk-mib",
        type=int,
        default=128
    )

    parser.add_argument(
        "--mode",
        choices=["accumulate", "stream"],
        default="accumulate"
    )

    args = parser.parse_args()

    if not 1 <= args.devices <= 5000:

        parser.error(
            "devices must be between 1 and 5000"
        )

    if not 10 <= args.duration <= 600:

        parser.error(
            "duration must be between 10 and 600"
        )

    if not 1 <= args.batch <= 50:

        parser.error(
            "batch must be between 1 and 50"
        )

    if not 0.1 <= args.flush <= 1.0:

        parser.error(
            "flush must be between 0.1 and 1"
        )

    if not 16 <= args.disk_mib <= 1024:

        parser.error(
            "disk-mib must be between 16 and 1024"
        )

    return args


async def main():

    args = parse_args()

    print("=" * 60)

    print("COLLECTOR SQLITE LOAD TEST")

    print(f"VERSION: {VERSION}")

    print(f"SQLITE VERSION: {sqlite3.sqlite_version}")

    print(f"DEVICES: {args.devices}")

    print(f"MODE: {args.mode}")

    print(f"DURATION: {args.duration}s")

    print(f"BATCH: {args.batch}")

    print(f"FLUSH: {args.flush}s")

    print(f"DISK BUDGET: {args.disk_mib} MiB")

    print("=" * 60, flush=True)

    passed = False

    with tempfile.TemporaryDirectory(
        prefix="collector_spool_load_"
    ) as directory:

        path = Path(directory) / "load.db"

        test = SpoolLoadTest(
            args,
            path
        )

        try:

            passed = await test.run()

        except Exception as error:

            print(
                f"TEST ERROR: "
                f"{type(error).__name__}: {error}",
                flush=True
            )

        finally:

            test.report()

    cleanup_ok = not Path(directory).exists()

    print(
        "TEMPORARY FILE CLEANUP:",
        "YES" if cleanup_ok else "NO"
    )

    print(
        "RESULT:",
        "PASS"
        if passed and cleanup_ok
        else "FAIL"
    )

    print("=" * 60)

    if not passed or not cleanup_ok:

        raise SystemExit(1)


if __name__ == "__main__":

    asyncio.run(main())
