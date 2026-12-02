import os
import time
from datetime import datetime, timezone

from app.dess import dess
from app.profile_loader import profile_loader
from app.protocols.modbus_rtu import modbus_rtu


class ModbusClient:

    def __init__(self):

        self.pn = os.getenv("DESS_PN", "")
        self.sn = os.getenv("DESS_SN", "")
        self.devcode = os.getenv("DESS_DEVCODE", "2376")
        self.devaddr = int(os.getenv("DESS_DEVADDR", "1"))

        self.profile_id = "anenji_4_2kw_24v"
        self.profile = None

        self.comparison = None
        self.comparison_initialized = False

    def get_profile(self):

        if self.profile is not None:
            return self.profile

        profile = profile_loader.get_profile(
            self.profile_id
        )

        if profile is None:
            raise RuntimeError("Device profile missing")

        if profile["cloud"] != "dessmonitor":
            raise RuntimeError("Cloud provider mismatch")

        if int(profile["device_code"]) != int(self.devcode):
            raise RuntimeError("Device code mismatch")

        if profile["protocol"] != "modbus_rtu":
            raise RuntimeError("Protocol mismatch")

        self.profile = profile

        print(
            "Universal Modbus decoder initialized: "
            f"{self.profile_id}",
            flush=True
        )

        print(
            "Register definitions loaded from profile: OK",
            flush=True
        )

        return self.profile

    def initialize_comparison(self):

        if self.comparison_initialized:
            return

        self.comparison_initialized = True

        try:

            from app.devices.comparison import (
                decoder_comparison
            )

            self.comparison = decoder_comparison

            self.comparison.reset()

            print(
                "DECODER COMPARISON STARTED"
                f" | Samples={self.comparison.target_samples}"
                f" | Fields={len(self.comparison.fields)}",
                flush=True
            )

        except Exception as error:

            self.comparison = None

            print(
                "Comparison initialization error: "
                + type(error).__name__,
                flush=True
            )

    def compare_response(self, response, profile):

        self.initialize_comparison()

        if self.comparison is None:
            return

        if not self.comparison.enabled:
            return

        try:

            self.comparison.compare(
                response,
                self.devaddr,
                profile
            )

        except Exception as error:

            self.comparison = None

            print(
                "Comparison disabled: "
                + type(error).__name__,
                flush=True
            )

    def normalize_data(self, decoded, elapsed):

        mode_mapping = {
            "power_on": "Power On",
            "standby": "Standby",
            "mains": "Mains",
            "off_grid": "Off-Grid",
            "bypass": "Bypass",
            "charging": "Charging",
            "fault": "Fault"
        }

        fields = [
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
        ]

        data = {
            "timestamp": datetime.now(
                timezone.utc
            ).isoformat(),

            "response_ms": elapsed,

            "operating_mode": mode_mapping.get(
                decoded.get("operating_mode"),
                "Unknown"
            )
        }

        for field in fields:

            if field not in decoded:
                raise RuntimeError(
                    f"Missing decoded field: {field}"
                )

            data[field] = decoded[field]

        return data

    async def read(self):

        if not self.pn or not self.sn:
            raise RuntimeError(
                "Device identifiers missing"
            )

        profile = self.get_profile()

        command = modbus_rtu.build_command(
            self.devaddr,
            profile
        )

        started = time.monotonic()

        result = await dess.request(
            "sendCmdToDevice",
            {
                "source": "1",
                "cmd": command,
                "devaddr": str(self.devaddr),
                "devcode": self.devcode,
                "pn": self.pn,
                "sn": self.sn
            }
        )

        elapsed = round(
            (time.monotonic() - started) * 1000
        )

        if not isinstance(result, dict):
            raise RuntimeError(
                "Invalid device response"
            )

        hex_data = result.get("dat")

        if not hex_data or hex_data == "null":
            raise RuntimeError(
                "No inverter response"
            )

        decoded = modbus_rtu.decode(
            hex_data,
            self.devaddr,
            profile
        )

        data = self.normalize_data(
            decoded,
            elapsed
        )

        self.compare_response(
            hex_data,
            profile
        )

        return data


modbus = ModbusClient()
