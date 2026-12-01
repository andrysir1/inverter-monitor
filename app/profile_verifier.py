import math

from app.protocols.modbus_rtu import modbus_rtu


class ProfileVerifier:

    def build_command(self, device_address, profile):

        return modbus_rtu.build_command(
            device_address,
            profile
        )

    def verify(
        self,
        response,
        device_address,
        profile
    ):

        result = {
            "profile_id": profile["profile_id"],
            "compatible": False,
            "status": "failed",
            "control_allowed": False,
            "checks": [],
            "errors": [],
            "warnings": [],
            "data": None
        }

        try:

            data = modbus_rtu.decode(
                response,
                device_address,
                profile
            )

            result["data"] = data

            result["checks"].append(
                "Modbus response: OK"
            )

        except Exception as error:

            result["errors"].append(str(error))

            return result

        self.check_values(
            data,
            profile,
            result
        )

        if result["errors"]:

            result["status"] = "failed"

        elif result["warnings"]:

            result["status"] = "review_required"

        else:

            result["compatible"] = True
            result["status"] = "verified"

        return result

    def check_range(
        self,
        data,
        field,
        minimum,
        maximum,
        result,
        required=True
    ):

        value = data.get(field)

        if value is None:

            if required:
                result["errors"].append(
                    f"{field}: missing"
                )

            return

        if (
            not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):

            result["errors"].append(
                f"{field}: invalid value"
            )

            return

        if not minimum <= value <= maximum:

            result["warnings"].append(
                f"{field}: unexpected value {value}"
            )

        else:

            result["checks"].append(
                f"{field}: OK"
            )

    def check_values(
        self,
        data,
        profile,
        result
    ):

        rated_power = profile.get(
            "rated_power_w",
            0
        )

        battery_voltage = profile.get(
            "nominal_battery_voltage",
            0
        )

        self.check_range(
            data,
            "grid_voltage",
            0,
            300,
            result
        )

        self.check_range(
            data,
            "output_voltage",
            0,
            300,
            result
        )

        self.check_range(
            data,
            "grid_frequency",
            0,
            70,
            result
        )

        self.check_range(
            data,
            "output_frequency",
            0,
            70,
            result
        )

        if battery_voltage > 0:

            self.check_range(
                data,
                "battery_voltage",
                0,
                battery_voltage * 1.5,
                result
            )

            if data.get("battery_voltage") == 0:

                result["warnings"].append(
                    "Battery voltage is zero"
                )

        if rated_power > 0:

            self.check_range(
                data,
                "load_power",
                0,
                rated_power * 2,
                result
            )

        self.check_range(
            data,
            "load_percent",
            0,
            200,
            result
        )

        self.check_range(
            data,
            "solar_voltage",
            0,
            1000,
            result
        )

        self.check_range(
            data,
            "solar_power",
            0,
            100000,
            result
        )

        self.check_range(
            data,
            "dc_temperature",
            -50,
            150,
            result,
            required=False
        )

        self.check_range(
            data,
            "inverter_temperature",
            -50,
            150,
            result,
            required=False
        )

        mode = data.get("operating_mode")

        if not isinstance(mode, str):

            result["errors"].append(
                "Operating mode missing"
            )

        elif mode.startswith("unknown_"):

            result["warnings"].append(
                f"Unknown operating mode: {mode}"
            )

        else:

            result["checks"].append(
                "Operating mode: OK"
            )

        balance = data.get("balance_power")

        if balance is not None and rated_power > 0:

            if abs(balance) > rated_power * 0.5:

                result["warnings"].append(
                    f"Unexpected power balance: {balance} W"
                )

    def verify_samples(
        self,
        responses,
        device_address,
        profile
    ):

        results = [
            self.verify(
                response,
                device_address,
                profile
            )

            for response in responses
        ]

        successful = sum(
            1 for result in results
            if result["compatible"]
        )

        total = len(results)

        compatible = (
            total >= 3
            and successful == total
        )

        return {
            "profile_id": profile["profile_id"],
            "compatible": compatible,
            "total_samples": total,
            "successful_samples": successful,
            "control_allowed": False,
            "status": (
                "verified"
                if compatible
                else "review_required"
            ),
            "results": results
        }


profile_verifier = ProfileVerifier()
