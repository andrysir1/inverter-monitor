import math

from app.protocols.loader import protocol_loader
from app.protocols.modbus_rtu import modbus_rtu


class DecoderComparison:

    def __init__(self):

        self.enabled = True
        self.target_samples = 30

        self.total = 0
        self.passed = 0
        self.failed = 0

        self.compared_fields = 0
        self.mismatches = {}

        self.fields = (
            "operating_mode",
            "grid_voltage",
            "grid_frequency",
            "grid_power",
            "output_voltage",
            "output_frequency",
            "load_power",
            "load_percent",
            "battery_voltage",
            "battery_current",
            "battery_power",
            "battery_charge_power",
            "battery_discharge_power",
            "solar_voltage",
            "solar_current",
            "solar_power",
            "dc_temperature",
            "inverter_temperature",
            "balance_power"
        )

    def reset(self):

        self.enabled = True

        self.total = 0
        self.passed = 0
        self.failed = 0

        self.compared_fields = 0
        self.mismatches = {}

    def equal_values(self, first, second):

        if isinstance(first, bool):
            return type(first) is type(second) and first == second

        if isinstance(second, bool):
            return False

        if (
            isinstance(first, (int, float))
            and isinstance(second, (int, float))
        ):

            if (
                not math.isfinite(first)
                or not math.isfinite(second)
            ):

                return False

            return math.isclose(
                first,
                second,
                rel_tol=0,
                abs_tol=0.000001
            )

        return first == second

    def compare_values(self, legacy, universal):

        differences = []

        for field in self.fields:

            if (
                field not in legacy
                or field not in universal
            ):

                differences.append({
                    "field": field,
                    "reason": "missing_field"
                })

                continue

            first = legacy[field]
            second = universal[field]

            self.compared_fields += 1

            if first is None or second is None:

                differences.append({
                    "field": field,
                    "reason": "missing_value"
                })

                continue

            if not self.equal_values(first, second):

                differences.append({
                    "field": field,
                    "legacy": first,
                    "universal": second,
                    "reason": "value_mismatch"
                })

        return differences

    def compare(self, response, address, profile):

        if not self.enabled:

            return None

        self.total += 1

        differences = []

        try:

            if isinstance(response, str):

                response = bytes.fromhex(response)

            if not isinstance(response, bytes):

                raise TypeError(
                    "Invalid response type"
                )

            legacy = modbus_rtu.decode(
                response,
                address,
                profile
            )

            protocol = protocol_loader.get_protocol(
                profile["protocol"]
            )

            connection = {
                "device_address": address
            }

            commands = protocol.build_read_commands(
                connection,
                profile
            )

            if len(commands) != 1:

                raise RuntimeError(
                    "Expected one read command"
                )

            command = commands[0]

            if command.read_only is not True:

                raise RuntimeError(
                    "Unsafe command"
                )

            protocol.validate_command(
                command,
                connection,
                profile
            )

            verification = protocol.verify_response(
                response,
                command,
                connection,
                profile
            )

            if not verification.compatible:

                raise RuntimeError(
                    "Response verification failed"
                )

            decoded = protocol.decode_response(
                response,
                command,
                connection,
                profile
            )

            universal = decoded.values

            differences = self.compare_values(
                legacy,
                universal
            )

        except Exception as error:

            differences.append({
                "field": "_decoder",
                "reason": type(error).__name__
            })

        if differences:

            self.failed += 1

            for difference in differences:

                field = difference["field"]

                self.mismatches[field] = (
                    self.mismatches.get(field, 0) + 1
                )

                print(
                    "DECODER MISMATCH"
                    f" | Sample={self.total}"
                    f" | Field={field}"
                    f" | Reason={difference['reason']}"
                    f" | Legacy={difference.get('legacy')}"
                    f" | Universal={difference.get('universal')}",
                    flush=True
                )

            print(
                f"DECODER COMPARISON #{self.total}: MISMATCH",
                flush=True
            )

        else:

            self.passed += 1

            print(
                f"DECODER COMPARISON #{self.total}: OK"
                f" | Fields={len(self.fields)}",
                flush=True
            )

        if self.total >= self.target_samples:

            self.enabled = False

            print(
                "DECODER COMPARISON COMPLETE"
                f" | Total={self.total}"
                f" | Passed={self.passed}"
                f" | Failed={self.failed}"
                f" | Fields={self.compared_fields}",
                flush=True
            )

            if self.failed == 0:

                print(
                    "DECODER COMPARISON RESULT: ALL PASSED",
                    flush=True
                )

            else:

                print(
                    "DECODER COMPARISON RESULT: REVIEW REQUIRED",
                    flush=True
                )

        return {
            "sample": self.total,
            "compatible": not differences,
            "differences": differences
        }

    def get_status(self):

        return {
            "enabled": self.enabled,
            "target_samples": self.target_samples,
            "total": self.total,
            "passed": self.passed,
            "failed": self.failed,
            "compared_fields": self.compared_fields,
            "mismatches": dict(self.mismatches)
        }


decoder_comparison = DecoderComparison()
