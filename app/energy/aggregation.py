import math

from dataclasses import dataclass
from datetime import datetime, timezone

from app.energy.history import EnergyAccumulator
from app.energy.quality import energy_quality
from app.energy.samples import EnergySamples


# ==========================================
# AGGREGATION ERRORS
# ==========================================


class AggregationError(ValueError):
    pass


class AggregationOverlapError(AggregationError):
    pass


class AggregationCompatibilityError(AggregationError):
    pass


# ==========================================
# AGGREGATE STRUCTURE
# ==========================================


@dataclass(frozen=True)
class EnergyAggregate:

    user_id: str
    device_id: str

    start: datetime
    end: datetime

    resolution: str

    timezone_name: str

    day_start: int
    night_start: int

    max_gap_seconds: float

    day: dict
    night: dict

    schema_version: int = 2


# ==========================================
# ENERGY AGGREGATION ENGINE
# ==========================================


class EnergyAggregation:

    aggregation_version = "1.1.0"

    SCHEMA_VERSION = 2

    RESOLUTIONS = (
        "5_minutes",
        "1_hour",
        "1_day"
    )

    FIELDS = EnergyAccumulator.FIELDS

    # ======================================
    # VALIDATION
    # ======================================

    @staticmethod
    def validate_identifier(value):

        if (
            not isinstance(value, str)
            or not value.strip()
            or len(value) > 255
        ):

            raise AggregationError(
                "Invalid identifier"
            )

        return value

    @staticmethod
    def normalize_timestamp(value):

        if (
            not isinstance(value, datetime)
            or value.tzinfo is None
            or value.utcoffset() is None
        ):

            raise AggregationError(
                "Timezone required"
            )

        return value.astimezone(
            timezone.utc
        )

    @staticmethod
    def validate_number(value):

        if isinstance(value, bool):

            raise AggregationError(
                "Invalid numeric value"
            )

        try:

            value = float(value)

        except (
            TypeError,
            ValueError,
            OverflowError
        ):

            raise AggregationError(
                "Invalid numeric value"
            )

        if (
            not math.isfinite(value)
            or value < 0
        ):

            raise AggregationError(
                "Invalid numeric value"
            )

        return value

    def validate_fields(self, values):

        if (
            not isinstance(values, dict)
            or set(values) != set(self.FIELDS)
        ):

            raise AggregationError(
                "Invalid energy fields"
            )

        return {
            field: self.validate_number(
                values[field]
            )
            for field in self.FIELDS
        }

    # ======================================
    # EXPORT ACCUMULATOR
    # WITHOUT ROUNDING
    # ======================================

    def export_accumulator(self, accumulator):

        if not isinstance(
            accumulator,
            EnergyAccumulator
        ):

            raise AggregationError(
                "Invalid accumulator"
            )

        payload = {
            "values": dict(
                accumulator.values
            ),

            "coverage": dict(
                accumulator.coverage
            ),

            "common_values": dict(
                accumulator.common_values
            ),

            "common_coverage":
                accumulator.common_coverage,

            "expected_seconds":
                accumulator.expected_seconds,

            "samples":
                accumulator.samples,

            "sample_counts":
                accumulator.sample_counts.to_dict(),

            "grid_consumption_seconds":
                accumulator.grid_consumption_seconds,

            "grid_idle_seconds":
                accumulator.grid_idle_seconds
        }

        self.restore_accumulator(payload)

        return payload

    # ======================================
    # RESTORE ACCUMULATOR
    # ======================================

    def restore_accumulator(self, payload):

        if not isinstance(payload, dict):

            raise AggregationError(
                "Invalid aggregate payload"
            )

        required = {
            "values",
            "coverage",
            "common_values",
            "common_coverage",
            "expected_seconds",
            "samples",
            "sample_counts",
            "grid_consumption_seconds",
            "grid_idle_seconds"
        }

        if set(payload) != required:

            raise AggregationError(
                "Invalid aggregate structure"
            )

        accumulator = EnergyAccumulator()

        accumulator.values = (
            self.validate_fields(
                payload["values"]
            )
        )

        accumulator.coverage = (
            self.validate_fields(
                payload["coverage"]
            )
        )

        accumulator.common_values = (
            self.validate_fields(
                payload["common_values"]
            )
        )

        accumulator.expected_seconds = (
            self.validate_number(
                payload["expected_seconds"]
            )
        )

        accumulator.common_coverage = (
            self.validate_number(
                payload["common_coverage"]
            )
        )

        accumulator.samples = (
            energy_quality.validate_samples(
                payload["samples"]
            )
        )

        accumulator.sample_counts = EnergySamples.from_dict(
            payload["sample_counts"]
        )

        accumulator.grid_consumption_seconds = (
            self.validate_number(
                payload["grid_consumption_seconds"]
            )
        )

        accumulator.grid_idle_seconds = (
            self.validate_number(
                payload["grid_idle_seconds"]
            )
        )

        self.validate_accumulator(
            accumulator
        )

        return accumulator

    # ======================================
    # VALIDATE ACCUMULATED DATA
    # ======================================

    def validate_accumulator(
        self,
        accumulator
    ):

        accumulator.sample_counts.validate()

        if accumulator.samples != accumulator.sample_counts.total:
            raise AggregationError("Inconsistent total sample count")

        tolerance = 0.000001

        expected = (
            accumulator.expected_seconds
        )

        common = (
            accumulator.common_coverage
        )

        energy_quality.calculate(
            expected,
            common
        )

        for field in self.FIELDS:

            covered = (
                accumulator.coverage[field]
            )

            value = (
                accumulator.values[field]
            )

            common_value = (
                accumulator.common_values[field]
            )

            quality = energy_quality.calculate(
                expected,
                covered
            )

            energy_quality.energy_value(
                value,
                quality
            )

            if common > covered + tolerance:

                raise AggregationError(
                    "Invalid common coverage"
                )

            if common_value > value + tolerance:

                raise AggregationError(
                    "Invalid common energy"
                )

            if common == 0 and common_value != 0:

                raise AggregationError(
                    "Common energy without coverage"
                )

        grid_coverage = (
            accumulator.coverage[
                "grid_import_kwh"
            ]
        )

        export_coverage = (
            accumulator.coverage[
                "grid_export_kwh"
            ]
        )

        if not math.isclose(
            grid_coverage,
            export_coverage,
            rel_tol=0,
            abs_tol=tolerance
        ):

            raise AggregationError(
                "Inconsistent grid coverage"
            )

        charge_coverage = (
            accumulator.coverage[
                "battery_charge_kwh"
            ]
        )

        discharge_coverage = (
            accumulator.coverage[
                "battery_discharge_kwh"
            ]
        )

        if not math.isclose(
            charge_coverage,
            discharge_coverage,
            rel_tol=0,
            abs_tol=tolerance
        ):

            raise AggregationError(
                "Inconsistent battery coverage"
            )

        grid_duration = (
            accumulator.grid_consumption_seconds
            + accumulator.grid_idle_seconds
        )

        if not math.isclose(
            grid_duration,
            grid_coverage,
            rel_tol=0,
            abs_tol=tolerance
        ):

            raise AggregationError(
                "Invalid grid duration"
            )

    # ======================================
    # CREATE AGGREGATE
    # ======================================

    def create(
        self,
        user_id,
        device_id,
        start,
        end,
        resolution,
        day,
        night,
        timezone_name="Europe/Kyiv",
        day_start=7,
        night_start=23,
        max_gap_seconds=30
    ):

        aggregate = EnergyAggregate(
            user_id=user_id,
            device_id=device_id,

            start=self.normalize_timestamp(
                start
            ),

            end=self.normalize_timestamp(
                end
            ),

            resolution=resolution,

            timezone_name=timezone_name,

            day_start=day_start,
            night_start=night_start,

            max_gap_seconds=self.validate_number(
                max_gap_seconds
            ),

            day=self.export_accumulator(day),

            night=self.export_accumulator(night),

            schema_version=self.SCHEMA_VERSION
        )

        self.validate_aggregate(aggregate)

        return aggregate

    # ======================================
    # VALIDATE AGGREGATE
    # ======================================

    def validate_aggregate(self, aggregate):

        from zoneinfo import ZoneInfo

        if not isinstance(
            aggregate,
            EnergyAggregate
        ):

            raise AggregationError(
                "Invalid aggregate"
            )

        self.validate_identifier(
            aggregate.user_id
        )

        self.validate_identifier(
            aggregate.device_id
        )

        if (
            aggregate.schema_version
            != self.SCHEMA_VERSION
        ):

            raise AggregationCompatibilityError(
                "Unsupported schema version"
            )

        if (
            aggregate.resolution
            not in self.RESOLUTIONS
        ):

            raise AggregationError(
                "Unsupported resolution"
            )

        tz = ZoneInfo(
            aggregate.timezone_name
        )

        start = self.normalize_timestamp(
            aggregate.start
        )

        end = self.normalize_timestamp(
            aggregate.end
        )

        if end <= start:

            raise AggregationError(
                "Invalid aggregate period"
            )

        duration = (
            end - start
        ).total_seconds()

        local_start = start.astimezone(tz)
        local_end = end.astimezone(tz)

        if aggregate.resolution == "5_minutes":

            if (
                duration != 300
                or local_start.minute % 5 != 0
                or local_start.second != 0
                or local_start.microsecond != 0
            ):

                raise AggregationError(
                    "Invalid five-minute boundaries"
                )

        elif aggregate.resolution == "1_hour":

            if (
                duration != 3600
                or local_start.minute != 0
                or local_start.second != 0
                or local_start.microsecond != 0
            ):

                raise AggregationError(
                    "Invalid hourly boundaries"
                )

        elif aggregate.resolution == "1_day":

            if (
                local_start.hour != 0
                or local_start.minute != 0
                or local_start.second != 0
                or local_start.microsecond != 0
                or local_end.hour != 0
                or local_end.minute != 0
                or local_end.second != 0
                or local_end.microsecond != 0
                or (
                    local_end.date()
                    - local_start.date()
                ).days != 1
            ):

                raise AggregationError(
                    "Invalid daily boundaries"
                )

        if (
            type(aggregate.day_start) is not int
            or type(aggregate.night_start) is not int
            or not 0 <= aggregate.day_start <= 23
            or not 0 <= aggregate.night_start <= 23
            or aggregate.day_start
            == aggregate.night_start
        ):

            raise AggregationError(
                "Invalid day/night settings"
            )

        if self.validate_number(
            aggregate.max_gap_seconds
        ) <= 0:

            raise AggregationError(
                "Invalid maximum gap"
            )

        day = self.restore_accumulator(
            aggregate.day
        )

        night = self.restore_accumulator(
            aggregate.night
        )

        expected = (
            day.expected_seconds
            + night.expected_seconds
        )

        if expected > duration + 0.000001:

            raise AggregationError(
                "Expected duration exceeds period"
            )

        return True

    # ======================================
    # COMPATIBILITY CHECK
    # ======================================

    def compatibility_key(self, aggregate):

        return (
            aggregate.user_id,
            aggregate.device_id,
            aggregate.schema_version,
            aggregate.timezone_name,
            aggregate.day_start,
            aggregate.night_start,
            aggregate.max_gap_seconds
        )

    # ======================================
    # MERGE NON-OVERLAPPING AGGREGATES
    # ======================================

    def merge(
        self,
        aggregates,
        start,
        end,
        resolution
    ):

        start = self.normalize_timestamp(
            start
        )

        end = self.normalize_timestamp(
            end
        )

        items = list(aggregates)

        if not items:

            raise AggregationError(
                "No aggregates to merge"
            )

        for item in items:

            self.validate_aggregate(item)

        items.sort(
            key=lambda item:
                self.normalize_timestamp(
                    item.start
                )
        )

        first = items[0]

        compatibility = (
            self.compatibility_key(first)
        )

        day = EnergyAccumulator()
        night = EnergyAccumulator()

        previous_end = start

        for item in items:

            if (
                self.compatibility_key(item)
                != compatibility
            ):

                raise AggregationCompatibilityError(
                    "Incompatible aggregates"
                )

            item_start = (
                self.normalize_timestamp(
                    item.start
                )
            )

            item_end = (
                self.normalize_timestamp(
                    item.end
                )
            )

            if (
                item_start < start
                or item_end > end
            ):

                raise AggregationError(
                    "Aggregate outside target period"
                )

            if item_start < previous_end:

                raise AggregationOverlapError(
                    "Overlapping aggregates"
                )

            if item_start != previous_end:

                raise AggregationError(
                    "Missing aggregate interval"
                )

            item_day = (
                self.restore_accumulator(
                    item.day
                )
            )

            item_night = (
                self.restore_accumulator(
                    item.night
                )
            )

            item_duration = (
                item_end - item_start
            ).total_seconds()

            item_expected = (
                item_day.expected_seconds
                + item_night.expected_seconds
            )

            if not math.isclose(
                item_duration,
                item_expected,
                rel_tol=0,
                abs_tol=0.000001
            ):

                raise AggregationError(
                    "Unfinished aggregate interval"
                )

            day.merge(item_day)

            night.merge(item_night)

            previous_end = item_end

        if previous_end != end:

            raise AggregationError(
                "Incomplete target period"
            )

        return self.create(
            user_id=first.user_id,
            device_id=first.device_id,

            start=start,
            end=end,

            resolution=resolution,

            day=day,
            night=night,

            timezone_name=first.timezone_name,

            day_start=first.day_start,

            night_start=first.night_start,

            max_gap_seconds=first.max_gap_seconds
        )

    # ======================================
    # SERIALIZATION FOR STORAGE
    # ======================================

    def to_dict(self, aggregate):

        self.validate_aggregate(aggregate)

        return {
            "schema_version":
                aggregate.schema_version,

            "user_id":
                aggregate.user_id,

            "device_id":
                aggregate.device_id,

            "start":
                self.normalize_timestamp(
                    aggregate.start
                ).isoformat(),

            "end":
                self.normalize_timestamp(
                    aggregate.end
                ).isoformat(),

            "resolution":
                aggregate.resolution,

            "timezone_name":
                aggregate.timezone_name,

            "day_start":
                aggregate.day_start,

            "night_start":
                aggregate.night_start,

            "max_gap_seconds":
                aggregate.max_gap_seconds,

            "day":
                self.export_accumulator(
                    self.restore_accumulator(
                        aggregate.day
                    )
                ),

            "night":
                self.export_accumulator(
                    self.restore_accumulator(
                        aggregate.night
                    )
                )
        }

    def from_dict(self, payload):

        if not isinstance(payload, dict):

            raise AggregationError(
                "Invalid stored aggregate"
            )

        data = dict(payload)

        data["start"] = (
            datetime.fromisoformat(
                data["start"]
            )
        )

        data["end"] = (
            datetime.fromisoformat(
                data["end"]
            )
        )

        aggregate = EnergyAggregate(
            **data
        )

        self.validate_aggregate(
            aggregate
        )

        return aggregate

    # ======================================
    # BUILD STATISTICS RESPONSE
    # ======================================

    def result(self, aggregate):

        self.validate_aggregate(
            aggregate
        )

        day = self.restore_accumulator(
            aggregate.day
        )

        night = self.restore_accumulator(
            aggregate.night
        )

        total = EnergyAccumulator()

        total.merge(day)
        total.merge(night)

        return {
            "day": day.result(),

            "night": night.result(),

            "total": total.result()
        }

    # ======================================
    # CAPABILITIES
    # ======================================

    def get_capabilities(self):

        return {
            "five_minute_aggregates": True,

            "hourly_aggregates": True,

            "daily_aggregates": True,

            "unrounded_energy_storage": True,

            "day_night_separation": True,

            "per_metric_coverage": True,

            "per_metric_sample_counts": True,

            "common_balance_coverage": True,

            "overlap_detection": True,

            "missing_interval_detection": True,

            "unfinished_interval_detection": True,

            "user_device_identifiers": True,

            "configuration_compatibility": True,

            "automatic_gap_filling": False,

            "missing_data_as_zero": False,

            "database_writes": False,

            "automatic_deletion": False
        }

    def get_info(self):

        return {
            "version":
                self.aggregation_version,

            "schema_version":
                self.SCHEMA_VERSION,

            "resolutions":
                list(self.RESOLUTIONS),

            "capabilities":
                self.get_capabilities()
        }


# ==========================================
# GLOBAL AGGREGATION ENGINE
# ==========================================


energy_aggregation = EnergyAggregation()
