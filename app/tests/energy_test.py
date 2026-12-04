import math
import unittest

from datetime import (
    date,
    datetime,
    timedelta,
    timezone
)

from unittest.mock import patch
from zoneinfo import ZoneInfo

from app.energy.integration import (
    EnergyIntegrator
)

from app.energy.quality import (
    energy_quality
)

from app.energy.balance import (
    energy_balance
)

from app.energy.history import (
    EnergyHistory,
    EnergyAccumulator
)


UTC = timezone.utc

BASE = datetime(
    2026, 12, 4, 8, 0,
    tzinfo=UTC
)


# ==========================================
# INTEGRATION TESTS
# ==========================================


class IntegrationTests(unittest.TestCase):

    def setUp(self):

        self.engine = EnergyIntegrator(
            max_gap=30
        )

    def segment(
        self,
        first,
        second,
        seconds=10,
        start=None,
        end=None
    ):

        return self.engine.integrate(
            BASE,
            BASE + timedelta(seconds=seconds),
            first,
            second,
            start,
            end
        )

    def test_01_constant_positive(self):

        result = self.segment(3600, 3600)

        self.assertAlmostEqual(
            result.positive_kwh, 0.01
        )

        self.assertEqual(
            result.negative_kwh, 0
        )

    def test_02_constant_negative(self):

        result = self.segment(-3600, -3600)

        self.assertAlmostEqual(
            result.negative_kwh, 0.01
        )

        self.assertAlmostEqual(
            result.net_kwh, -0.01
        )

    def test_03_zero(self):

        result = self.segment(0, 0)

        self.assertEqual(result.net_kwh, 0)
        self.assertEqual(result.covered_seconds, 10)

    def test_04_increasing_power(self):

        result = self.segment(0, 3600)

        self.assertAlmostEqual(
            result.positive_kwh, 0.005
        )

    def test_05_decreasing_power(self):

        result = self.segment(3600, 0)

        self.assertAlmostEqual(
            result.positive_kwh, 0.005
        )

    def test_06_positive_to_negative(self):

        result = self.segment(3600, -3600)

        self.assertAlmostEqual(
            result.positive_kwh, 0.0025
        )

        self.assertAlmostEqual(
            result.negative_kwh, 0.0025
        )

        self.assertAlmostEqual(
            result.net_kwh, 0
        )

    def test_07_negative_to_positive(self):

        result = self.segment(-3600, 3600)

        self.assertAlmostEqual(
            result.positive_kwh, 0.0025
        )

        self.assertAlmostEqual(
            result.negative_kwh, 0.0025
        )

    def test_08_asymmetric_crossing(self):

        result = self.segment(
            3600, -1800, 30
        )

        self.assertAlmostEqual(
            result.positive_kwh, 0.01
        )

        self.assertAlmostEqual(
            result.negative_kwh, 0.0025
        )

    def test_09_clipped_interval(self):

        result = self.segment(
            3600,
            3600,
            10,
            BASE + timedelta(seconds=2),
            BASE + timedelta(seconds=7)
        )

        self.assertAlmostEqual(
            result.positive_kwh, 0.005
        )

        self.assertEqual(
            result.covered_seconds, 5
        )

    def test_10_clipped_ramp(self):

        result = self.segment(
            0,
            3600,
            10,
            BASE + timedelta(seconds=5),
            BASE + timedelta(seconds=10)
        )

        self.assertAlmostEqual(
            result.positive_kwh, 0.00375
        )

    def test_11_missing_first(self):

        self.assertIsNone(
            self.segment(None, 100)
        )

    def test_12_missing_second(self):

        self.assertIsNone(
            self.segment(100, None)
        )

    def test_13_nan(self):

        self.assertIsNone(
            self.segment(float("nan"), 100)
        )

    def test_14_infinity(self):

        self.assertIsNone(
            self.segment(100, float("inf"))
        )

    def test_15_boolean(self):

        self.assertIsNone(
            self.segment(True, 100)
        )

    def test_16_invalid_text(self):

        self.assertIsNone(
            self.segment("invalid", 100)
        )

    def test_17_maximum_gap(self):

        result = self.segment(
            3600, 3600, 30
        )

        self.assertAlmostEqual(
            result.positive_kwh, 0.03
        )

    def test_18_excessive_gap(self):

        self.assertIsNone(
            self.segment(3600, 3600, 31)
        )

    def test_19_duplicate_timestamp(self):

        self.assertIsNone(
            self.segment(100, 100, 0)
        )

    def test_20_reverse_timestamp(self):

        self.assertIsNone(
            self.segment(100, 100, -10)
        )

    def test_21_naive_timestamp(self):

        with self.assertRaises(ValueError):

            self.engine.integrate(
                BASE.replace(tzinfo=None),
                BASE,
                100,
                100
            )

    def test_22_outside_period(self):

        self.assertIsNone(
            self.segment(
                100,
                100,
                10,
                BASE + timedelta(seconds=20),
                BASE + timedelta(seconds=30)
            )
        )

    def test_23_invalid_gap(self):

        for value in (
            0, -1, float("nan"), float("inf")
        ):

            with self.subTest(value=value):

                with self.assertRaises(ValueError):

                    EnergyIntegrator(value)

    def test_24_additive_intervals(self):

        whole = self.segment(
            3600, -1800, 30
        )

        first = self.segment(
            3600,
            -1800,
            30,
            BASE,
            BASE + timedelta(seconds=13)
        )

        second = self.segment(
            3600,
            -1800,
            30,
            BASE + timedelta(seconds=13),
            BASE + timedelta(seconds=30)
        )

        self.assertAlmostEqual(
            whole.positive_kwh,
            first.positive_kwh
            + second.positive_kwh
        )

        self.assertAlmostEqual(
            whole.negative_kwh,
            first.negative_kwh
            + second.negative_kwh
        )

    def test_25_timezone_conversion(self):

        kyiv = ZoneInfo("Europe/Kyiv")

        result = self.engine.integrate(
            BASE.astimezone(kyiv),
            BASE + timedelta(seconds=10),
            3600,
            3600
        )

        self.assertAlmostEqual(
            result.positive_kwh, 0.01
        )


