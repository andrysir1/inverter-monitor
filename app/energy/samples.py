import math


class EnergySamples:

    version = "1.0.0"

    FIELDS = (
        "solar_kwh",
        "load_kwh",
        "grid_import_kwh",
        "grid_export_kwh",
        "battery_charge_kwh",
        "battery_discharge_kwh"
    )

    def __init__(self):

        self.total = 0

        self.common = 0

        self.metrics = {
            field: 0
            for field in self.FIELDS
        }

    @staticmethod
    def valid_power(value, unsigned=False):

        if value is None or isinstance(value, bool):
            return False

        try:
            value = float(value)

        except (TypeError, ValueError, OverflowError):
            return False

        if not math.isfinite(value):
            return False

        if unsigned and value < 0:
            return False

        return True

    def add(self, row):

        solar = self.valid_power(
            row["solar_power"],
            unsigned=True
        )

        load = self.valid_power(
            row["load_power"],
            unsigned=True
        )

        grid = self.valid_power(
            row["grid_power"]
        )

        battery = self.valid_power(
            row["battery_power"]
        )

        self.total += 1

        valid = {
            "solar_kwh": solar,
            "load_kwh": load,
            "grid_import_kwh": grid,
            "grid_export_kwh": grid,
            "battery_charge_kwh": battery,
            "battery_discharge_kwh": battery
        }

        for field, available in valid.items():

            if available:
                self.metrics[field] += 1

        if all(valid.values()):
            self.common += 1

    @staticmethod
    def validate_count(value):

        if type(value) is not int or value < 0:
            raise ValueError(
                "Invalid sample count"
            )

        return value

    def validate(self):

        self.validate_count(self.total)
        self.validate_count(self.common)

        if set(self.metrics) != set(self.FIELDS):
            raise ValueError(
                "Invalid sample fields"
            )

        if self.common > self.total:
            raise ValueError(
                "Invalid common sample count"
            )

        for field in self.FIELDS:

            count = self.validate_count(
                self.metrics[field]
            )

            if not self.common <= count <= self.total:
                raise ValueError(
                    "Invalid metric sample count"
                )

        if (
            self.metrics["grid_import_kwh"]
            != self.metrics["grid_export_kwh"]
        ):
            raise ValueError(
                "Inconsistent grid sample counts"
            )

        if (
            self.metrics["battery_charge_kwh"]
            != self.metrics["battery_discharge_kwh"]
        ):
            raise ValueError(
                "Inconsistent battery sample counts"
            )

        return True

    def merge(self, other):

        if not isinstance(other, EnergySamples):
            raise ValueError(
                "Invalid sample accumulator"
            )

        self.validate()
        other.validate()

        self.total += other.total

        self.common += other.common

        for field in self.FIELDS:

            self.metrics[field] += (
                other.metrics[field]
            )

        return self

    def to_dict(self):

        self.validate()

        return {
            "total": self.total,
            "common": self.common,
            "metrics": dict(self.metrics)
        }

    @classmethod
    def from_dict(cls, payload):

        if not isinstance(payload, dict):
            raise ValueError(
                "Invalid sample payload"
            )

        if set(payload) != {
            "total",
            "common",
            "metrics"
        }:
            raise ValueError(
                "Invalid sample structure"
            )

        if not isinstance(payload["metrics"], dict):
            raise ValueError(
                "Invalid metric samples"
            )

        result = cls()

        result.total = payload["total"]

        result.common = payload["common"]

        result.metrics = dict(
            payload["metrics"]
        )

        result.validate()

        return result

    def get_metric_count(self, field):

        if field not in self.FIELDS:
            raise ValueError(
                "Unknown energy metric"
            )

        return self.metrics[field]

    def get_grid_count(self):

        return self.metrics[
            "grid_import_kwh"
        ]

    def get_battery_count(self):

        return self.metrics[
            "battery_charge_kwh"
        ]
