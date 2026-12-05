import argparse
import asyncio
import json
import statistics
import time

from collections import defaultdict

from app.collector.base import PollPolicy
from app.collector.service import CollectorService

from app.tests.collector_load_test import (
    LoadManager,
    memory_info,
    percentile,
)

from app.tests.collector_service_test import (
    TestStorage,
    RegistrationStorage,
)


VERSION = "1.0.0"


class TimingManager(LoadManager):

    def __init__(self, delay):
        super().__init__(delay)

        self.started_reads = defaultdict(list)
        self.completed_reads = defaultdict(list)

    async def read_device(self, user_id, device_id):

        key = (user_id, device_id)

        self.started_reads[key].append(
            time.monotonic()
        )

        result = await super().read_device(
            user_id,
            device_id
        )

        self.completed_reads[key].append(
            time.monotonic()
        )

        return result


def summarize(values):

    if not values:
        return {
            "count": 0,
            "mean": None,
            "p50": None,
            "p95": None,
            "p99": None,
            "max": None,
        }

    return {
        "count": len(values),
        "mean": round(
            statistics.mean(values), 3
        ),
        "p50": percentile(values, 50),
        "p95": percentile(values, 95),
        "p99": percentile(values, 99),
        "max": round(max(values), 3),
    }


def group_statistics(
    manager,
    keys,
    expected_interval,
    started,
    finished,
):

    intervals = []
    completion_intervals = []
    excess_intervals = []
    first_reads = []
    counts = []

    seen = 0
    overdue = 0
    stale_devices = 0
    insufficient_devices = 0

    for key in keys:

        starts = [
            value
            for value in manager.started_reads.get(
                key, []
            )
            if started <= value <= finished
        ]

        completions = [
            value
            for value in manager.completed_reads.get(
                key, []
            )
            if started <= value <= finished
        ]

        counts.append(len(completions))

        if completions:

            seen += 1

            first_reads.append(
                completions[0] - started
            )

            if (
                finished - completions[-1]
                > expected_interval + 2
            ):
                stale_devices += 1

        else:
            stale_devices += 1

        if len(starts) < 2:
            insufficient_devices += 1

        for previous, current in zip(
            starts,
            starts[1:]
        ):

            interval = current - previous

            intervals.append(interval)

            excess_intervals.append(
                max(
                    0,
                    interval - expected_interval
                )
            )

            if interval > expected_interval + 2:
                overdue += 1

        for previous, current in zip(
            completions,
            completions[1:]
        ):

            completion_intervals.append(
                current - previous
            )

    return {
        "devices": len(keys),
        "devices_seen": seen,
        "devices_not_seen": len(keys) - seen,

        "expected_interval_seconds":
            expected_interval,

        "read_start_intervals":
            summarize(intervals),

        "read_completion_intervals":
            summarize(completion_intervals),

        "excess_interval_seconds":
            summarize(excess_intervals),

        "first_completion_seconds":
            summarize(first_reads),

        "measurements_per_device":
            summarize(counts),

        "devices_with_insufficient_intervals":
            insufficient_devices,

        "stale_devices_at_end":
            stale_devices,

        "intervals_over_target_plus_2s":
            overdue,

        "overdue_percent": round(
            overdue / len(intervals) * 100,
            2
        ) if intervals else None,
    }


async def maintain_presence(
    service,
    active_users,
    counters,
):

    while True:

        started = time.monotonic()

        for user_id in active_users:

            try:

                await service.heartbeat(
                    user_id,
                    "timing_session"
                )

                counters["heartbeats"] += 1

            except asyncio.CancelledError:
                raise

            except Exception:

                counters["heartbeat_errors"] += 1

        counters["heartbeat_cycles"] += 1

        elapsed = time.monotonic() - started

        await asyncio.sleep(
            max(0.1, 5 - elapsed)
        )