# ==========================================
# DATA QUALITY TESTS
# ==========================================


class QualityTests(unittest.TestCase):

    def test_26_complete(self):

        result = energy_quality.calculate(
            300, 300
        )

        self.assertEqual(
            result.status, "complete"
        )

        self.assertEqual(
            result.coverage_percent, 100
        )

    def test_27_partial(self):

        result = energy_quality.calculate(
            300, 210
        )

        self.assertEqual(
            result.status, "partial"
        )

        self.assertEqual(
            result.coverage_percent, 70
        )

        self.assertEqual(
            result.missing_seconds, 90
        )

    def test_28_missing(self):

        result = energy_quality.calculate(
            300, 0
        )

        self.assertEqual(
            result.status, "missing"
        )

        self.assertFalse(result.has_data)

    def test_29_future_period(self):

        result = energy_quality.calculate(
            0, 0
        )

        self.assertEqual(
            result.status, "not_applicable"
        )

        self.assertIsNone(
            result.coverage_percent
        )

    def test_30_real_zero(self):

        result = energy_quality.build_metric(
            0, 300, 300
        )

        self.assertEqual(
            result["value_kwh"], 0
        )

    def test_31_missing_not_zero(self):

        result = energy_quality.build_metric(
            0, 300, 0
        )

        self.assertIsNone(
            result["value_kwh"]
        )

    def test_32_negative_energy(self):

        result = energy_quality.build_metric(
            -0.5, 300, 300
        )

        self.assertEqual(
            result["value_kwh"], -0.5
        )

    def test_33_excess_coverage(self):

        with self.assertRaises(ValueError):

            energy_quality.calculate(
                300, 301
            )

    def test_34_negative_duration(self):

        with self.assertRaises(ValueError):

            energy_quality.calculate(
                -1, 0
            )

    def test_35_invalid_samples(self):

        for value in (-1, True, 1.5):

            with self.subTest(value=value):

                with self.assertRaises(ValueError):

                    energy_quality.calculate(
                        300, 300, value
                    )

    def test_36_invalid_duration(self):

        for value in (
            None,
            True,
            float("nan"),
            float("inf")
        ):

            with self.subTest(value=value):

                with self.assertRaises(ValueError):

                    energy_quality.calculate(
                        value, 0
                    )

    def test_37_energy_without_coverage(self):

        with self.assertRaises(ValueError):

            energy_quality.build_metric(
                1, 300, 0
            )

    def test_38_missing_energy_with_coverage(self):

        with self.assertRaises(ValueError):

            energy_quality.build_metric(
                None, 300, 300
            )

    def test_39_merge_quality(self):

        first = energy_quality.calculate(
            300, 300, 30
        )

        second = energy_quality.calculate(
            300, 0, 0
        )

        result = energy_quality.merge_quality(
            [first, second]
        )

        self.assertEqual(
            result.coverage_percent, 50
        )

        self.assertEqual(result.samples, 30)

    def test_40_merge_energy(self):

        first = energy_quality.calculate(
            300, 300
        )

        second = energy_quality.calculate(
            300, 0
        )

        value, quality = (
            energy_quality.merge_energy([
                (0.5, first),
                (None, second)
            ])
        )

        self.assertEqual(value, 0.5)

        self.assertEqual(
            quality.coverage_percent, 50
        )

    def test_41_merge_all_missing(self):

        quality = energy_quality.calculate(
            300, 0
        )

        value, result = (
            energy_quality.merge_energy([
                (None, quality),
                (None, quality)
            ])
        )

        self.assertIsNone(value)

        self.assertEqual(
            result.status, "missing"
        )

    def test_42_no_extrapolation(self):

        result = energy_quality.build_metric(
            0.2, 300, 150
        )

        self.assertEqual(
            result["value_kwh"], 0.2
        )

    def test_43_nonfinite_energy(self):

        with self.assertRaises(ValueError):

            energy_quality.build_metric(
                float("inf"), 300, 300
            )

    def test_44_empty_merge(self):

        result = energy_quality.merge_quality(
            []
        )

        self.assertEqual(
            result.status, "not_applicable"
        )

    def test_45_serialization(self):

        result = energy_quality.calculate(
            300, 150, 15
        ).to_dict()

        self.assertEqual(
            result["coverage_percent"], 50
        )

        self.assertTrue(result["has_data"])
        self.assertFalse(result["is_complete"])


