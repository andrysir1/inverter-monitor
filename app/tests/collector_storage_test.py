import asyncio
import unittest
import uuid

from datetime import (
    datetime,
    timezone,
    timedelta
)

from app.database import database

from app.core.transactions import transactions

from app.collector.base import (
    DeviceKey,
    PollPolicy,
    PollResult,
    CollectorValidationError,
    CollectorStateError
)

from app.collector.storage import (
    CollectorStorage
)


class RollbackTestData(Exception):

    pass


class CollectorStorageTest(
    unittest.IsolatedAsyncioTestCase
):

    async def asyncSetUp(self):

        await database.connect()

        self.storage = CollectorStorage()

        await self.storage.initialize()

        suffix = uuid.uuid4().hex

        self.user_id = (
            "collector_test_" + suffix
        )

        self.other_user_id = (
            "collector_other_" + suffix
        )

        self.device_id = "test_device"

        self.key = DeviceKey(

            self.user_id,

            self.device_id
        )

        self.other_key = DeviceKey(

            self.other_user_id,

            self.device_id
        )

        self.now = datetime.now(
            timezone.utc
        ).replace(microsecond=0)

        self.values = {

            "solar_power": 100,

            "grid_power": 0,

            "load_power": 250,

            "battery_power": -150,

            "battery_voltage": 25.4
        }

    async def asyncTearDown(self):

        await database.close()

    async def create_user(
        self,
        user_id,
        active=True
    ):

        await transactions.execute(
            """
            INSERT INTO users
            (
                id,
                username,
                email,
                password_hash,
                is_active,
                email_verified
            )

            VALUES (
                $1,
                $2,
                $3,
                $4,
                $5,
                FALSE
            )
            """,

            user_id,

            user_id,

            user_id + "@example.invalid",

            "test_hash_not_for_login",

            active
        )

    async def create_device(
        self,
        key,
        enabled=True
    ):

        await transactions.execute(
            """
            INSERT INTO registered_devices
            (
                user_id,
                device_id,
                device_type,
                name,
                manufacturer,
                model,
                profile_id,
                profile_version,
                protocol_id,
                adapter_id,
                enabled,
                metadata
            )

            VALUES (
                $1,
                $2,
                'hybrid_inverter',
                'Collector test device',
                'ANENJI',
                '4.2 kW 24 V',
                'anenji_4_2kw_24v',
                '1.0.0',
                'modbus_rtu',
                'profiled',
                $3,
                '{}'::jsonb
            )
            """,

            key.user_id,

            key.device_id,

            enabled
        )

    async def prepare(
        self,
        other=False,
        enabled=True,
        active=True
    ):

        await self.create_user(

            self.user_id,

            active=active
        )

        await self.create_device(

            self.key,

            enabled=enabled
        )

        if other:

            await self.create_user(
                self.other_user_id
            )

            await self.create_device(
                self.other_key
            )

    def result(
        self,
        seconds=0,
        values=None,
        key=None
    ):

        return PollResult(

            key=(
                key if key is not None
                else self.key
            ),

            success=True,

            measured_at=(

                self.now
                + timedelta(seconds=seconds)
            ),

            values=(

                dict(self.values)

                if values is None

                else dict(values)
            ),

            response_ms=1200
        )

    async def isolated(self, operation):

        try:

            async with transactions.transaction():

                await operation()

                raise RollbackTestData()

        except RollbackTestData:

            pass

        remaining = await transactions.fetchval(
            """
            SELECT COUNT(*)

            FROM collector_measurements

            WHERE user_id IN ($1, $2)
            """,

            self.user_id,

            self.other_user_id
        )

        self.assertEqual(
            remaining,
            0
        )

        users_remaining = (
            await transactions.fetchval(
                """
                SELECT COUNT(*)

                FROM users

                WHERE id IN ($1, $2)
                """,

                self.user_id,

                self.other_user_id
            )
        )

        self.assertEqual(
            users_remaining,
            0
        )

        devices_remaining = (
            await transactions.fetchval(
                """
                SELECT COUNT(*)

                FROM registered_devices

                WHERE user_id IN ($1, $2)
                """,

                self.user_id,

                self.other_user_id
            )
        )

        self.assertEqual(
            devices_remaining,
            0
        )

    async def test_01_table_exists(self):

        result = await transactions.fetchval(
            """
            SELECT to_regclass(
                'collector_measurements'
            )::text
            """
        )

        self.assertIsNotNone(result)

    async def test_02_initialize_twice(self):

        self.assertFalse(
            await self.storage.initialize()
        )

    async def test_03_storage_info(self):

        info = self.storage.get_info()

        self.assertTrue(
            info["initialized"]
        )

        self.assertTrue(
            info["change_only"]
        )

        self.assertFalse(
            info["control_allowed"]
        )

        self.assertFalse(
            info["legacy_measurements_modified"]
        )

    async def test_04_invalid_policy(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            CollectorStorage(
                policy="invalid"
            )

    async def test_05_invalid_gap(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            CollectorStorage(
                max_confirmation_gap=0
            )

    async def test_06_initial_record(self):

        async def operation():

            await self.prepare()

            outcome = await self.storage.save_result(
                self.result()
            )

            self.assertEqual(
                outcome,
                "saved"
            )

            row = await self.storage.get_latest(
                self.key
            )

            self.assertEqual(
                row["record_type"],
                "initial"
            )

            self.assertEqual(
                row["confirmation_count"],
                1
            )

            self.assertFalse(
                row["gap_before"]
            )

        await self.isolated(operation)

    async def test_07_saved_values(self):

        async def operation():

            await self.prepare()

            await self.storage.save_result(
                self.result()
            )

            row = await self.storage.get_latest(
                self.key
            )

            self.assertEqual(
                row["values"],
                self.values
            )

        await self.isolated(operation)

    async def test_08_changed_record(self):

        async def operation():

            await self.prepare()

            await self.storage.save_result(
                self.result()
            )

            changed = dict(self.values)

            changed["load_power"] = 310

            outcome = await self.storage.save_result(

                self.result(
                    seconds=10,
                    values=changed
                )
            )

            self.assertEqual(
                outcome,
                "saved"
            )

            row = await self.storage.get_latest(
                self.key
            )

            self.assertEqual(
                row["record_type"],
                "changed"
            )

            self.assertEqual(
                row["values"]["load_power"],
                310
            )

            self.assertEqual(
                await self.storage.count(self.key),
                2
            )

        await self.isolated(operation)

    async def test_09_unchanged_record(self):

        async def operation():

            await self.prepare()

            await self.storage.save_result(
                self.result()
            )

            outcome = await self.storage.save_result(
                self.result(seconds=10)
            )

            self.assertEqual(
                outcome,
                "unchanged"
            )

            self.assertEqual(
                await self.storage.count(self.key),
                1
            )

        await self.isolated(operation)

    async def test_10_confirmation_count(self):

        async def operation():

            await self.prepare()

            for seconds in (0, 10, 20):

                await self.storage.save_result(
                    self.result(seconds=seconds)
                )

            row = await self.storage.get_latest(
                self.key
            )

            self.assertEqual(
                row["confirmation_count"],
                3
            )

        await self.isolated(operation)

    async def test_11_confirmation_timestamp(self):

        async def operation():

            await self.prepare()

            await self.storage.save_result(
                self.result()
            )

            await self.storage.save_result(
                self.result(seconds=20)
            )

            row = await self.storage.get_latest(
                self.key
            )

            self.assertEqual(

                row["last_confirmed_at"],

                (
                    self.now
                    + timedelta(seconds=20)
                ).isoformat()
            )

            self.assertEqual(

                row["measured_at"],

                self.now.isoformat()
            )

        await self.isolated(operation)

    async def test_12_heartbeat_record(self):

        async def operation():

            await self.prepare()

            for seconds in (0, 10, 20, 30):

                await self.storage.save_result(
                    self.result(seconds=seconds)
                )

            row = await self.storage.get_latest(
                self.key
            )

            self.assertEqual(
                row["record_type"],
                "heartbeat"
            )

            self.assertEqual(
                await self.storage.count(self.key),
                2
            )

        await self.isolated(operation)

    async def test_13_exact_gap_boundary(self):

        async def operation():

            await self.prepare()

            await self.storage.save_result(
                self.result()
            )

            await self.storage.save_result(
                self.result(seconds=30)
            )

            row = await self.storage.get_latest(
                self.key
            )

            self.assertFalse(
                row["gap_before"]
            )

            self.assertEqual(
                row["record_type"],
                "heartbeat"
            )

        await self.isolated(operation)

    async def test_14_gap_detection(self):

        async def operation():

            await self.prepare()

            await self.storage.save_result(
                self.result()
            )

            await self.storage.save_result(
                self.result(seconds=40)
            )

            row = await self.storage.get_latest(
                self.key
            )

            self.assertTrue(
                row["gap_before"]
            )

            self.assertEqual(
                row["record_type"],
                "recovered"
            )

        await self.isolated(operation)

    async def test_15_gap_after_confirmation(self):

        async def operation():

            await self.prepare()

            for seconds in (0, 10, 20, 60):

                await self.storage.save_result(
                    self.result(seconds=seconds)
                )

            row = await self.storage.get_latest(
                self.key
            )

            self.assertTrue(
                row["gap_before"]
            )

        await self.isolated(operation)

    async def test_16_duplicate_timestamp(self):

        async def operation():

            await self.prepare()

            result = self.result()

            await self.storage.save_result(result)

            outcome = await self.storage.save_result(
                result
            )

            self.assertEqual(
                outcome,
                "unchanged"
            )

            self.assertEqual(
                await self.storage.count(self.key),
                1
            )

            row = await self.storage.get_latest(
                self.key
            )

            self.assertEqual(
                row["confirmation_count"],
                1
            )

        await self.isolated(operation)

    async def test_17_conflicting_timestamp(self):

        async def operation():

            await self.prepare()

            await self.storage.save_result(
                self.result()
            )

            changed = dict(self.values)

            changed["load_power"] = 999

            with self.assertRaises(
                CollectorStateError
            ):

                await self.storage.save_result(
                    self.result(values=changed)
                )

        await self.isolated(operation)

    async def test_18_out_of_order(self):

        async def operation():

            await self.prepare()

            await self.storage.save_result(
                self.result(seconds=20)
            )

            with self.assertRaises(
                CollectorStateError
            ):

                await self.storage.save_result(
                    self.result(seconds=10)
                )

        await self.isolated(operation)

    async def test_19_zero_value(self):

        async def operation():

            await self.prepare()

            values = {
                "solar_power": 0
            }

            await self.storage.save_result(
                self.result(values=values)
            )

            row = await self.storage.get_latest(
                self.key
            )

            self.assertEqual(
                row["values"]["solar_power"],
                0
            )

        await self.isolated(operation)

    async def test_20_negative_value(self):

        async def operation():

            await self.prepare()

            values = {
                "battery_power": -250
            }

            await self.storage.save_result(
                self.result(values=values)
            )

            row = await self.storage.get_latest(
                self.key
            )

            self.assertEqual(
                row["values"]["battery_power"],
                -250
            )

        await self.isolated(operation)

    async def test_21_missing_value(self):

        async def operation():

            await self.prepare()

            values = {
                "grid_power": None
            }

            await self.storage.save_result(
                self.result(values=values)
            )

            row = await self.storage.get_latest(
                self.key
            )

            self.assertIsNone(
                row["values"]["grid_power"]
            )

        await self.isolated(operation)

    async def test_22_zero_differs_from_null(self):

        async def operation():

            await self.prepare()

            await self.storage.save_result(

                self.result(
                    values={"grid_power": 0}
                )
            )

            outcome = await self.storage.save_result(

                self.result(

                    seconds=10,

                    values={"grid_power": None}
                )
            )

            self.assertEqual(
                outcome,
                "saved"
            )

            self.assertEqual(
                await self.storage.count(self.key),
                2
            )

        await self.isolated(operation)

    async def test_23_nan_rejected(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            await self.storage.save_result(

                self.result(

                    values={
                        "load_power": float("nan")
                    }
                )
            )

    async def test_24_infinity_rejected(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            await self.storage.save_result(

                self.result(

                    values={
                        "load_power": float("inf")
                    }
                )
            )

    async def test_25_credentials_rejected(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            await self.storage.save_result(

                self.result(

                    values={
                        "password": "test"
                    }
                )
            )

    async def test_26_nested_values_rejected(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            await self.storage.save_result(

                self.result(

                    values={
                        "load_power": {"value": 250}
                    }
                )
            )

    async def test_27_failed_result_rejected(self):

        result = PollResult(

            key=self.key,

            success=False,

            error_type="PollTimeout"
        )

        with self.assertRaises(
            CollectorValidationError
        ):

            await self.storage.save_result(
                result
            )

    async def test_28_unknown_device(self):

        async def operation():

            await self.create_user(
                self.user_id
            )

            with self.assertRaises(
                CollectorStateError
            ):

                await self.storage.save_result(
                    self.result()
                )

        await self.isolated(operation)

    async def test_29_disabled_device(self):

        async def operation():

            await self.prepare(
                enabled=False
            )

            with self.assertRaises(
                CollectorStateError
            ):

                await self.storage.save_result(
                    self.result()
                )

        await self.isolated(operation)

    async def test_30_inactive_user(self):

        async def operation():

            await self.prepare(
                active=False
            )

            with self.assertRaises(
                CollectorStateError
            ):

                await self.storage.save_result(
                    self.result()
                )

        await self.isolated(operation)

    async def test_31_user_isolation(self):

        async def operation():

            await self.prepare(
                other=True
            )

            await self.storage.save_result(
                self.result()
            )

            await self.storage.save_result(

                self.result(

                    key=self.other_key,

                    values={
                        "load_power": 999
                    }
                )
            )

            first = await self.storage.get_latest(
                self.key
            )

            second = await self.storage.get_latest(
                self.other_key
            )

            self.assertEqual(
                first["values"]["load_power"],
                250
            )

            self.assertEqual(
                second["values"]["load_power"],
                999
            )

        await self.isolated(operation)

    async def test_32_device_isolation(self):

        async def operation():

            await self.prepare()

            second_key = DeviceKey(

                self.user_id,

                "second_device"
            )

            await self.create_device(
                second_key
            )

            await self.storage.save_result(
                self.result()
            )

            await self.storage.save_result(

                self.result(

                    key=second_key,

                    values={
                        "load_power": 500
                    }
                )
            )

            first = await self.storage.get_latest(
                self.key
            )

            second = await self.storage.get_latest(
                second_key
            )

            self.assertEqual(
                first["values"]["load_power"],
                250
            )

            self.assertEqual(
                second["values"]["load_power"],
                500
            )

        await self.isolated(operation)

    async def test_33_empty_history(self):

        async def operation():

            await self.prepare()

            self.assertIsNone(

                await self.storage.get_latest(
                    self.key
                )
            )

            self.assertEqual(
                await self.storage.count(self.key),
                0
            )

        await self.isolated(operation)

    async def test_34_read_range(self):

        async def operation():

            await self.prepare()

            for seconds in (0, 10, 20):

                await self.storage.save_result(

                    self.result(

                        seconds=seconds,

                        values={
                            "load_power": seconds
                        }
                    )
                )

            result = await self.storage.read_range(

                self.key,

                self.now,

                self.now + timedelta(seconds=30)
            )

            self.assertEqual(
                result["count"],
                3
            )

            self.assertFalse(
                result["truncated"]
            )

        await self.isolated(operation)

    async def test_35_range_end_exclusive(self):

        async def operation():

            await self.prepare()

            for seconds in (0, 10, 20):

                await self.storage.save_result(

                    self.result(

                        seconds=seconds,

                        values={
                            "load_power": seconds
                        }
                    )
                )

            result = await self.storage.read_range(

                self.key,

                self.now,

                self.now + timedelta(seconds=20)
            )

            self.assertEqual(
                result["count"],
                2
            )

        await self.isolated(operation)

    async def test_36_range_limit(self):

        async def operation():

            await self.prepare()

            for seconds in (0, 10, 20):

                await self.storage.save_result(

                    self.result(

                        seconds=seconds,

                        values={
                            "load_power": seconds
                        }
                    )
                )

            result = await self.storage.read_range(

                self.key,

                self.now,

                self.now + timedelta(seconds=30),

                limit=2
            )

            self.assertEqual(
                result["count"],
                2
            )

            self.assertTrue(
                result["truncated"]
            )

            self.assertIsNotNone(
                result["next_after"]
            )

        await self.isolated(operation)

    async def test_37_invalid_range(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            await self.storage.read_range(

                self.key,

                self.now,

                self.now
            )

    async def test_38_invalid_limit(self):

        with self.assertRaises(
            CollectorValidationError
        ):

            await self.storage.read_range(

                self.key,

                self.now,

                self.now + timedelta(seconds=30),

                limit=0
            )

    async def test_39_change_only_disabled(self):

        storage = CollectorStorage(

            policy=PollPolicy(
                change_only=False
            )
        )

        await storage.initialize()

        async def operation():

            await self.prepare()

            for seconds in (0, 10, 20):

                await storage.save_result(
                    self.result(seconds=seconds)
                )

            self.assertEqual(
                await storage.count(self.key),
                3
            )

            row = await storage.get_latest(
                self.key
            )

            self.assertEqual(
                row["record_type"],
                "sample"
            )

        await self.isolated(operation)

    async def test_40_history_disabled_device(self):

        async def operation():

            await self.prepare()

            await self.storage.save_result(
                self.result()
            )

            await transactions.execute(
                """
                UPDATE registered_devices

                SET enabled = FALSE

                WHERE user_id = $1

                    AND device_id = $2
                """,

                self.user_id,

                self.device_id
            )

            row = await self.storage.get_latest(
                self.key
            )

            self.assertIsNotNone(row)

        await self.isolated(operation)

    async def test_41_field_order_independent(self):

        async def operation():

            await self.prepare()

            await self.storage.save_result(
                self.result()
            )

            reordered = dict(

                reversed(
                    list(self.values.items())
                )
            )

            outcome = await self.storage.save_result(

                self.result(

                    seconds=10,

                    values=reordered
                )
            )

            self.assertEqual(
                outcome,
                "unchanged"
            )

        await self.isolated(operation)

    async def test_42_rollback_cleanup(self):

        async def operation():

            await self.prepare(
                other=True
            )

            await self.storage.save_result(
                self.result()
            )

            await self.storage.save_result(

                self.result(
                    key=self.other_key
                )
            )

        await self.isolated(operation)


if __name__ == "__main__":

    suite = (

        unittest.TestLoader()

        .loadTestsFromTestCase(
            CollectorStorageTest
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

    print("COLLECTOR STORAGE TEST")

    print("TOTAL:", result.testsRun)

    print("PASSED:", passed)

    print("FAILED:", failed)

    print("SKIPPED:", len(result.skipped))

    print("=" * 50)

    raise SystemExit(

        0 if result.wasSuccessful() else 1
    )
