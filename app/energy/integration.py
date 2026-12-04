import math

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional


@dataclass(frozen=True)
class EnergySegment:

    start: datetime
    end: datetime

    positive_kwh: float
    negative_kwh: float

    covered_seconds: float

    @property
    def net_kwh(self):

        return (
            self.positive_kwh
            - self.negative_kwh
        )


class EnergyIntegrator:

    integration_version = "1.0.0"

    def __init__(self, max_gap=30):

        self.max_gap = float(max_gap)

        if (
            not math.isfinite(self.max_gap)
            or self.max_gap <= 0
        ):
            raise ValueError("Invalid maximum gap")

    @staticmethod
    def normalize_timestamp(value):

        if not isinstance(value, datetime):
            raise ValueError("Invalid timestamp")

        if (
            value.tzinfo is None
            or value.utcoffset() is None
        ):
            raise ValueError("Timezone required")

        return value.astimezone(timezone.utc)

    @staticmethod
    def normalize_power(value):

        if value is None:
            return None

        if isinstance(value, bool):
            return None

        try:
            result = float(value)

        except (
            TypeError,
            ValueError,
            OverflowError
        ):
            return None

        if not math.isfinite(result):
            return None

        return result

    @staticmethod
    def interpolate(
        first_power,
        second_power,
        fraction
    ):

        return (
            first_power
            + (second_power - first_power)
            * fraction
        )

    @staticmethod
    def split_energy(
        first_power,
        second_power,
        seconds
    ):

        if seconds <= 0:
            return 0.0, 0.0

        divisor = 3600000.0

        if first_power >= 0 and second_power >= 0:

            positive = (
                (first_power + second_power)
                * seconds
                / 2
                / divisor
            )

            return positive, 0.0

        if first_power <= 0 and second_power <= 0:

            negative = (
                -(first_power + second_power)
                * seconds
                / 2
                / divisor
            )

            return 0.0, negative

        fraction = (
            abs(first_power)
            / (
                abs(first_power)
                + abs(second_power)
            )
        )

        first_seconds = seconds * fraction

        second_seconds = (
            seconds - first_seconds
        )

        first_energy = (
            abs(first_power)
            * first_seconds
            / 2
            / divisor
        )

        second_energy = (
            abs(second_power)
            * second_seconds
            / 2
            / divisor
        )

        if first_power > 0:
            return first_energy, second_energy

        return second_energy, first_energy

    def integrate(
        self,
        first_timestamp,
        second_timestamp,
        first_power,
        second_power,
        start=None,
        end=None
    ) -> Optional[EnergySegment]:

        t1 = self.normalize_timestamp(
            first_timestamp
        )

        t2 = self.normalize_timestamp(
            second_timestamp
        )

        period_start = (
            self.normalize_timestamp(start)
            if start is not None
            else t1
        )

        period_end = (
            self.normalize_timestamp(end)
            if end is not None
            else t2
        )

        duration = (
            t2 - t1
        ).total_seconds()

        if duration <= 0:
            return None

        if duration > self.max_gap:
            return None

        if period_end <= period_start:
            return None

        p1 = self.normalize_power(
            first_power
        )

        p2 = self.normalize_power(
            second_power
        )

        if p1 is None or p2 is None:
            return None

        left = max(t1, period_start)

        right = min(t2, period_end)

        if right <= left:
            return None

        seconds = (
            right - left
        ).total_seconds()

        fraction_a = (
            (left - t1).total_seconds()
            / duration
        )

        fraction_b = (
            (right - t1).total_seconds()
            / duration
        )

        power_a = self.interpolate(
            p1,
            p2,
            fraction_a
        )

        power_b = self.interpolate(
            p1,
            p2,
            fraction_b
        )

        positive, negative = (
            self.split_energy(
                power_a,
                power_b,
                seconds
            )
        )

        if not all(
            math.isfinite(value)
            for value in (
                positive,
                negative
            )
        ):
            return None

        return EnergySegment(
            start=left,
            end=right,
            positive_kwh=positive,
            negative_kwh=negative,
            covered_seconds=seconds
        )

    def get_capabilities(self):

        return {
            "signed_power": True,
            "positive_energy": True,
            "negative_energy": True,
            "net_energy": True,
            "zero_crossing": True,
            "interval_clipping": True,
            "gap_detection": True,
            "missing_data_detection": True,
            "timezone_support": True,
            "database_independent": True
        }


energy_integrator = EnergyIntegrator()