# ==========================================
# SYSTEM BALANCE TESTS
# ==========================================


class BalanceTests(unittest.TestCase):

    def setUp(self):

        self.values = {
            "solar_kwh": 5.2,
            "grid_import_kwh": 2.4,
            "grid_export_kwh": 0.0,
            "load_kwh": 6.7,
            "battery_charge_kwh": 1.5,
            "battery_discharge_kwh": 0.9
        }

        self.quality = (
            energy_quality.calculate(
                3600, 3600
            )
        )

    def calculate(self):

        return energy_balance.calculate(
            self.values,
            self.quality
        )

    def test_46_total_input(self):

        self.assertAlmostEqual(
            self.calculate()["total_input_kwh"],
            8.5
        )

    def test_47_total_output(self):

        self.assertAlmostEqual(
            self.calculate()["total_output_kwh"],
            8.2
        )

    def test_48_system_residual(self):

        self.assertAlmostEqual(
            self.calculate()["system_residual_kwh"],
            0.3
        )

    def test_49_battery_delta(self):

        self.assertAlmostEqual(
            self.calculate()["battery_delta_kwh"],
            0.6
        )

    def test_50_discharge_sign(self):

        self.assertEqual(
            self.calculate()["battery_discharge_kwh"],
            -0.9
        )

    def test_51_charge_sign(self):

        self.assertEqual(
            self.calculate()["battery_charge_kwh"],
            1.5
        )

    def test_52_grid_export(self):

        self.values["grid_export_kwh"] = 1.0

        result = self.calculate()

        self.assertEqual(
            result["grid_export_kwh"], -1.0
        )

        self.assertAlmostEqual(
            result["grid_delta_kwh"], 1.4
        )

        self.assertAlmostEqual(
            result["system_residual_kwh"], -0.7
        )

    def test_53_external_input(self):

        self.assertAlmostEqual(
            self.calculate()["external_input_kwh"],
            7.6
        )

    def test_54_external_output(self):

        self.assertAlmostEqual(
            self.calculate()["external_output_kwh"],
            6.7
        )

    def test_55_missing_flow(self):

        self.values["solar_kwh"] = None

        result = self.calculate()

        self.assertIsNone(
            result["system_residual_kwh"]
        )

        self.assertFalse(
            result["system_balance_available"]
        )

    def test_56_missing_common_quality(self):

        result = energy_balance.calculate(
            self.values
        )

        self.assertIsNone(
            result["system_residual_kwh"]
        )

    def test_57_partial_common_quality(self):

        quality = energy_quality.calculate(
            3600, 1800
        )

        result = energy_balance.calculate(
            self.values, quality
        )

        self.assertTrue(
            result["system_balance_available"]
        )

        self.assertFalse(
            result["system_balance_complete"]
        )

    def test_58_negative_magnitude(self):

        self.values["battery_discharge_kwh"] = -1

        with self.assertRaises(ValueError):

            self.calculate()

    def test_59_zero_balance(self):

        values = {
            field: 0.0
            for field in self.values
        }

        result = energy_balance.calculate(
            values, self.quality
        )

        self.assertEqual(
            result["system_residual_kwh"], 0
        )

        self.assertTrue(
            result["system_balance_complete"]
        )

    def test_60_day_night_total(self):

        result = energy_balance.calculate_periods(
            self.values,
            self.values,
            self.quality,
            self.quality
        )

        self.assertAlmostEqual(
            result["total"]["system_residual_kwh"],
            0.6
        )

        self.assertAlmostEqual(
            result["total"]["battery_delta_kwh"],
            1.2
        )

    def test_61_missing_night(self):

        missing = {
            field: None
            for field in self.values
        }

        result = energy_balance.calculate_periods(
            self.values,
            missing,
            self.quality,
            energy_quality.calculate(
                3600, 0
            )
        )

        self.assertIsNone(
            result["night"]["system_residual_kwh"]
        )

        self.assertAlmostEqual(
            result["total"]["system_residual_kwh"],
            0.3
        )

        self.assertEqual(
            result["total"]["quality"][
                "coverage_percent"
            ],
            50
        )

    def test_62_no_common_coverage(self):

        result = energy_balance.calculate(
            self.values,
            energy_quality.calculate(
                3600, 0
            )
        )

        self.assertFalse(
            result["system_balance_available"]
        )

        self.assertIsNone(
            result["system_residual_kwh"]
        )

    def test_63_battery_only(self):

        values = {
            field: 0.0
            for field in self.values
        }

        values["battery_discharge_kwh"] = 1
        values["load_kwh"] = 1

        result = energy_balance.calculate(
            values, self.quality
        )

        self.assertEqual(
            result["system_residual_kwh"], 0
        )

        self.assertEqual(
            result["battery_delta_kwh"], -1
        )

    def test_64_grid_only(self):

        values = {
            field: 0.0
            for field in self.values
        }

        values["grid_import_kwh"] = 2
        values["load_kwh"] = 2

        result = energy_balance.calculate(
            values, self.quality
        )

        self.assertEqual(
            result["system_residual_kwh"], 0
        )

    def test_65_solar_charging(self):

        values = {
            field: 0.0
            for field in self.values
        }

        values["solar_kwh"] = 3
        values["load_kwh"] = 2
        values["battery_charge_kwh"] = 1

        result = energy_balance.calculate(
            values, self.quality
        )

        self.assertEqual(
            result["system_residual_kwh"], 0
        )


