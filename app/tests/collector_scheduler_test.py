import asyncio
import unittest

from app.collector.base import (
    DeviceKey,
    PollPolicy,
    PollTarget,
    PollJob,
    PollResult,
    PollPriority,
    CollectorValidationError,
    CollectorStateError,
    utc_now
)

from app.collector.presence import (
    CollectorPresence
)

from app.collector.scheduler import (
    CollectorScheduler
)


class FakeClock:

    def __init__(self):

        self.value = 1000.0

    def __call__(self):

        return self.value

    def advance(self, seconds):

        self.value += seconds


class CollectorSchedulerTest(
    unittest.IsolatedAsyncioTestCase
):

    async def asyncSetUp(self):

        self.clock = FakeClock()

        self.policy = PollPolicy()

        self.presence = CollectorPresence(

            policy=self.policy,

            clock=self.clock
        )

        self.scheduler = CollectorScheduler(

            policy=self.policy,

            presence=self.presence,

            max_concurrent=4,

            max_per_account=1,

            clock=self.clock
        )

    async def asyncTearDown(self):

        await self.scheduler.close()

    def target(
        self,
        device="device_1",
        user="user_1",
        account=None,
        enabled=True,
        minimum=10
    ):

        return PollTarget(

            key=DeviceKey(
                user,
                device
            ),

            provider_id=(
                "dessmonitor"
                if account else None
            ),

            cloud_account_id=account,

            minimum_interval=minimum,

            enabled=enabled
        )

    async def add(
        self,
        device="device_1",
        user="user_1",
        account=None,
        enabled=True,
        minimum=10,
        stagger=False
    ):

        target = self.target(

            device=device,

            user=user,

            account=account,

            enabled=enabled,

            minimum=minimum
        )

        await self.scheduler.add_target(

            target,

            stagger=stagger
        )

        return target.key

    async def success(
        self,
        job,
        power=250
    ):

        return await self.scheduler.complete(

            job,

            PollResult(

                key=job.key,

                success=True,

                measured_at=utc_now(),

                values={
                    "load_power": power
                },

                response_ms=1200
            )
        )

    async def failure(self, job):

        return await self.scheduler.complete(

            job,

            PollResult(

                key=job.key,

                success=False,

                error_type="PollTimeout",

                response_ms=25000
            )
        )

    async def test_01_initial_state(self):

        info = await self.scheduler.get_info()

        self.assertEqual(
            info["registered_devices"],
            0
        )

        self.assertEqual(
            info["running_jobs"],
            0
        )

    async def test_02_invalid_concurrency(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            CollectorScheduler(
                max_concurrent=0
            )

    async def test_03_invalid_account_limit(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            CollectorScheduler(
                max_per_account=0
            )

    async def test_04_policy_mismatch(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            CollectorScheduler(

                policy=PollPolicy(
                    active_interval=5
                ),

                presence=self.presence
            )

    async def test_05_add_target(self):

        await self.add()

        info = await self.scheduler.get_info()

        self.assertEqual(
            info["registered_devices"],
            1
        )

        self.assertEqual(
            info["queued_jobs"],
            1
        )

    async def test_06_duplicate_target(self):

        await self.add()

        with self.assertRaises(
            CollectorStateError
        ):

            await self.add()

    async def test_07_disabled_target(self):

        key = await self.add(
            enabled=False
        )

        status = await (
            self.scheduler.get_device_status(
                key
            )
        )

        self.assertEqual(
            status["state"],
            "disabled"
        )

        self.assertIsNone(
            await self.scheduler.acquire_ready()
        )

    async def test_08_acquire_empty(self):

        self.assertIsNone(
            await self.scheduler.acquire_ready()
        )

    async def test_09_acquire_ready(self):

        key = await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        self.assertEqual(
            job.key,
            key
        )

    async def test_10_staggered_start(self):

        key = await self.add(
            stagger=True
        )

        status = await (
            self.scheduler.get_device_status(
                key
            )
        )

        delay = status[
            "next_poll_in_seconds"
        ]

        self.assertGreaterEqual(
            delay,
            0
        )

        self.assertLess(
            delay,
            30
        )

    async def test_11_no_early_poll(self):

        await self.add(
            stagger=True
        )

        self.assertIsNone(
            await self.scheduler.acquire_ready()
        )

        self.clock.advance(30)

        self.assertIsNotNone(
            await self.scheduler.acquire_ready()
        )

    async def test_12_no_duplicate_running(self):

        await self.add()

        first = await (
            self.scheduler.acquire_ready()
        )

        second = await (
            self.scheduler.acquire_ready()
        )

        self.assertIsNotNone(first)

        self.assertIsNone(second)

    async def test_13_running_state(self):

        key = await self.add()

        await self.scheduler.acquire_ready()

        status = await (
            self.scheduler.get_device_status(
                key
            )
        )

        self.assertTrue(
            status["running"]
        )

        self.assertEqual(
            status["state"],
            "polling"
        )

    async def test_14_global_concurrency(self):

        for index in range(6):

            await self.add(
                device=f"device_{index}"
            )

        jobs = [

            await self.scheduler.acquire_ready()

            for _ in range(6)
        ]

        self.assertEqual(

            sum(
                job is not None
                for job in jobs
            ),

            4
        )

    async def test_15_account_concurrency(self):

        await self.add(
            device="device_1",
            account="account_1"
        )

        await self.add(
            device="device_2",
            account="account_1"
        )

        self.assertIsNotNone(
            await self.scheduler.acquire_ready()
        )

        self.assertIsNone(
            await self.scheduler.acquire_ready()
        )

    async def test_16_independent_accounts(self):

        await self.add(
            device="device_1",
            account="account_1"
        )

        await self.add(
            device="device_2",
            account="account_2"
        )

        self.assertIsNotNone(
            await self.scheduler.acquire_ready()
        )

        self.assertIsNotNone(
            await self.scheduler.acquire_ready()
        )

    async def test_17_skip_blocked_account(self):

        await self.add(
            device="device_1",
            account="account_1"
        )

        await self.add(
            device="device_2",
            account="account_1"
        )

        key = await self.add(
            device="device_3",
            account="account_2"
        )

        await self.scheduler.acquire_ready()

        job = await (
            self.scheduler.acquire_ready()
        )

        self.assertEqual(
            job.key,
            key
        )

    async def test_18_user_isolation(self):

        first = await self.add(
            user="user_1",
            account="account_1"
        )

        second = await self.add(
            user="user_2",
            account="account_1"
        )

        self.assertNotEqual(
            first,
            second
        )

        self.assertIsNotNone(
            await self.scheduler.acquire_ready()
        )

        self.assertIsNotNone(
            await self.scheduler.acquire_ready()
        )

    async def test_19_active_priority(self):

        self.presence.heartbeat(
            "user_2",
            "phone"
        )

        await self.add(
            user="user_1"
        )

        active = await self.add(
            user="user_2"
        )

        job = await (
            self.scheduler.acquire_ready()
        )

        self.assertEqual(
            job.key,
            active
        )

        self.assertEqual(
            job.priority,
            PollPriority.ACTIVE
        )

    async def test_20_overdue_fairness(self):

        older = await self.add(
            user="user_1"
        )

        self.clock.advance(5)

        self.presence.heartbeat(
            "user_2",
            "phone"
        )

        await self.add(
            user="user_2"
        )

        job = await (
            self.scheduler.acquire_ready()
        )

        self.assertEqual(
            job.key,
            older
        )

    async def test_21_success_counters(self):

        await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        status = await self.success(job)

        self.assertEqual(
            status["total_requests"],
            1
        )

        self.assertEqual(
            status["successful_requests"],
            1
        )

        self.assertEqual(
            status["failed_requests"],
            0
        )

    async def test_22_success_timestamp(self):

        await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        status = await self.success(job)

        self.assertIsNotNone(
            status["last_success"]
        )

        self.assertEqual(
            status["response_ms"],
            1200
        )

    async def test_23_inactive_interval(self):

        await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        await self.success(job)

        self.clock.advance(29)

        self.assertIsNone(
            await self.scheduler.acquire_ready()
        )

        self.clock.advance(1)

        self.assertIsNotNone(
            await self.scheduler.acquire_ready()
        )

    async def test_24_active_interval(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        await self.success(job)

        self.clock.advance(9)

        self.assertIsNone(
            await self.scheduler.acquire_ready()
        )

        self.clock.advance(1)

        self.assertIsNotNone(
            await self.scheduler.acquire_ready()
        )

    async def test_25_profile_minimum(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        await self.add(
            minimum=45
        )

        job = await (
            self.scheduler.acquire_ready()
        )

        await self.success(job)

        self.clock.advance(44)

        self.assertIsNone(
            await self.scheduler.acquire_ready()
        )

        self.clock.advance(1)

        self.assertIsNotNone(
            await self.scheduler.acquire_ready()
        )

    async def test_26_request_duration(self):

        await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        self.clock.advance(8)

        await self.success(job)

        status = await (
            self.scheduler.get_device_status(
                job.key
            )
        )

        self.assertEqual(
            status["next_poll_in_seconds"],
            22
        )

    async def test_27_slow_request(self):

        await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        self.clock.advance(35)

        await self.success(job)

        self.assertIsNotNone(
            await self.scheduler.acquire_ready()
        )

    async def test_28_failure_counters(self):

        await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        status = await self.failure(job)

        self.assertEqual(
            status["failed_requests"],
            1
        )

        self.assertEqual(
            status["consecutive_errors"],
            1
        )

        self.assertEqual(
            status["last_error"],
            "PollTimeout"
        )

    async def test_29_first_retry(self):

        await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        await self.failure(job)

        self.clock.advance(29)

        self.assertIsNone(
            await self.scheduler.acquire_ready()
        )

        self.clock.advance(1)

        job = await (
            self.scheduler.acquire_ready()
        )

        self.assertEqual(
            job.priority,
            PollPriority.RETRY
        )

    async def test_30_retry_backoff(self):

        key = await self.add()

        for delay in [
            30, 60, 120, 240, 300, 300
        ]:

            job = await (
                self.scheduler.acquire_ready()
            )

            self.assertIsNotNone(job)

            await self.failure(job)

            status = await (
                self.scheduler.get_device_status(
                    key
                )
            )

            self.assertEqual(
                status["next_poll_in_seconds"],
                delay
            )

            self.clock.advance(delay)

    async def test_31_recovery_resets_errors(self):

        await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        await self.failure(job)

        self.clock.advance(30)

        job = await (
            self.scheduler.acquire_ready()
        )

        status = await self.success(job)

        self.assertEqual(
            status["consecutive_errors"],
            0
        )

        self.assertIsNone(
            status["last_error"]
        )

    async def test_32_release_account(self):

        await self.add(
            device="device_1",
            account="account_1"
        )

        second = await self.add(
            device="device_2",
            account="account_1"
        )

        job = await (
            self.scheduler.acquire_ready()
        )

        await self.success(job)

        job = await (
            self.scheduler.acquire_ready()
        )

        self.assertEqual(
            job.key,
            second
        )

    async def test_33_refresh_active_user(self):

        key = await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        await self.success(job)

        self.clock.advance(5)

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        await self.scheduler.refresh_user(
            "user_1"
        )

        status = await (
            self.scheduler.get_device_status(
                key
            )
        )

        self.assertEqual(
            status["next_poll_in_seconds"],
            5
        )

    async def test_34_refresh_inactive_user(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        key = await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        await self.success(job)

        self.clock.advance(5)

        self.presence.disconnect(
            "user_1",
            "phone"
        )

        await self.scheduler.refresh_user(
            "user_1"
        )

        status = await (
            self.scheduler.get_device_status(
                key
            )
        )

        self.assertEqual(
            status["next_poll_in_seconds"],
            25
        )

    async def test_35_refresh_preserves_backoff(self):

        key = await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        await self.failure(job)

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        updated = await (
            self.scheduler.refresh_user(
                "user_1"
            )
        )

        self.assertEqual(
            updated,
            0
        )

        status = await (
            self.scheduler.get_device_status(
                key
            )
        )

        self.assertEqual(
            status["next_poll_in_seconds"],
            30
        )

    async def test_36_remove_queued(self):

        key = await self.add()

        self.assertTrue(
            await self.scheduler.remove_target(
                key
            )
        )

        self.assertIsNone(
            await self.scheduler.acquire_ready()
        )

    async def test_37_remove_running(self):

        key = await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        await self.scheduler.remove_target(
            key
        )

        await self.success(job)

        self.clock.advance(60)

        self.assertIsNone(
            await self.scheduler.acquire_ready()
        )

        info = await self.scheduler.get_info()

        self.assertEqual(
            info["registered_devices"],
            0
        )

        self.assertEqual(
            info["running_jobs"],
            0
        )

    async def test_38_remove_unknown(self):

        self.assertFalse(
            await self.scheduler.remove_target(
                DeviceKey(
                    "unknown",
                    "unknown"
                )
            )
        )

    async def test_39_remove_and_readd(self):

        key = await self.add()

        await self.scheduler.remove_target(
            key
        )

        await self.add()

        self.assertIsNotNone(
            await self.scheduler.acquire_ready()
        )

        self.assertIsNone(
            await self.scheduler.acquire_ready()
        )

    async def test_40_duplicate_completion(self):

        await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        await self.success(job)

        with self.assertRaises(
            CollectorStateError
        ):

            await self.success(job)

    async def test_41_wrong_result_owner(self):

        await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        result = PollResult(

            key=DeviceKey(
                "other_user",
                "device_1"
            ),

            success=False,

            error_type="PollTimeout"
        )

        with self.assertRaises(
            CollectorValidationError
        ):

            await self.scheduler.complete(

                job,

                result
            )

        await self.scheduler.abandon(job)

    async def test_42_abandon_job(self):

        key = await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        self.assertTrue(
            await self.scheduler.abandon(job)
        )

        status = await (
            self.scheduler.get_device_status(
                key
            )
        )

        self.assertFalse(
            status["running"]
        )

        self.assertEqual(
            status["last_error"],
            "PollCancelled"
        )

    async def test_43_duplicate_abandon(self):

        await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        await self.scheduler.abandon(job)

        self.assertFalse(
            await self.scheduler.abandon(job)
        )

    async def test_44_storage_counters(self):

        key = await self.add()

        for outcome in [
            "saved",
            "unchanged",
            "error"
        ]:

            await self.scheduler.record_storage(

                key,

                outcome
            )

        status = await (
            self.scheduler.get_device_status(
                key
            )
        )

        self.assertEqual(
            status["saved_records"],
            1
        )

        self.assertEqual(
            status["unchanged_records"],
            1
        )

        self.assertEqual(
            status["storage_errors"],
            1
        )

        self.assertEqual(
            status["failed_requests"],
            0
        )

    async def test_45_invalid_storage_outcome(self):

        key = await self.add()

        with self.assertRaises(
            CollectorValidationError
        ):

            await self.scheduler.record_storage(

                key,

                "invalid"
            )

    async def test_46_user_device_listing(self):

        await self.add(
            user="user_1",
            device="device_1"
        )

        await self.add(
            user="user_1",
            device="device_2"
        )

        await self.add(
            user="user_2"
        )

        devices = await (
            self.scheduler.list_user_devices(
                "user_1"
            )
        )

        self.assertEqual(
            len(devices),
            2
        )

        self.assertTrue(

            all(

                item["user_id"] == "user_1"

                for item in devices
            )
        )

    async def test_47_queue_compaction(self):

        await self.add()

        for _ in range(500):

            await self.scheduler.refresh_user(
                "user_1"
            )

        info = await self.scheduler.get_info()

        self.assertEqual(
            info["queued_jobs"],
            1
        )

        self.assertLessEqual(
            len(self.scheduler._queue),
            128
        )

    async def test_48_close_scheduler(self):

        await self.add()

        await self.scheduler.close()

        self.assertIsNone(
            await self.scheduler.acquire_ready()
        )

        self.assertIsNone(
            await self.scheduler.acquire()
        )

        with self.assertRaises(
            CollectorStateError
        ):

            await self.add(
                device="device_2"
            )

    async def test_49_close_running_job(self):

        key = await self.add()

        job = await (
            self.scheduler.acquire_ready()
        )

        await self.scheduler.close()

        await self.success(job)

        status = await (
            self.scheduler.get_device_status(
                key
            )
        )

        self.assertEqual(
            status["state"],
            "stopped"
        )

        info = await self.scheduler.get_info()

        self.assertEqual(
            info["running_jobs"],
            0
        )

        self.assertEqual(
            info["queued_jobs"],
            0
        )

    async def test_50_waiting_worker_wakeup(self):

        task = asyncio.create_task(
            self.scheduler.acquire()
        )

        try:

            await asyncio.sleep(0)

            key = await self.add()

            job = await asyncio.wait_for(

                task,

                timeout=2
            )

            self.assertEqual(
                job.key,
                key
            )

            await self.success(job)

        finally:

            if not task.done():

                task.cancel()

                await asyncio.gather(

                    task,

                    return_exceptions=True
                )

    async def test_51_waiting_worker_close(self):

        task = asyncio.create_task(
            self.scheduler.acquire()
        )

        try:

            await asyncio.sleep(0)

            await self.scheduler.close()

            result = await asyncio.wait_for(

                task,

                timeout=2
            )

            self.assertIsNone(result)

        finally:

            if not task.done():

                task.cancel()

                await asyncio.gather(

                    task,

                    return_exceptions=True
                )

    async def test_52_cancel_waiting_worker(self):

        task = asyncio.create_task(
            self.scheduler.acquire()
        )

        await asyncio.sleep(0)

        task.cancel()

        with self.assertRaises(
            asyncio.CancelledError
        ):

            await task

        await self.add()

        self.assertIsNotNone(
            await self.scheduler.acquire_ready()
        )

    async def test_53_concurrent_acquire(self):

        for index in range(20):

            await self.add(
                device=f"device_{index}"
            )

        results = await asyncio.gather(

            *(

                self.scheduler.acquire_ready()

                for _ in range(20)
            )
        )

        jobs = [

            job

            for job in results

            if job is not None
        ]

        self.assertEqual(
            len(jobs),
            4
        )

        self.assertEqual(

            len({
                job.key
                for job in jobs
            }),

            4
        )

        for job in jobs:

            await self.success(job)

        info = await self.scheduler.get_info()

        self.assertEqual(
            info["running_jobs"],
            0
        )

    async def test_54_old_job_rejected(self):

        await self.add()

        first = await (
            self.scheduler.acquire_ready()
        )

        await self.success(first)

        self.clock.advance(30)

        second = await (
            self.scheduler.acquire_ready()
        )

        self.assertNotEqual(

            first.generation,

            second.generation
        )

        with self.assertRaises(
            CollectorStateError
        ):

            await self.success(first)

        await self.success(second)

    async def test_55_simulated_devices(self):

        for index in range(100):

            await self.add(

                device=f"device_{index}",

                user=f"user_{index // 5}",

                account=f"account_{index // 5}"
            )

        completed = set()

        for _ in range(100):

            job = await (
                self.scheduler.acquire_ready()
            )

            self.assertIsNotNone(job)

            self.assertNotIn(
                job.key,
                completed
            )

            completed.add(job.key)

            await self.success(job)

        self.assertEqual(
            len(completed),
            100
        )

        info = await self.scheduler.get_info()

        self.assertEqual(
            info["registered_devices"],
            100
        )

        self.assertEqual(
            info["queued_jobs"],
            100
        )

        self.assertEqual(
            info["running_jobs"],
            0
        )

        self.assertIsNone(
            await self.scheduler.acquire_ready()
        )


if __name__ == "__main__":

    suite = (
        unittest.TestLoader()
        .loadTestsFromTestCase(
            CollectorSchedulerTest
        )
    )

    result = unittest.TextTestRunner(

        verbosity=2

    ).run(suite)

    failed = (

        len(result.failures)

        + len(result.errors)
    )

    passed = (

        result.testsRun

        - failed

        - len(result.skipped)
    )

    print("\n" + "=" * 50)

    print("COLLECTOR SCHEDULER TEST")

    print("TOTAL:", result.testsRun)

    print("PASSED:", passed)

    print("FAILED:", failed)

    print("SKIPPED:", len(result.skipped))

    print("=" * 50)

    raise SystemExit(

        0 if result.wasSuccessful() else 1
    )