async def run_test(args):

    manager = TimingManager(args.delay)

    storage = TestStorage()

    registration = RegistrationStorage()

    service = CollectorService(

        policy=PollPolicy(
            request_timeout=20
        ),

        manager=manager,

        registration_storage=registration,

        measurement_storage=storage,

        max_concurrent=args.workers,

        max_per_account=1,

        maintenance_interval=5,
    )

    active_count = (
        args.devices * args.active // 100
    )

    active_keys = set()
    inactive_keys = set()
    active_users = []

    counters = {
        "heartbeats": 0,
        "heartbeat_errors": 0,
        "heartbeat_cycles": 0,
    }

    presence_task = None

    stop_reason = "completed"

    initial_memory = memory_info()

    peak_memory = initial_memory[
        "container_current_mib"
    ]

    print("=" * 60)
    print("COLLECTOR TIMING TEST")
    print("VERSION:", VERSION)
    print("DEVICES:", args.devices)
    print("WORKERS:", args.workers)
    print("ACTIVE DEVICES:", active_count)
    print("INACTIVE DEVICES:",
          args.devices - active_count)
    print("RESPONSE DELAY:", args.delay)
    print("DURATION:", args.duration)
    print("WARMUP:", args.warmup)
    print("INITIAL MEMORY:", initial_memory)
    print("=" * 60, flush=True)

    try:

        await service.start()

        registration_started = time.monotonic()

        for index in range(args.devices):

            user_id = f"timing_user_{index}"
            device_id = f"timing_device_{index}"

            key = (user_id, device_id)

            registration.add(
                user_id,
                device_id,
                account=f"timing_account_{index}"
            )

            if index < active_count:

                active_keys.add(key)
                active_users.append(user_id)

                await service.heartbeat(
                    user_id,
                    "timing_session"
                )

            else:

                inactive_keys.add(key)

            result = await service.add_device(
                user_id,
                device_id,
                stagger=True
            )

            if not result["added"]:

                raise RuntimeError(
                    "Device registration failed"
                )

            if index % 25 == 0:

                await asyncio.sleep(0)

        print(
            "REGISTRATION SECONDS:",
            round(
                time.monotonic()
                - registration_started,
                3
            ),
            flush=True
        )

        presence_task = asyncio.create_task(
            maintain_presence(
                service,
                active_users,
                counters
            )
        )

        print("WARMUP STARTED", flush=True)

        warmup_started = time.monotonic()

        warmup_cpu = time.process_time()

        while (
            time.monotonic() - warmup_started
            < args.warmup
        ):

            await asyncio.sleep(1)

            memory = memory_info()

            current = memory[
                "container_current_mib"
            ]

            limit = memory[
                "container_limit_mib"
            ]

            if current is not None:

                peak_memory = max(
                    peak_memory or 0,
                    current
                )

            if (
                current is not None
                and limit is not None
                and current >= limit * 0.80
            ):

                print(
                    "SAFETY STOP DURING WARMUP: MEMORY",
                    flush=True
                )

                return

            elapsed = (
                time.monotonic()
                - warmup_started
            )

            cpu = (
                time.process_time() - warmup_cpu
            ) / max(elapsed, 0.001)

            if elapsed >= 15 and cpu >= 0.08:

                print(
                    "SAFETY STOP DURING WARMUP: CPU",
                    flush=True
                )

                return

        print("WARMUP COMPLETED", flush=True)

        initial_records = len(storage.results)

        initial_calls = len(manager.calls)

        initial_durations = len(
            manager.durations
        )

        started = time.monotonic()

        cpu_started = time.process_time()

        previous_records = initial_records

        previous_time = started

        while True:

            elapsed = time.monotonic() - started

            if elapsed >= args.duration:
                break

            await asyncio.sleep(
                min(
                    5,
                    args.duration - elapsed
                )
            )

            current_time = time.monotonic()

            elapsed = current_time - started

            memory = memory_info()

            current_memory = memory[
                "container_current_mib"
            ]

            memory_limit = memory[
                "container_limit_mib"
            ]

            if current_memory is not None:

                peak_memory = max(
                    peak_memory or 0,
                    current_memory
                )

            records = len(storage.results)

            rate = (
                records - previous_records
            ) / max(
                current_time - previous_time,
                0.001
            )

            cpu = (
                time.process_time() - cpu_started
            ) / max(elapsed, 0.001)

            print(
                "TIME:", round(elapsed, 1),

                "| READS:",
                len(manager.calls) - initial_calls,

                "| SAVED:",
                records - initial_records,

                "| RATE:", round(rate, 2),

                "| HEARTBEATS:",
                counters["heartbeats"],

                "| CPU:", round(cpu, 4),

                "| RAM MiB:", current_memory,

                flush=True
            )

            previous_records = records

            previous_time = current_time

            if (
                current_memory is not None
                and memory_limit is not None
                and current_memory
                >= memory_limit * 0.80
            ):

                stop_reason = "memory_safety_limit"

                print(
                    "SAFETY STOP: MEMORY ABOVE 80%",
                    flush=True
                )

                break

            if elapsed >= 15 and cpu >= 0.08:

                stop_reason = "cpu_safety_limit"

                print(
                    "SAFETY STOP: CPU ABOVE 0.08",
                    flush=True
                )

                break

        finished = time.monotonic()

        elapsed = finished - started

        cpu_seconds = (
            time.process_time() - cpu_started
        )

        successful = (
            len(storage.results) - initial_records
        )

        requests = (
            len(manager.calls) - initial_calls
        )

        durations = manager.durations[
            initial_durations:
        ]

        info = await service.get_info()

        workers = info["workers"]

        active_stats = group_statistics(
            manager,
            active_keys,
            args.active_interval,
            started,
            finished
        )

        inactive_stats = group_statistics(
            manager,
            inactive_keys,
            args.inactive_interval,
            started,
            finished
        )

        expected_rate = (
            len(active_keys) / args.active_interval
            + len(inactive_keys)
            / args.inactive_interval
        )

        summary = {

            "version": VERSION,

            "devices": args.devices,

            "workers_requested": args.workers,

            "workers_created": len(workers),

            "duration_seconds": round(
                elapsed, 3
            ),

            "warmup_seconds": args.warmup,

            "registered_targets": info[
                "registered_targets"
            ],

            "devices_seen": (
                active_stats["devices_seen"]
                + inactive_stats["devices_seen"]
            ),

            "read_requests": requests,

            "successful_measurements": successful,

            "expected_reads_per_second": round(
                expected_rate, 3
            ),

            "measurements_per_second": round(
                successful / max(elapsed, 0.001),
                3
            ),

            "throughput_target_percent": round(
                successful
                / max(elapsed, 0.001)
                / expected_rate
                * 100,
                2
            ),

            "failed_jobs": sum(
                worker["failed_jobs"]
                for worker in workers
            ),

            "storage_errors": sum(
                worker["storage_errors"]
                for worker in workers
            ),

            "max_parallel_reads":
                manager.max_active,

            "response_seconds":
                summarize(durations),

            "test_cpu_vcpu": round(
                cpu_seconds / max(elapsed, 0.001),
                4
            ),

            "peak_container_memory_mib":
                peak_memory,

            "final_memory": memory_info(),

            "worker_restarts": info[
                "worker_restarts"
            ],

            "presence": counters,

            "stop_reason": stop_reason,

            "real_cloud_used": False,

            "real_database_used": False,

            "legacy_poller_modified": False,
        }

        print("\n" + "=" * 60)
        print("TIMING TEST SUMMARY")

        print(
            json.dumps(
                summary,
                indent=2,
                ensure_ascii=False
            )
        )

        print("\n" + "=" * 60)
        print("ACTIVE DEVICES TIMING")

        print(
            json.dumps(
                active_stats,
                indent=2,
                ensure_ascii=False
            )
        )

        print("\n" + "=" * 60)
        print("INACTIVE DEVICES TIMING")

        print(
            json.dumps(
                inactive_stats,
                indent=2,
                ensure_ascii=False
            )
        )

        print("=" * 60, flush=True)

    finally:

        if presence_task is not None:

            presence_task.cancel()

            await asyncio.gather(
                presence_task,
                return_exceptions=True
            )

        stopped = await service.stop(
            graceful_timeout=0
        )

        print("\nSHUTDOWN")

        print(
            "RUNNING JOBS:",
            stopped["running_jobs"]
        )

        print(
            "ACTIVE REQUESTS:",
            manager.active
        )

        print(
            "SHUTDOWN ERRORS:",
            stopped["errors"]
        )

        print("=" * 60, flush=True)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--devices",
        type=int,
        default=1000
    )

    parser.add_argument(
        "--workers",
        type=int,
        default=128
    )

    parser.add_argument(
        "--delay",
        type=float,
        default=2
    )

    parser.add_argument(
        "--duration",
        type=int,
        default=120
    )

    parser.add_argument(
        "--warmup",
        type=int,
        default=30
    )

    parser.add_argument(
        "--active",
        type=int,
        default=20
    )

    parser.add_argument(
        "--active-interval",
        type=float,
        default=10
    )

    parser.add_argument(
        "--inactive-interval",
        type=float,
        default=30
    )

    args = parser.parse_args()

    if not 1 <= args.devices <= 1000:
        parser.error("Invalid device count")

    if not 1 <= args.workers <= 128:
        parser.error("Invalid worker count")

    if not 0 <= args.delay <= 10:
        parser.error("Invalid response delay")

    if not 30 <= args.duration <= 300:
        parser.error("Invalid duration")

    if not 0 <= args.warmup <= 60:
        parser.error("Invalid warmup")

    if not 0 <= args.active <= 100:
        parser.error("Invalid active percent")

    if not 1 <= args.active_interval <= 60:
        parser.error("Invalid active interval")

    if not 1 <= args.inactive_interval <= 120:
        parser.error("Invalid inactive interval")

    asyncio.run(run_test(args))


if __name__ == "__main__":

    main()
