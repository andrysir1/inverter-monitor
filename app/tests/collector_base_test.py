import unittest

from datetime import (
    datetime,
    timezone,
    timedelta
)

from app.collector.base import (
    DeviceKey,
    PollPolicy,
    PollTarget,
    PollJob,
    PollRuntime,
    PollResult,
    PollState,
    PollPriority,
    CollectorValidationError,
    validate_identifier,
    validate_number,
    validate_timestamp,
    get_collector_capabilities
)

from app.collector.presence import (
    CollectorPresence
)


class FakeClock:

    def __init__(self):

        self.value = 1000.0

    def __call__(self):

        return self.value

    def advance(self, seconds):

        self.value += seconds


class CollectorBaseTest(unittest.TestCase):

    def setUp(self):

        self.key = DeviceKey(
            "user_1",
            "device_1"
        )

        self.policy = PollPolicy()

        self.now = datetime.now(
            timezone.utc
        )

    def test_01_identifier_valid(self):

        self.assertEqual(
            validate_identifier("device_1"),
            "device_1"
        )

    def test_02_identifier_empty(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            validate_identifier("")

    def test_03_identifier_whitespace(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            validate_identifier(" user ")

    def test_04_identifier_type(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            validate_identifier(123)

    def test_05_identifier_length(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            validate_identifier("a" * 257)

    def test_06_number_valid(self):

        self.assertEqual(
            validate_number(10),
            10.0
        )

    def test_07_number_boolean(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            validate_number(True)

    def test_08_number_nan(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            validate_number(float("nan"))

    def test_09_number_infinity(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            validate_number(float("inf"))

    def test_10_number_minimum(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            validate_number(-1)

    def test_11_number_maximum(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            validate_number(
                101,
                maximum=100
            )

    def test_12_timestamp_utc(self):

        self.assertEqual(
            validate_timestamp(self.now),
            self.now
        )

    def test_13_timestamp_naive(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            validate_timestamp(
                datetime(2026, 12, 5)
            )

    def test_14_timestamp_conversion(self):

        local = datetime(
            2026, 12, 5, 12, 0,
            tzinfo=timezone(
                timedelta(hours=2)
            )
        )

        result = validate_timestamp(local)

        self.assertEqual(result.hour, 10)

        self.assertEqual(
            result.tzinfo,
            timezone.utc
        )

    def test_15_timestamp_type(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            validate_timestamp("2026-12-05")

    def test_16_device_key(self):

        self.assertEqual(
            self.key.user_id,
            "user_1"
        )

        self.assertEqual(
            self.key.device_id,
            "device_1"
        )

    def test_17_device_key_ownership(self):

        other = DeviceKey(
            "user_2",
            "device_1"
        )

        self.assertNotEqual(
            self.key,
            other
        )

    def test_18_device_key_invalid(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            DeviceKey("", "device_1")

    def test_19_policy_defaults(self):

        self.assertEqual(
            self.policy.active_interval,
            10
        )

        self.assertEqual(
            self.policy.inactive_interval,
            30
        )

        self.assertEqual(
            self.policy.minimum_interval,
            5
        )

    def test_20_policy_active(self):

        self.assertEqual(
            self.policy.get_interval(True),
            10
        )

    def test_21_policy_inactive(self):

        self.assertEqual(
            self.policy.get_interval(False),
            30
        )

    def test_22_policy_device_minimum(self):

        self.assertEqual(
            self.policy.get_interval(
                True,
                60
            ),
            60
        )

    def test_23_policy_minimum_five(self):

        policy = PollPolicy(
            active_interval=5
        )

        self.assertEqual(
            policy.get_interval(True),
            5
        )

    def test_24_policy_invalid_minimum(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            PollPolicy(
                minimum_interval=4
            )

    def test_25_policy_invalid_active(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            PollPolicy(
                active_interval=4
            )

    def test_26_policy_invalid_inactive(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            PollPolicy(
                inactive_interval=8
            )

    def test_27_policy_invalid_retry(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            PollPolicy(
                retry_maximum=10
            )

    def test_28_policy_retry_sequence(self):

        expected = [
            30,
            60,
            120,
            240,
            300,
            300
        ]

        actual = [

            self.policy.get_retry_interval(i)

            for i in range(1, 7)
        ]

        self.assertEqual(
            actual,
            expected
        )

    def test_29_policy_retry_invalid(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            self.policy.get_retry_interval(0)

    def test_30_policy_change_only(self):

        self.assertTrue(
            self.policy.change_only
        )

        with self.assertRaises(
            CollectorValidationError
        ):

            PollPolicy(change_only=1)

    def test_31_target_valid(self):

        target = PollTarget(
            key=self.key,
            provider_id="dessmonitor",
            cloud_account_id="account_1"
        )

        self.assertTrue(target.enabled)

    def test_32_target_missing_provider(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            PollTarget(
                key=self.key,
                cloud_account_id="account_1"
            )

    def test_33_target_disabled(self):

        target = PollTarget(
            key=self.key,
            enabled=False
        )

        self.assertFalse(target.enabled)

    def test_34_target_invalid_interval(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            PollTarget(
                key=self.key,
                minimum_interval=0
            )

    def test_35_job_valid(self):

        job = PollJob(
            key=self.key,
            due_at=1000,
            priority=PollPriority.ACTIVE
        )

        self.assertEqual(
            job.priority,
            PollPriority.ACTIVE
        )

    def test_36_job_invalid_due(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            PollJob(
                key=self.key,
                due_at=-1
            )

    def test_37_job_invalid_attempt(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            PollJob(
                key=self.key,
                due_at=1000,
                attempt=-1
            )

    def test_38_job_invalid_generation(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            PollJob(
                key=self.key,
                due_at=1000,
                generation=-1
            )

    def test_39_runtime_defaults(self):

        runtime = PollRuntime(
            key=self.key
        )

        self.assertEqual(
            runtime.state,
            PollState.WAITING
        )

        self.assertEqual(
            runtime.total_requests,
            0
        )

    def test_40_runtime_serialization(self):

        runtime = PollRuntime(
            key=self.key,
            last_success=self.now
        )

        data = runtime.to_dict()

        self.assertEqual(
            data["user_id"],
            "user_1"
        )

        self.assertEqual(
            data["last_success"],
            self.now.isoformat()
        )

    def test_41_result_success(self):

        result = PollResult(
            key=self.key,
            success=True,
            measured_at=self.now,
            values={"solar_power": 100}
        )

        self.assertTrue(result.success)

    def test_42_result_missing_timestamp(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            PollResult(
                key=self.key,
                success=True,
                values={"solar_power": 100}
            )

    def test_43_result_missing_values(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            PollResult(
                key=self.key,
                success=True,
                measured_at=self.now
            )

    def test_44_result_failure(self):

        result = PollResult(
            key=self.key,
            success=False,
            error_type="PollTimeout"
        )

        self.assertFalse(result.success)

    def test_45_result_failure_with_values(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            PollResult(
                key=self.key,
                success=False,
                error_type="PollTimeout",
                values={"solar_power": 100}
            )

    def test_46_result_failure_without_error(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            PollResult(
                key=self.key,
                success=False
            )

    def test_47_result_success_with_error(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            PollResult(
                key=self.key,
                success=True,
                measured_at=self.now,
                values={"solar_power": 100},
                error_type="PollTimeout"
            )

    def test_48_result_negative_response(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            PollResult(
                key=self.key,
                success=False,
                response_ms=-1,
                error_type="PollTimeout"
            )

    def test_49_result_zero_and_null(self):

        result = PollResult(
            key=self.key,
            success=True,
            measured_at=self.now,
            values={
                "solar_power": 0,
                "grid_power": None
            }
        )

        self.assertEqual(
            result.values["solar_power"],
            0
        )

        self.assertIsNone(
            result.values["grid_power"]
        )

    def test_50_capabilities(self):

        data = get_collector_capabilities()

        self.assertTrue(
            data["multi_user"]
        )

        self.assertTrue(
            data["multi_device"]
        )

        self.assertFalse(
            data["control_allowed"]
        )


class CollectorPresenceTest(unittest.TestCase):

    def setUp(self):

        self.clock = FakeClock()

        self.presence = CollectorPresence(
            clock=self.clock
        )

    def test_51_initial_inactive(self):

        self.assertFalse(
            self.presence.is_active("user_1")
        )

    def test_52_first_heartbeat(self):

        result = self.presence.heartbeat(
            "user_1",
            "phone"
        )

        self.assertTrue(result["active"])

        self.assertTrue(
            result["became_active"]
        )

    def test_53_repeated_heartbeat(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        result = self.presence.heartbeat(
            "user_1",
            "phone"
        )

        self.assertFalse(
            result["became_active"]
        )

        self.assertEqual(
            result["active_sessions"],
            1
        )

    def test_54_multiple_sessions(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        result = self.presence.heartbeat(
            "user_1",
            "computer"
        )

        self.assertEqual(
            result["active_sessions"],
            2
        )

    def test_55_user_isolation(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        self.assertFalse(
            self.presence.is_active("user_2")
        )

    def test_56_disconnect_one_session(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        self.presence.heartbeat(
            "user_1",
            "computer"
        )

        result = self.presence.disconnect(
            "user_1",
            "phone"
        )

        self.assertTrue(result["active"])

        self.assertEqual(
            result["active_sessions"],
            1
        )

    def test_57_disconnect_last_session(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        result = self.presence.disconnect(
            "user_1",
            "phone"
        )

        self.assertFalse(result["active"])

        self.assertTrue(
            result["became_inactive"]
        )

    def test_58_disconnect_unknown(self):

        result = self.presence.disconnect(
            "user_1",
            "unknown"
        )

        self.assertFalse(result["removed"])

    def test_59_before_expiration(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        self.clock.advance(59)

        self.assertTrue(
            self.presence.is_active("user_1")
        )

    def test_60_exact_expiration(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        self.clock.advance(60)

        self.assertFalse(
            self.presence.is_active("user_1")
        )

    def test_61_heartbeat_renewal(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        self.clock.advance(50)

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        self.clock.advance(50)

        self.assertTrue(
            self.presence.is_active("user_1")
        )

    def test_62_independent_expiration(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        self.clock.advance(30)

        self.presence.heartbeat(
            "user_1",
            "computer"
        )

        self.clock.advance(30)

        result = self.presence.get_user_status(
            "user_1"
        )

        self.assertTrue(result["active"])

        self.assertEqual(
            result["active_sessions"],
            1
        )

    def test_63_active_interval(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        self.assertEqual(
            self.presence.get_poll_interval(
                "user_1"
            ),
            10
        )

    def test_64_inactive_interval(self):

        self.assertEqual(
            self.presence.get_poll_interval(
                "user_1"
            ),
            30
        )

    def test_65_profile_interval(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        self.assertEqual(
            self.presence.get_poll_interval(
                "user_1",
                device_minimum=45
            ),
            45
        )

    def test_66_cleanup(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        self.presence.heartbeat(
            "user_2",
            "phone"
        )

        self.clock.advance(60)

        self.assertEqual(
            self.presence.cleanup(),
            2
        )

    def test_67_clear_user(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        self.presence.heartbeat(
            "user_2",
            "phone"
        )

        self.assertEqual(
            self.presence.clear_user("user_1"),
            1
        )

        self.assertTrue(
            self.presence.is_active("user_2")
        )

    def test_68_clear_all(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        self.presence.heartbeat(
            "user_2",
            "phone"
        )

        self.assertEqual(
            self.presence.clear(),
            2
        )

        self.assertEqual(
            self.presence.get_info()[
                "active_users"
            ],
            0
        )

    def test_69_invalid_session(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            self.presence.heartbeat(
                "user_1",
                ""
            )

    def test_70_presence_info(self):

        self.presence.heartbeat(
            "user_1",
            "phone"
        )

        self.presence.heartbeat(
            "user_1",
            "computer"
        )

        self.presence.heartbeat(
            "user_2",
            "phone"
        )

        data = self.presence.get_info()

        self.assertEqual(
            data["active_users"],
            2
        )

        self.assertEqual(
            data["active_sessions"],
            3
        )

        self.assertFalse(
            data["database_required"]
        )

        self.assertFalse(
            data["control_allowed"]
        )


if __name__ == "__main__":

    suite = unittest.TestSuite()

    loader = unittest.TestLoader()

    suite.addTests(
        loader.loadTestsFromTestCase(
            CollectorBaseTest
        )
    )

    suite.addTests(
        loader.loadTestsFromTestCase(
            CollectorPresenceTest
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

    print("COLLECTOR BASE AND PRESENCE TEST")

    print("TOTAL:", result.testsRun)

    print("PASSED:", passed)

    print("FAILED:", failed)

    print("SKIPPED:", len(result.skipped))

    print("=" * 50)

    raise SystemExit(
        0 if result.wasSuccessful() else 1
    )
