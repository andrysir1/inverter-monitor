import math

from app.energy.quality import (
    QualityResult,
    energy_quality
)


# ==========================================
# UNIVERSAL ENERGY BALANCE
# ==========================================


class EnergyBalance:

    balance_version = "1.0.0"

    REQUIRED_FIELDS = (
        "solar_kwh",
        "grid_import_kwh",
        "grid_export_kwh",
        "load_kwh",
        "battery_charge_kwh",
        "battery_discharge_kwh"
    )

    # ======================================
    # INPUT VALIDATION
    # ======================================

    def validate_energy(self, value):

        value = energy_quality.validate_energy(
            value
        )

        if value is not None and value < 0:

            raise ValueError(
                "Energy magnitude cannot be negative"
            )

        return value

    def validate_values(self, values):

        if not isinstance(values, dict):

            raise ValueError(
                "Invalid energy balance values"
            )

        return {
            field: self.validate_energy(
                values.get(field)
            )
            for field in self.REQUIRED_FIELDS
        }

    @staticmethod
    def safe_sum(*values):

        if any(
            value is None
            for value in values
        ):
            return None

        return math.fsum(values)

    @staticmethod
    def safe_difference(first, second):

        if first is None or second is None:
            return None

        return first - second

    @staticmethod
    def negative(value):

        if value is None:
            return None

        return -value if value != 0 else 0.0

    # ======================================
    # CALCULATE SYSTEM BALANCE
    # ======================================

    def calculate(
        self,
        values,
        common_quality=None
    ):

        values = self.validate_values(values)

        solar = values["solar_kwh"]

        grid_import = values[
            "grid_import_kwh"
        ]

        grid_export = values[
            "grid_export_kwh"
        ]

        load = values["load_kwh"]

        battery_charge = values[
            "battery_charge_kwh"
        ]

        battery_discharge = values[
            "battery_discharge_kwh"
        ]

        # Battery balance:
        # charging positive,
        # discharging negative.

        battery_delta = self.safe_difference(
            battery_charge,
            battery_discharge
        )

        # Grid balance:
        # import positive,
        # export negative.

        grid_delta = self.safe_difference(
            grid_import,
            grid_export
        )

        # External energy received.

        external_input = self.safe_sum(
            solar,
            grid_import
        )

        # External energy delivered.

        external_output = self.safe_sum(
            load,
            grid_export
        )

        # Physical system balance:
        # battery discharge supplies energy,
        # battery charging consumes energy.

        total_input = self.safe_sum(
            solar,
            grid_import,
            battery_discharge
        )

        total_output = self.safe_sum(
            load,
            grid_export,
            battery_charge
        )

        residual = self.safe_difference(
            total_input,
            total_output
        )

        # ==================================
        # COMMON DATA COVERAGE
        # ==================================

        if common_quality is not None:

            if not isinstance(
                common_quality,
                QualityResult
            ):

                raise ValueError(
                    "Invalid common balance quality"
                )

            common_quality = (
                energy_quality.calculate(
                    common_quality.expected_seconds,
                    common_quality.covered_seconds,
                    common_quality.samples
                )
            )

        has_common_data = (
            common_quality is not None
            and common_quality.has_data
            and all(
                value is not None
                for value in values.values()
            )
        )

        if not has_common_data:

            total_input = None
            total_output = None
            external_input = None
            external_output = None
            residual = None

        return {
            "solar_kwh": solar,

            "grid_import_kwh": grid_import,

            "grid_export_kwh":
                self.negative(grid_export),

            "grid_delta_kwh": grid_delta,

            "load_kwh": load,

            "battery_charge_kwh":
                battery_charge,

            "battery_discharge_kwh":
                self.negative(
                    battery_discharge
                ),

            "battery_delta_kwh":
                battery_delta,

            "external_input_kwh":
                external_input,

            "external_output_kwh":
                external_output,

            "total_input_kwh":
                total_input,

            "total_output_kwh":
                total_output,

            "system_residual_kwh":
                residual,

            "system_balance_available":
                has_common_data,

            "system_balance_complete": (
                has_common_data
                and common_quality.is_complete
            ),

            "quality": (
                common_quality.to_dict()
                if common_quality is not None
                else None
            )
        }

    # ======================================
    # DAY / NIGHT BALANCE
    # ======================================

    def calculate_periods(
        self,
        day_values,
        night_values,
        day_quality=None,
        night_quality=None
    ):

        day_values = self.validate_values(
            day_values
        )

        night_values = self.validate_values(
            night_values
        )

        day = self.calculate(
            day_values,
            day_quality
        )

        night = self.calculate(
            night_values,
            night_quality
        )

        total_values = {}

        for field in self.REQUIRED_FIELDS:

            available = [
                value
                for value in (
                    day_values[field],
                    night_values[field]
                )
                if value is not None
            ]

            total_values[field] = (
                math.fsum(available)
                if available
                else None
            )

        total_quality = None

        if (
            day_quality is not None
            and night_quality is not None
        ):

            periods = (
                (day_values, day_quality),
                (night_values, night_quality)
            )

            consistent = all(
                isinstance(quality, QualityResult)
                and (
                    not quality.has_data
                    or all(
                        value is not None
                        for value in values.values()
                    )
                )
                and (
                    quality.has_data
                    or all(
                        value is None
                        for value in values.values()
                    )
                )
                for values, quality in periods
            )

            if consistent:

                total_quality = (
                    energy_quality.merge_quality([
                        day_quality,
                        night_quality
                    ])
                )

        total = self.calculate(
            total_values,
            total_quality
        )

        return {
            "day": day,
            "night": night,
            "total": total
        }

    # ======================================
    # PRESENTATION ROUNDING
    # ======================================

    def round_values(
        self,
        values,
        digits=6
    ):

        result = {}

        for key, value in values.items():

            if isinstance(value, dict):

                result[key] = self.round_values(
                    value,
                    digits
                )

            elif type(value) is float:

                result[key] = round(
                    value,
                    digits
                )

            else:

                result[key] = value

        return result

    # ======================================
    # CAPABILITIES
    # ======================================

    def get_capabilities(self):

        return {
            "solar_energy": True,

            "grid_import": True,

            "grid_export": True,

            "house_consumption": True,

            "battery_charge": True,

            "battery_discharge": True,

            "signed_battery_balance": True,

            "signed_grid_balance": True,

            "system_energy_balance": True,

            "system_residual": True,

            "day_night_balance": True,

            "common_coverage_required": True,

            "missing_data_as_zero": False,

            "automatic_loss_identification": False,

            "database_independent": True,

            "device_independent": True
        }

    def get_info(self):

        return {
            "version": self.balance_version,

            "capabilities":
                self.get_capabilities()
        }


# ==========================================
# GLOBAL ENERGY BALANCE ENGINE
# ==========================================


energy_balance = EnergyBalance()
