
# FILE: app/tests/collector_buffer_test.py
# VERSION: 1.0.0

import asyncio
import math
import time
import tracemalloc

from datetime import datetime, timedelta, timezone

from app.collector.base import (
    DeviceKey,
    PollResult,
    CollectorValidationError,
    CollectorStateError
)

from app.collector.buffer import (
    CollectorBuffer,
    BufferFullError,
    BufferClosedError
)


VERSION = "1.0.0"


class BufferTest:

    def __init__(self):

        self.passed = 0
        self.failed = 0

        self.base_time = datetime.now(timezone.utc)

    def check(self, name, condition):

        if condition:
            self.passed += 1
            print(f"PASS: {name}", flush=True)

        else:
            self.failed += 1
            print(f"FAIL: {name}", flush=True)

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

        else:

            self.check(name, False)

    def measurement(self, index=0, power=250):

        return PollResult(
            key=DeviceKey(
                user_id=f"buffer_user_{index % 1000}",
                device_id=f"buffer_device_{index % 1000}"
            ),
            success=True,
            measured_at=(
                self.base_time
                + timedelta(seconds=index)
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

    async def test_configuration(self):

        buffer = CollectorBuffer()

        status = await buffer.get_status()

        self.check(
            "Default measurement limit",
            status["max_measurements"] == 2000
        )

        self.check(
            "Default byte budget",
            status["max_bytes"] == 16 * 1024 * 1024
        )

        self.check(
            "Default batch size",
            status["batch_size"] == 50
        )

        self.check(
            "Default flush interval",
            status["flush_seconds"] == 1.0
        )

        self.check(
            "Initially empty",
            status["empty"] is True
        )

        self.check(
            "RAM durability reported correctly",
            status["durable"] is False
        )

        invalid_configs = [
            {"max_measurements": 0},
            {"max_bytes": 0},
            {"batch_size": 0},
            {"batch_size": 2001},
            {"batch_size": 501},
            {"flush_seconds": 0},
            {"flush_seconds": math.inf},
            {"warning_level": 0.95},
            {"critical_level": 1.1}
        ]

        for config in invalid_configs:

            rejected = False

            try:

                CollectorBuffer(**config)

            except CollectorValidationError:

                rejected = True

            self.check(
                f"Invalid configuration: {config}",
                rejected
            )

    async def test_batch_and_retry(self):

        buffer = CollectorBuffer(
            max_measurements=10,
            batch_size=3
        )

        for index in range(3):

            await buffer.put(
                self.measurement(index)
            )

        batch = await asyncio.wait_for(
            buffer.get_batch(),
            timeout=2
        )

        self.check(
            "Full batch created",
            batch.count == 3
        )

        results = batch.to_results()

        self.check(
            "FIFO order preserved",
            [
                result.measured_at
                for result in results
            ] == [
                self.measurement(index).measured_at
                for index in range(3)
            ]
        )

        status = await buffer.get_status()

        self.check(
            "Inflight measurements counted",
            status["measurements"] == 3
            and status["inflight"] == 3
            and status["queued"] == 0
        )

        repeated = await buffer.get_batch()

        self.check(
            "Repeated retrieval preserves batch",
            repeated is batch
        )

        retry = await buffer.retry(
            batch.batch_id
        )

        self.check(
            "Retry preserves UUID",
            retry.batch_id == batch.batch_id
        )

        self.check(
            "Retry preserves immutable payload",
            retry.entries == batch.entries
        )

        await self.expect_error(
            "Incorrect acknowledgement rejected",
            CollectorStateError,
            lambda: buffer.acknowledge("wrong-id")
        )

        status = await buffer.get_status()

        self.check(
            "Incorrect acknowledgement retains data",
            status["measurements"] == 3
        )

        acknowledged = await buffer.acknowledge(
            batch.batch_id
        )

        self.check(
            "Acknowledgement count correct",
            acknowledged == 3
        )

        status = await buffer.get_status()

        self.check(
            "Acknowledgement releases capacity",
            status["measurements"] == 0
            and status["estimated_bytes"] == 0
        )

        await self.expect_error(
            "Duplicate acknowledgement rejected",
            CollectorStateError,
            lambda: buffer.acknowledge(
                batch.batch_id
            )
        )

    async def test_immutable_data(self):

        buffer = CollectorBuffer(batch_size=1)

        result = self.measurement(
            index=0,
            power=250
        )

        await buffer.put(result)

        result.values["load_power"] = 999

        batch = await buffer.get_batch()

        decoded = batch.to_results()[0]

        self.check(
            "Caller mutation cannot change buffer",
            decoded.values["load_power"] == 250
        )

        decoded.values["load_power"] = 888

        decoded_again = batch.to_results()[0]

        self.check(
            "Decoded mutation cannot change buffer",
            decoded_again.values["load_power"] == 250
        )

        await buffer.acknowledge(
            batch.batch_id
        )

    async def test_timers(self):

        buffer = CollectorBuffer(
            batch_size=5,
            flush_seconds=0.2
        )

        started = time.monotonic()

        await buffer.put(
            self.measurement()
        )

        batch = await asyncio.wait_for(
            buffer.get_batch(),
            timeout=3
        )

        elapsed = time.monotonic() - started

        self.check(
            "Partial batch released by timer",
            batch.count == 1
        )

        self.check(
            "Flush timer respected",
            0.18 <= elapsed <= 3
        )

        await buffer.acknowledge(
            batch.batch_id
        )

        buffer = CollectorBuffer(
            batch_size=5,
            flush_seconds=10
        )

        await buffer.put(
            self.measurement()
        )

        batch = await asyncio.wait_for(
            buffer.get_batch(force=True),
            timeout=2
        )

        self.check(
            "Forced partial batch",
            batch.count == 1
        )

        await buffer.acknowledge(
            batch.batch_id
        )

    async def test_overflow(self):

        buffer = CollectorBuffer(
            max_measurements=4,
            batch_size=2
        )

        for index in range(3):

            await buffer.put(
                self.measurement(index)
            )

        status = await buffer.get_status()

        self.check(
            "Warning threshold detected",
            status["level"] == "warning"
        )

        await buffer.put(
            self.measurement(3)
        )

        status = await buffer.get_status()

        self.check(
            "Full buffer detected",
            status["level"] == "full"
        )

        await self.expect_error(
            "Overflow explicitly rejected",
            BufferFullError,
            lambda: buffer.put(
                self.measurement(4)
            )
        )

        batch = await buffer.get_batch()

        await self.expect_error(
            "Inflight batch occupies capacity",
            BufferFullError,
            lambda: buffer.put(
                self.measurement(4)
            )
        )

        available = await buffer.wait_for_capacity(
            timeout=0.05
        )

        self.check(
            "Capacity wait times out",
            available is False
        )

        waiter = asyncio.create_task(
            buffer.wait_for_capacity(timeout=2)
        )

        await asyncio.sleep(0)

        await buffer.acknowledge(
            batch.batch_id
        )

        self.check(
            "Acknowledgement wakes capacity waiter",
            await waiter is True
        )

        await buffer.put(
            self.measurement(4)
        )

        status = await buffer.get_status()

        self.check(
            "Capacity restored",
            status["measurements"] == 3
        )

        self.check(
            "Overflow counter correct",
            status["rejected_full"] == 2
        )

        remaining = await buffer.get_batch(
            force=True
        )

        self.check(
            "Overflow did not overwrite old data",
            [
                result.measured_at
                for result in remaining.to_results()
            ] == [
                self.measurement(2).measured_at,
                self.measurement(3).measured_at
            ]
        )

        await buffer.acknowledge(
            remaining.batch_id
        )

        last = await buffer.get_batch(
            force=True
        )

        await buffer.acknowledge(
            last.batch_id
        )

        status = await buffer.get_status()

        self.check(
            "All accepted measurements retained",
            status["accepted"] == 5
            and status["acknowledged"] == 5
            and status["empty"]
        )

    async def test_byte_limit(self):

        probe = CollectorBuffer(batch_size=1)

        await probe.put(
            self.measurement()
        )

        status = await probe.get_status()

        entry_size = status["estimated_bytes"]

        buffer = CollectorBuffer(
            max_measurements=10,
            max_bytes=entry_size * 2,
            batch_size=1
        )

        await buffer.put(self.measurement())
        await buffer.put(self.measurement())

        await self.expect_error(
            "Byte budget enforced",
            BufferFullError,
            lambda: buffer.put(
                self.measurement()
            )
        )

        status = await buffer.get_status()

        self.check(
            "Byte limit not exceeded",
            status["estimated_bytes"]
            <= status["max_bytes"]
        )

        tiny = CollectorBuffer(
            max_bytes=100,
            batch_size=1
        )

        await self.expect_error(
            "Oversized measurement rejected",
            CollectorValidationError,
            lambda: tiny.put(
                self.measurement()
            )
        )

        status = await tiny.get_status()

        self.check(
            "Oversized measurement not retained",
            status["empty"]
            and status["rejected_oversized"] == 1
        )

    async def test_validation(self):

        buffer = CollectorBuffer()

        await self.expect_error(
            "Invalid result type rejected",
            CollectorValidationError,
            lambda: buffer.put(None)
        )

        for value in (
            float("nan"),
            float("inf"),
            {"nested": 1},
            "x" * 257
        ):

            result = self.measurement()

            result.values["load_power"] = value

            await self.expect_error(
                f"Invalid value rejected: "
                f"{type(value).__name__}",
                CollectorValidationError,
                lambda: buffer.put(result)
            )

        status = await buffer.get_status()

        self.check(
            "Invalid measurements not retained",
            status["empty"]
        )

        self.check(
            "Invalid measurement counter correct",
            status["rejected_invalid"] == 5
        )

    async def test_close(self):

        buffer = CollectorBuffer(
            batch_size=5,
            flush_seconds=10
        )

        await buffer.put(
            self.measurement()
        )

        await buffer.close()

        await self.expect_error(
            "Closed buffer rejects new data",
            BufferClosedError,
            lambda: buffer.put(
                self.measurement(1)
            )
        )

        batch = await asyncio.wait_for(
            buffer.get_batch(),
            timeout=2
        )

        self.check(
            "Close preserves pending measurements",
            batch.count == 1
        )

        await buffer.acknowledge(
            batch.batch_id
        )

        result = await asyncio.wait_for(
            buffer.get_batch(),
            timeout=2
        )

        self.check(
            "Closed drained buffer returns None",
            result is None
        )

        self.check(
            "Closed buffer has no capacity",
            await buffer.wait_for_capacity()
            is False
        )

        empty = CollectorBuffer()

        waiter = asyncio.create_task(
            empty.get_batch()
        )

        await asyncio.sleep(0)

        await empty.close()

        result = await asyncio.wait_for(
            waiter,
            timeout=2
        )

        self.check(
            "Close wakes waiting consumer",
            result is None
        )

    async def test_cancelled_consumer(self):

        buffer = CollectorBuffer(
            batch_size=5,
            flush_seconds=10
        )

        await buffer.put(
            self.measurement()
        )

        waiter = asyncio.create_task(
            buffer.get_batch()
        )

        await asyncio.sleep(0.02)

        waiter.cancel()

        try:

            await waiter

        except asyncio.CancelledError:

            pass

        status = await buffer.get_status()

        self.check(
            "Cancelled consumer retains data",
            status["measurements"] == 1
        )

        batch = await buffer.get_batch(
            force=True
        )

        self.check(
            "Data available after cancellation",
            batch.count == 1
        )

        await buffer.acknowledge(
            batch.batch_id
        )

    async def test_memory(self):

        print()
        print("=" * 48)
        print("RAM BUFFER CAPACITY TEST")
        print("=" * 48)

        tracemalloc.start()

        baseline, _ = (
            tracemalloc.get_traced_memory()
        )

        try:

            buffer = CollectorBuffer()

            started = time.monotonic()

            for index in range(2000):

                await buffer.put(
                    self.measurement(index)
                )

            elapsed = time.monotonic() - started

            status = await buffer.get_status()

            current, peak = (
                tracemalloc.get_traced_memory()
            )

            current_delta = max(
                0,
                current - baseline
            )

            peak_delta = max(
                0,
                peak - baseline
            )

            print(
                f"BUFFERED: "
                f"{status['measurements']}"
            )

            print(
                f"ESTIMATED MIB: "
                f"{status['estimated_bytes'] / 1048576:.3f}"
            )

            print(
                f"TRACED CURRENT MIB: "
                f"{current_delta / 1048576:.3f}"
            )

            print(
                f"TRACED PEAK MIB: "
                f"{peak_delta / 1048576:.3f}"
            )

            print(
                f"ADMISSION SECONDS: "
                f"{elapsed:.3f}"
            )

            print(
                f"ADMISSION RATE: "
                f"{2000 / max(elapsed, 0.000001):.2f}/s"
            )

            self.check(
                "2000 measurements accepted",
                status["measurements"] == 2000
            )

            self.check(
                "Estimated memory within budget",
                status["estimated_bytes"]
                <= 16 * 1024 * 1024
            )

            self.check(
                "Traced peak within target budget",
                peak_delta <= 16 * 1024 * 1024
            )

            await self.expect_error(
                "2001st measurement rejected",
                BufferFullError,
                lambda: buffer.put(
                    self.measurement(2000)
                )
            )

            await buffer.close()

            drained = 0
            batches = 0
            order_ok = True

            started = time.monotonic()

            while True:

                batch = await buffer.get_batch()

                if batch is None:

                    break

                batches += 1

                for result in batch.to_results():

                    expected_time = (
                        self.base_time
                        + timedelta(seconds=drained)
                    )

                    if (
                        result.measured_at
                        != expected_time
                    ):

                        order_ok = False

                    drained += 1

                await buffer.acknowledge(
                    batch.batch_id
                )

            elapsed = time.monotonic() - started

            status = await buffer.get_status()

            print(f"DRAINED: {drained}")
            print(f"BATCHES: {batches}")

            print(
                f"DRAIN SECONDS: "
                f"{elapsed:.3f}"
            )

            print(
                f"DRAIN RATE: "
                f"{drained / max(elapsed, 0.000001):.2f}/s"
            )

            self.check(
                "All 2000 measurements drained",
                drained == 2000
            )

            self.check(
                "Exactly 40 batches",
                batches == 40
            )

            self.check(
                "Complete FIFO order preserved",
                order_ok
            )

            self.check(
                "Final accounting correct",
                status["accepted"] == 2000
                and status["acknowledged"] == 2000
                and status["estimated_bytes"] == 0
                and status["empty"]
            )

        finally:

            tracemalloc.stop()

    async def run(self):

        await self.test_configuration()
        await self.test_batch_and_retry()
        await self.test_immutable_data()
        await self.test_timers()
        await self.test_overflow()
        await self.test_byte_limit()
        await self.test_validation()
        await self.test_close()
        await self.test_cancelled_consumer()
        await self.test_memory()

        print()
        print("=" * 48)
        print("COLLECTOR BUFFER TEST SUMMARY")
        print(f"PASSED: {self.passed}")
        print(f"FAILED: {self.failed}")
        print(f"TOTAL: {self.passed + self.failed}")

        print(
            "RESULT:",
            "PASS" if self.failed == 0 else "FAIL"
        )

        print("DATABASE CONNECTION: NO")
        print("CLOUD REQUESTS: NO")
        print("LEGACY DATA MODIFIED: NO")
        print("=" * 48)

        return self.failed == 0


async def main():

    print("=" * 48)
    print("COLLECTOR RAM BUFFER TEST")
    print(f"VERSION: {VERSION}")
    print("=" * 48)

    test = BufferTest()

    passed = await test.run()

    if not passed:

        raise SystemExit(1)


if __name__ == "__main__":

    asyncio.run(main())
