import argparse
import asyncio
import json
import math
import resource
import statistics
import time

from app.collector.base import PollPolicy

from app.collector.service import CollectorService

from app.tests.collector_service_test import (
    TestManager,
    TestStorage,
    RegistrationStorage
)


class LoadManager(TestManager):

    def __init__(self, delay):

        super().__init__()

        self.delay = delay
        self.durations = []

    async def read_device(self, user_id, device_id):

        started = time.monotonic()

        try:

            return await super().read_device(
                user_id,
                device_id
            )

        finally:

            self.durations.append(
                time.monotonic() - started
            )


def percentile(values, percent):

    if not values:
        return None

    ordered = sorted(values)

    index = math.ceil(
        len(ordered) * percent / 100
    ) - 1

    return round(
        ordered[max(0, index)],
        3
    )


def memory_info():

    result = {
        "process_peak_mib": round(
            resource.getrusage(
                resource.RUSAGE_SELF
            ).ru_maxrss / 1024,
            2
        ),
        "container_current_mib": None,
        "container_limit_mib": None
    }

    try:

        with open(
            "/sys/fs/cgroup/memory.current"
        ) as file:

            result["container_current_mib"] = round(
                int(file.read().strip()) / 1048576,
                2
            )

        with open(
            "/sys/fs/cgroup/memory.max"
        ) as file:

            value = file.read().strip()

            if value != "max":

                result["container_limit_mib"] = round(
                    int(value) / 1048576,
                    2
                )

    except (OSError, ValueError):

        pass

    return result


async def run_test(args):

    manager = LoadManager(args.delay)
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

        maintenance_interval=5
    )

    initial_memory = memory_info()

    print("=" * 60)
    print("COLLECTOR LOAD TEST")
    print("DEVICES:", args.devices)
    print("WORKERS:", args.workers)
    print("RESPONSE DELAY:", args.delay)
    print("ACTIVE USERS PERCENT:", args.active)
    print("DURATION:", args.duration)
    print("INITIAL MEMORY:", initial_memory)
    print("=" * 60, flush=True)

    peak_memory = initial_memory[
        "container_current_mib"
    ]

    stop_reason = "completed"

    expected_keys = set()

    try:

        await service.start()

        registration_started = time.monotonic()

        for index in range(args.devices):

            user_id = f"load_user_{index}"
            device_id = f"load_device_{index}"

            registration.add(
                user_id,
                device_id,
                account=f"account_{index}"
            )

            expected_keys.add(
                (user_id, device_id)
            )

            if index < (
                args.devices * args.active / 100
            ):

                await service.heartbeat(
                    user_id,
                    "load_session"
                )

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

        initial_records = len(storage.results)
        initial_calls = len(manager.calls)
        initial_durations = len(manager.durations)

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

            interval = (
                current_time - previous_time
            )

            rate = (
                records - previous_records
            ) / max(interval, 0.001)

            observed = {

                (
                    result.key.user_id,
                    result.key.device_id
                )

                for result in storage.results
            }

            cpu = (
                time.process_time() - cpu_started
            ) / max(elapsed, 0.001)

            print(

                "TIME:", round(elapsed, 1),

                "| READS:", len(manager.calls),

                "| SAVED:", records,

                "| DEVICES SEEN:", len(observed),

                "| READS/S:", round(rate, 2),

                "| CPU vCPU:", round(cpu, 4),

                "| MEMORY MiB:", current_memory,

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

            if elapsed >= 15:

                if cpu >= 0.08:

                    stop_reason = "cpu_safety_limit"

                    print(
                        "SAFETY STOP: TEST CPU ABOVE 0.08 vCPU",
                        flush=True
                    )

                    break

        elapsed = time.monotonic() - started

        cpu_seconds = (
            time.process_time() - cpu_started
        )

        info = await service.get_info()

        workers = info["workers"]

        records = len(storage.results)

        observed = {

            (
                result.key.user_id,
                result.key.device_id
            )

            for result in storage.results
        }

        failed_jobs = sum(

            worker["failed_jobs"]

            for worker in workers
        )

        storage_errors = sum(

            worker["storage_errors"]

            for worker in workers
        )

        durations = manager.durations[
            initial_durations:
        ]

        successful = records - initial_records

        summary = {

            "devices": args.devices,

            "workers": args.workers,

            "active_users_percent": args.active,

            "simulated_response_seconds": args.delay,

            "duration_seconds": round(elapsed, 2),

            "registered_targets": info[
                "registered_targets"
            ],

            "devices_seen": len(observed),

            "devices_not_seen": len(
                expected_keys - observed
            ),

            "coverage_percent": round(
                len(observed) / args.devices * 100,
                2
            ),

            "read_requests": (
                len(manager.calls) - initial_calls
            ),

            "successful_measurements": successful,

            "measurements_per_second": round(
                successful / max(elapsed, 0.001),
                3
            ),

            "failed_jobs": failed_jobs,

            "storage_errors": storage_errors,

            "max_parallel_reads": manager.max_active,

            "mean_read_seconds": (
                round(
                    statistics.mean(durations),
                    3
                )
                if durations else None
            ),

            "p95_read_seconds": percentile(
                durations, 95
            ),

            "p99_read_seconds": percentile(
                durations, 99
            ),

            "test_cpu_vcpu": round(
                cpu_seconds / max(elapsed, 0.001),
                4
            ),

            "peak_container_memory_mib": peak_memory,

            "final_memory": memory_info(),

            "worker_restarts": info[
                "worker_restarts"
            ],

            "stop_reason": stop_reason,

            "real_cloud_used": False,

            "real_database_used": False,

            "legacy_poller_modified": False
        }

        print("\n" + "=" * 60)
        print("LOAD TEST SUMMARY")

        print(
            json.dumps(
                summary,
                indent=2,
                ensure_ascii=False
            )
        )

        print("=" * 60, flush=True)

    finally:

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
        default=10
    )

    parser.add_argument(
        "--workers",
        type=int,
        default=4
    )

    parser.add_argument(
        "--delay",
        type=float,
        default=2.0
    )

    parser.add_argument(
        "--duration",
        type=int,
        default=90
    )

    parser.add_argument(
        "--active",
        type=int,
        default=20
    )

    args = parser.parse_args()

    if not 1 <= args.devices <= 1000:

        parser.error(
            "Devices must be between 1 and 1000"
        )

    if not 1 <= args.workers <= 64:

        parser.error(
            "Workers must be between 1 and 64"
        )

    if not 0 <= args.delay <= 10:

        parser.error(
            "Delay must be between 0 and 10"
        )

    if not 30 <= args.duration <= 300:

        parser.error(
            "Duration must be between 30 and 300"
        )

    if not 0 <= args.active <= 100:

        parser.error(
            "Active percent must be between 0 and 100"
        )

    asyncio.run(
        run_test(args)
    )


if __name__ == "__main__":

    main()