# ==========================================
# HISTORY AND AGGREGATION TESTS
# ==========================================


class HistoryTests(unittest.TestCase):

    def setUp(self):

        with patch.dict(
            "os.environ",
            {
                "TIMEZONE": "Europe/Kyiv",
                "DAY_START": "7",
                "NIGHT_START": "23",
                "MAX_SAMPLE_GAP": "30"
            }
        ):

            self.history = EnergyHistory()

    @staticmethod
    def row(
        timestamp,
        solar=1000,
        load=800,
        grid=0,
        battery=200
    ):

        return {
            "measured_at": timestamp,
            "solar_power": solar,
            "load_power": load,
            "grid_power": grid,
            "battery_power": battery
        }

    def accumulator(
        self,
        first=None,
        second=None
    ):

        accumulator = EnergyAccumulator()

        accumulator.expected_seconds = 10

        first = (
            first
            if first is not None
            else self.row(BASE)
        )

        second = (
            second
            if second is not None
            else self.row(
                BASE + timedelta(seconds=10)
            )
        )

        self.history.integrate_segment(
            first,
            second,
            BASE,
            BASE + timedelta(seconds=10),
            accumulator
        )

        return accumulator

    def test_66_normal_day(self):

        boundaries = self.history.daily_boundaries(
            date(2026, 12, 4)
        )

        self.assertEqual(
            len(boundaries) - 1, 288
        )

    def test_67_spring_dst(self):

        boundaries = self.history.daily_boundaries(
            date(2026, 3, 29)
        )

        self.assertEqual(
            len(boundaries) - 1, 276
        )

    def test_68_autumn_dst(self):

        boundaries = self.history.daily_boundaries(
            date(2026, 10, 25)
        )

        self.assertEqual(
            len(boundaries) - 1, 300
        )

    def test_69_month_31_days(self):

        self.assertEqual(
            len(
                self.history.monthly_boundaries(
                    2026, 12
                )
            ) - 1,
            31
        )

    def test_70_month_30_days(self):

        self.assertEqual(
            len(
                self.history.monthly_boundaries(
                    2026, 11
                )
            ) - 1,
            30
        )

    def test_71_february(self):

        self.assertEqual(
            len(
                self.history.monthly_boundaries(
                    2026, 2
                )
            ) - 1,
            28
        )

    def test_72_leap_year(self):

        self.assertEqual(
            len(
                self.history.monthly_boundaries(
                    2028, 2
                )
            ) - 1,
            29
        )

    def test_73_day_night_duration(self):

        start = self.history.local_midnight(
            date(2026, 12, 4)
        )

        end = start + timedelta(days=1)

        durations = {
            "day": 0,
            "night": 0
        }

        for a, b, period in (
            self.history.split_day_night(
                start, end
            )
        ):

            durations[period] += (
                b - a
            ).total_seconds()

        self.assertEqual(
            durations["day"], 57600
        )

        self.assertEqual(
            durations["night"], 28800
        )

    def test_74_morning_boundary(self):

        start = datetime(
            2026, 12, 4, 4, 59, 55,
            tzinfo=UTC
        )

        segments = list(
            self.history.split_day_night(
                start,
                start + timedelta(seconds=10)
            )
        )

        self.assertEqual(len(segments), 2)
        self.assertEqual(segments[0][2], "night")
        self.assertEqual(segments[1][2], "day")

        self.assertEqual(
            (
                segments[0][1]
                - segments[0][0]
            ).total_seconds(),
            5
        )

    def test_75_evening_boundary(self):

        start = datetime(
            2026, 12, 4, 20, 59, 55,
            tzinfo=UTC
        )

        segments = list(
            self.history.split_day_night(
                start,
                start + timedelta(seconds=10)
            )
        )

        self.assertEqual(segments[0][2], "day")
        self.assertEqual(segments[1][2], "night")

    def test_76_future_bucket(self):

        boundaries = [
            BASE,
            BASE + timedelta(minutes=5)
        ]

        buckets = self.history.create_buckets(
            boundaries,
            BASE - timedelta(seconds=1)
        )

        result = buckets[0]["day"].result()

        self.assertEqual(
            result["quality"]["status"],
            "not_applicable"
        )

    def test_77_current_bucket(self):

        boundaries = [
            BASE,
            BASE + timedelta(minutes=5)
        ]

        buckets = self.history.create_buckets(
            boundaries,
            BASE + timedelta(seconds=100)
        )

        self.assertEqual(
            buckets[0]["day"].expected_seconds,
            100
        )

    def test_78_solar_energy(self):

        result = self.accumulator().result()

        self.assertAlmostEqual(
            result["metrics"]["solar_kwh"][
                "value_kwh"
            ],
            0.002778,
            places=6
        )

    def test_79_complete_system_balance(self):

        result = self.accumulator().result()

        self.assertAlmostEqual(
            result["balance"][
                "system_residual_kwh"
            ],
            0,
            places=6
        )

        self.assertTrue(
            result["balance"][
                "system_balance_complete"
            ]
        )

    def test_80_independent_metric_coverage(self):

        accumulator = self.accumulator(
            first=self.row(BASE, solar=None)
        )

        result = accumulator.result()

        self.assertIsNone(
            result["metrics"]["solar_kwh"][
                "value_kwh"
            ]
        )

        self.assertEqual(
            result["metrics"]["load_kwh"][
                "quality"
            ]["coverage_percent"],
            100
        )

    def test_81_common_coverage_missing(self):

        accumulator = self.accumulator(
            first=self.row(BASE, solar=None)
        )

        result = accumulator.result()

        self.assertIsNone(
            result["balance"][
                "system_residual_kwh"
            ]
        )

    def test_82_grid_zero_is_real_zero(self):

        result = self.accumulator().result()

        self.assertEqual(
            result["metrics"]["grid_import_kwh"][
                "value_kwh"
            ],
            0
        )

        self.assertEqual(
            result["grid_idle_seconds"], 10
        )

    def test_83_grid_import_duration(self):

        accumulator = self.accumulator(
            first=self.row(BASE, grid=500),
            second=self.row(
                BASE + timedelta(seconds=10),
                grid=500
            )
        )

        result = accumulator.result()

        self.assertEqual(
            result["grid_consumption_seconds"],
            10
        )

        self.assertEqual(
            result["grid_idle_seconds"], 0
        )

    def test_84_grid_crossing(self):

        accumulator = self.accumulator(
            first=self.row(BASE, grid=1000),
            second=self.row(
                BASE + timedelta(seconds=10),
                grid=-1000
            )
        )

        result = accumulator.result()

        self.assertEqual(
            result["grid_consumption_seconds"],
            5
        )

        self.assertEqual(
            result["grid_idle_seconds"], 5
        )

        self.assertLess(
            result["metrics"]["grid_export_kwh"][
                "value_kwh"
            ],
            0
        )

    def test_85_battery_crossing(self):

        accumulator = self.accumulator(
            first=self.row(BASE, battery=1000),
            second=self.row(
                BASE + timedelta(seconds=10),
                battery=-1000
            )
        )

        result = accumulator.result()

        self.assertGreater(
            result["metrics"]["battery_charge_kwh"][
                "value_kwh"
            ],
            0
        )

        self.assertLess(
            result["metrics"]["battery_discharge_kwh"][
                "value_kwh"
            ],
            0
        )

        self.assertAlmostEqual(
            result["balance"]["battery_delta_kwh"],
            0
        )

    def test_86_negative_solar_invalid(self):

        result = self.accumulator(
            first=self.row(BASE, solar=-100)
        ).result()

        self.assertIsNone(
            result["metrics"]["solar_kwh"][
                "value_kwh"
            ]
        )

    def test_87_empty_accumulator(self):

        accumulator = EnergyAccumulator()

        accumulator.expected_seconds = 300

        result = accumulator.result()

        for metric in result["metrics"].values():

            self.assertIsNone(
                metric["value_kwh"]
            )

    def test_88_merge_accumulators(self):

        first = self.accumulator()

        second = self.accumulator()

        first.merge(second)

        result = first.result()

        self.assertEqual(
            result["quality"]["covered_seconds"],
            20
        )

        self.assertAlmostEqual(
            result["metrics"]["solar_kwh"][
                "value_kwh"
            ],
            0.005556,
            places=6
        )

    def test_89_partial_aggregation(self):

        first = self.accumulator()

        second = EnergyAccumulator()

        second.expected_seconds = 10

        first.merge(second)

        result = first.result()

        self.assertEqual(
            result["quality"]["coverage_percent"],
            50
        )

        self.assertAlmostEqual(
            result["metrics"]["solar_kwh"][
                "value_kwh"
            ],
            0.002778,
            places=6
        )

    def test_90_bucket_boundary(self):

        boundary = BASE + timedelta(minutes=5)

        boundaries = [
            BASE,
            boundary,
            boundary + timedelta(minutes=5)
        ]

        buckets = self.history.create_buckets(
            boundaries,
            boundaries[-1]
        )

        self.history.process_interval(
            self.row(
                boundary - timedelta(seconds=5)
            ),
            self.row(
                boundary + timedelta(seconds=5)
            ),
            buckets,
            0,
            boundaries[0],
            boundaries[-1]
        )

        self.assertEqual(
            buckets[0]["day"].common_coverage,
            5
        )

        self.assertEqual(
            buckets[1]["day"].common_coverage,
            5
        )

        self.assertAlmostEqual(
            buckets[0]["day"].values["solar_kwh"]
            + buckets[1]["day"].values["solar_kwh"],
            1000 * 10 / 3600000
        )

    def test_91_gap_not_filled(self):

        boundaries = [
            BASE,
            BASE + timedelta(minutes=5)
        ]

        buckets = self.history.create_buckets(
            boundaries,
            boundaries[-1]
        )

        self.history.process_interval(
            self.row(BASE),
            self.row(
                BASE + timedelta(seconds=60)
            ),
            buckets,
            0,
            boundaries[0],
            boundaries[-1]
        )

        self.assertEqual(
            buckets[0]["day"].common_coverage,
            0
        )

    def test_92_duplicate_not_counted(self):

        boundaries = [
            BASE,
            BASE + timedelta(minutes=5)
        ]

        buckets = self.history.create_buckets(
            boundaries,
            boundaries[-1]
        )

        self.history.process_interval(
            self.row(BASE),
            self.row(BASE),
            buckets,
            0,
            boundaries[0],
            boundaries[-1]
        )

        self.assertEqual(
            buckets[0]["day"].common_coverage,
            0
        )

    def test_93_day_night_total(self):

        day = self.accumulator()

        night = self.accumulator()

        result = self.history.period_result(
            day, night
        )

        self.assertEqual(
            result["total"]["quality"][
                "covered_seconds"
            ],
            20
        )

        self.assertAlmostEqual(
            result["total"]["balance"][
                "system_residual_kwh"
            ],
            0
        )

    def test_94_common_values_not_mixed(self):

        first = self.accumulator()

        second = self.accumulator(
            first=self.row(BASE, solar=None)
        )

        first.merge(second)

        result = first.result()

        self.assertEqual(
            result["quality"]["coverage_percent"],
            50
        )

        self.assertAlmostEqual(
            result["metrics"]["load_kwh"][
                "value_kwh"
            ],
            0.004444,
            places=6
        )

        self.assertAlmostEqual(
            result["balance"]["load_kwh"],
            0.002222,
            places=6
        )

    def test_95_month_boundary(self):

        boundaries = (
            self.history.monthly_boundaries(
                2026, 12
            )
        )

        self.assertEqual(
            boundaries[-1].astimezone(
                self.history.tz
            ).date(),
            date(2027, 1, 1)
        )

    def test_96_missing_grid_duration(self):

        result = self.accumulator(
            first=self.row(BASE, grid=None)
        ).result()

        self.assertIsNone(
            result["grid_consumption_seconds"]
        )

        self.assertIsNone(
            result["grid_idle_seconds"]
        )

    def test_97_spring_day_duration(self):

        boundaries = self.history.daily_boundaries(
            date(2026, 3, 29)
        )

        self.assertEqual(
            (
                boundaries[-1]
                - boundaries[0]
            ).total_seconds(),
            23 * 3600
        )

    def test_98_autumn_day_duration(self):

        boundaries = self.history.daily_boundaries(
            date(2026, 10, 25)
        )

        self.assertEqual(
            (
                boundaries[-1]
                - boundaries[0]
            ).total_seconds(),
            25 * 3600
        )

    def test_99_full_day_conservation(self):

        boundaries = self.history.daily_boundaries(
            date(2026, 12, 4)
        )

        buckets = self.history.create_buckets(
            boundaries,
            boundaries[-1]
        )

        index = 0

        current = boundaries[0]

        previous = self.row(
            current,
            solar=1000,
            load=800,
            grid=0,
            battery=200
        )

        while current < boundaries[-1]:

            current += timedelta(seconds=10)

            row = self.row(
                current,
                solar=1000,
                load=800,
                grid=0,
                battery=200
            )

            index = self.history.process_interval(
                previous,
                row,
                buckets,
                index,
                boundaries[0],
                boundaries[-1]
            )

            previous = row

        day = EnergyAccumulator()
        night = EnergyAccumulator()

        for bucket in buckets:

            day.merge(bucket["day"])
            night.merge(bucket["night"])

        result = self.history.period_result(
            day, night
        )

        total = result["total"]

        self.assertAlmostEqual(
            total["metrics"]["solar_kwh"][
                "value_kwh"
            ],
            24
        )

        self.assertAlmostEqual(
            total["metrics"]["load_kwh"][
                "value_kwh"
            ],
            19.2
        )

        self.assertAlmostEqual(
            total["metrics"]["battery_charge_kwh"][
                "value_kwh"
            ],
            4.8
        )

        self.assertAlmostEqual(
            total["balance"]["system_residual_kwh"],
            0
        )

        self.assertEqual(
            total["quality"]["coverage_percent"],
            100
        )

        self.assertAlmostEqual(
            result["day"]["metrics"]["solar_kwh"][
                "value_kwh"
            ],
            16
        )

        self.assertAlmostEqual(
            result["night"]["metrics"]["solar_kwh"][
                "value_kwh"
            ],
            8
        )

    def test_100_no_database_required(self):

        self.assertTrue(
            self.history.get_capabilities()[
                "database_read_only"
            ]
        )

        self.assertFalse(
            self.history.get_capabilities()[
                "missing_data_as_zero"
            ]
        )

        self.assertFalse(
            self.history.get_capabilities()[
                "automatic_gap_filling"
            ]
        )


