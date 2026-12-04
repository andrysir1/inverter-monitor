import math

from dataclasses import dataclass
from typing import Optional


# ==========================================
# DATA QUALITY RESULT
# ==========================================


@dataclass(frozen=True)
class QualityResult:

    expected_seconds: float
    covered_seconds: float
    missing_seconds: float

    coverage_percent: Optional[float]

    samples: int
    status: str

    @property
    def has_data(self):

        return self.covered_seconds > 0

    @property
    def is_complete(self):

        return self.status == "complete"

    def to_dict(self):

        return {
            "expected_seconds": round(
                self.expected_seconds, 6
            ),

            "covered_seconds": round(
                self.covered_seconds, 6
            ),

            "missing_seconds": round(
                self.missing_seconds, 6
            ),

            "coverage_percent": (
                round(self.coverage_percent, 2)
                if self.coverage_percent is not None
                else None
            ),

            "samples": self.samples,

            "status": self.status,

            "has_data": self.has_data,

            "is_complete": self.is_complete
        }


# ==========================================
# UNIVERSAL DATA QUALITY ENGINE
# ==========================================


class EnergyQuality:

    quality_version = "1.0.0"

    TOLERANCE_SECONDS = 0.000001

    # ======================================
    # INPUT VALIDATION
    # ======================================

    @staticmethod
    def validate_seconds(value):

        if isinstance(value, bool):

            raise ValueError(
                "Invalid duration"
            )

        try:

            result = float(value)

        except (
            TypeError,
            ValueError,
            OverflowError
        ):

            raise ValueError(
                "Invalid duration"
            )

        if (
            not math.isfinite(result)
            or result < 0
        ):

            raise ValueError(
                "Invalid duration"
            )

        return result

    @staticmethod
    def validate_samples(samples):

        if (
            type(samples) is not int
            or samples < 0
        ):

            raise ValueError(
                "Invalid sample count"
            )

        return samples

    # ======================================
    # CALCULATE COVERAGE
    # ======================================

    def calculate(
        self,
        expected_seconds,
        covered_seconds,
        samples=0
    ):

        expected = self.validate_seconds(
            expected_seconds
        )

        covered = self.validate_seconds(
            covered_seconds
        )

        samples = self.validate_samples(
            samples
        )

        if (
            covered
            > expected + self.TOLERANCE_SECONDS
        ):

            raise ValueError(
                "Coverage exceeds period duration"
            )

        covered = min(
            covered,
            expected
        )

        missing = max(
            0.0,
            expected - covered
        )

        if expected == 0:

            status = "not_applicable"
            coverage = None

        elif covered == 0:

            status = "missing"
            coverage = 0.0

        elif missing <= self.TOLERANCE_SECONDS:

            status = "complete"
            coverage = 100.0

        else:

            status = "partial"

            coverage = (
                covered / expected * 100
            )

        return QualityResult(
            expected_seconds=expected,
            covered_seconds=covered,
            missing_seconds=missing,
            coverage_percent=coverage,
            samples=samples,
            status=status
        )

    # ======================================
    # VALIDATE ENERGY VALUE
    # ======================================

    @staticmethod
    def validate_energy(value):

        if value is None:
            return None

        if isinstance(value, bool):

            raise ValueError(
                "Invalid energy value"
            )

        try:

            result = float(value)

        except (
            TypeError,
            ValueError,
            OverflowError
        ):

            raise ValueError(
                "Invalid energy value"
            )

        if not math.isfinite(result):

            raise ValueError(
                "Invalid energy value"
            )

        return result

    # ======================================
    # DISTINGUISH ZERO FROM MISSING DATA
    # ======================================

    def energy_value(
        self,
        value,
        quality
    ):

        if not isinstance(
            quality,
            QualityResult
        ):

            raise ValueError(
                "Invalid quality result"
            )

        value = self.validate_energy(
            value
        )

        if not quality.has_data:

            if value not in (None, 0.0):

                raise ValueError(
                    "Energy without data coverage"
                )

            return None

        if value is None:

            raise ValueError(
                "Missing energy with data coverage"
            )

        return value

    # ======================================
    # BUILD ENERGY METRIC
    # ======================================

    def build_metric(
        self,
        value,
        expected_seconds,
        covered_seconds,
        samples=0
    ):

        quality = self.calculate(
            expected_seconds,
            covered_seconds,
            samples
        )

        energy = self.energy_value(
            value,
            quality
        )

        return {
            "value_kwh": energy,
            "quality": quality.to_dict()
        }

    # ======================================
    # MERGE NON-OVERLAPPING PERIODS
    # ======================================

    def merge_quality(self, periods):

        expected = 0.0
        covered = 0.0
        samples = 0

        for period in periods:

            if not isinstance(
                period,
                QualityResult
            ):

                raise ValueError(
                    "Invalid quality period"
                )

            checked = self.calculate(
                period.expected_seconds,
                period.covered_seconds,
                period.samples
            )

            expected += (
                checked.expected_seconds
            )

            covered += (
                checked.covered_seconds
            )

            samples += checked.samples

        return self.calculate(
            expected,
            covered,
            samples
        )

    # ======================================
    # MERGE ENERGY AND COVERAGE
    # ======================================

    def merge_energy(self, periods):

        qualities = []
        values = []

        for value, quality in periods:

            checked_value = self.energy_value(
                value,
                quality
            )

            qualities.append(quality)

            if checked_value is not None:

                values.append(
                    checked_value
                )

        merged_quality = self.merge_quality(
            qualities
        )

        merged_value = (
            math.fsum(values)
            if values
            else None
        )

        merged_value = self.energy_value(
            merged_value,
            merged_quality
        )

        return merged_value, merged_quality

    # ======================================
    # CAPABILITIES
    # ======================================

    def get_capabilities(self):

        return {
            "coverage_calculation": True,

            "missing_duration": True,

            "per_metric_quality": True,

            "zero_missing_distinction": True,

            "signed_energy": True,

            "partial_periods": True,

            "period_merging": True,

            "automatic_gap_filling": False,

            "missing_data_as_zero": False,

            "database_independent": True,

            "device_independent": True
        }

    def get_info(self):

        return {
            "version": self.quality_version,

            "capabilities":
                self.get_capabilities()
        }


# ==========================================
# GLOBAL ENERGY QUALITY ENGINE
# ==========================================


energy_quality = EnergyQuality()