# ==========================================
# TEST RUNNER
# ==========================================


def run_energy_tests():

    loader = unittest.TestLoader()

    suite = unittest.TestSuite()

    classes = (
        IntegrationTests,
        QualityTests,
        BalanceTests,
        HistoryTests
    )

    for test_class in classes:

        suite.addTests(
            loader.loadTestsFromTestCase(
                test_class
            )
        )

    expected = suite.countTestCases()

    print("\n" + "=" * 55)

    print("ENERGY CORE TESTS")

    print("EXPECTED TESTS:", expected)

    print("=" * 55)

    runner = unittest.TextTestRunner(
        verbosity=2
    )

    result = runner.run(suite)

    passed = (
        result.testsRun
        - len(result.failures)
        - len(result.errors)
        - len(result.skipped)
        - len(result.expectedFailures)
        - len(result.unexpectedSuccesses)
    )

    successful = (
        result.wasSuccessful()
        and result.testsRun == 100
        and passed == 100
    )

    print("\n" + "=" * 55)

    print("ENERGY TEST SUMMARY")

    print("EXPECTED:", 100)
    print("EXECUTED:", result.testsRun)
    print("PASSED:", passed)
    print("FAILED:", len(result.failures))
    print("ERRORS:", len(result.errors))
    print("SKIPPED:", len(result.skipped))

    print(
        "RESULT:",
        "SUCCESS" if successful else "FAILED"
    )

    print("=" * 55)

    return successful


if __name__ == "__main__":

    raise SystemExit(
        0 if run_energy_tests() else 1
    )
