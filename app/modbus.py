import os
import time
import math
from datetime import datetime, timezone

from app.dess import dess
from app.profile_loader import profile_loader
from app.protocols.modbus_rtu import modbus_rtu
from app.profile_verifier import profile_verifier


class ModbusClient:

    def __init__(self):
        self.pn = os.getenv("DESS_PN", "")
        self.sn = os.getenv("DESS_SN", "")
        self.devcode = os.getenv("DESS_DEVCODE", "2376")
        self.devaddr = int(os.getenv("DESS_DEVADDR", "1"))

        self.test_limit = 30
        self.test_count = 0
        self.test_success = 0
        self.test_failed = 0
        self.test_review = 0

    @staticmethod
    def crc16(data):
        crc = 0xFFFF

        for byte in data:
            crc ^= byte

            for _ in range(8):
                if crc & 1:
                    crc = (crc >> 1) ^ 0xA001
                else:
                    crc >>= 1

        return crc & 0xFFFF

    @staticmethod
    def signed(value):
        return value - 65536 if value >= 32768 else value

    def build_command(self, start=201, count=31):

        frame = bytes([
            self.devaddr,
            3,
            (start >> 8) & 255,
            start & 255,
            (count >> 8) & 255,
            count & 255
        ])

        crc = self.crc16(frame)

        frame += bytes([
            crc & 255,
            (crc >> 8) & 255
        ])

        return " ".join(f"{b:02X}" for b in frame)

    def decode(self, hex_data, start=201, count=31):

        if not hex_data or hex_data == "null":
            raise RuntimeError("No inverter response")

        try:
            raw = bytes.fromhex(hex_data)
        except ValueError:
            raise RuntimeError("Invalid HEX response") from None

        if len(raw) < 5:
            raise RuntimeError("Response too short")

        if raw[0] != self.devaddr:
            raise RuntimeError("Wrong device address")

        received_crc = raw[-2] | (raw[-1] << 8)

        if received_crc != self.crc16(raw[:-2]):
            raise RuntimeError("CRC error")

        if raw[1] & 0x80:
            raise RuntimeError(
                f"Modbus exception: {raw[2]}"
            )

        if raw[1] != 3:
            raise RuntimeError("Wrong Modbus function")

        if raw[2] != count * 2:
            raise RuntimeError("Wrong register count")

        if len(raw) != count * 2 + 5:
            raise RuntimeError("Wrong response length")

        registers = {}

        for i in range(count):
            pos = 3 + i * 2

            registers[start + i] = (
                (raw[pos] << 8) | raw[pos + 1]
            )

        return registers

    def compare_decoders(
        self,
        command,
        hex_data,
        legacy_data
    ):

        if self.test_count >= self.test_limit:
            return

        self.test_count += 1

        try:

            profile = profile_loader.get_profile(
                "anenji_4_2kw_24v"
            )

            if profile is None:
                raise RuntimeError("Test profile missing")

            new_command = modbus_rtu.build_command(
                self.devaddr,
                profile
            )

            if bytes.fromhex(command) != bytes.fromhex(new_command):
                raise RuntimeError("Command mismatch")

            verification = profile_verifier.verify(
                hex_data,
                self.devaddr,
                profile
            )

            new_data = verification["data"]

            if new_data is None:
                raise RuntimeError(
                    "; ".join(verification["errors"])
                    or "Universal decoding failed"
                )

            mode_mapping = {
                "power_on": "Power On",
                "standby": "Standby",
                "mains": "Mains",
                "off_grid": "Off-Grid",
                "bypass": "Bypass",
                "charging": "Charging",
                "fault": "Fault"
            }

            new_data["operating_mode"] = mode_mapping.get(
                new_data.get("operating_mode"),
                "Unknown"
            )

            fields = [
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
            ]

            differences = []

            for field in fields:

                old_value = legacy_data.get(field)
                new_value = new_data.get(field)

                if (
                    isinstance(old_value, (int, float))
                    and isinstance(new_value, (int, float))
                ):

                    equal = math.isclose(
                        old_value,
                        new_value,
                        rel_tol=0,
                        abs_tol=0.000001
                    )

                else:
                    equal = old_value == new_value

                if not equal:

                    differences.append(
                        f"{field}: old={old_value}, "
                        f"new={new_value}"
                    )

            if differences:

                self.test_failed += 1

                print(
                    f"Decoder test {self.test_count}/"
                    f"{self.test_limit}: MISMATCH | "
                    + "; ".join(differences),
                    flush=True
                )

            elif verification["status"] != "verified":

                self.test_review += 1

                print(
                    f"Decoder test {self.test_count}/"
                    f"{self.test_limit}: REVIEW | "
                    + "; ".join(
                        verification["errors"]
                        + verification["warnings"]
                    ),
                    flush=True
                )

            else:

                self.test_success += 1

                print(
                    f"Decoder test {self.test_count}/"
                    f"{self.test_limit}: OK | "
                    f"{len(fields)} fields matched | "
                    "Command matched | Profile verified",
                    flush=True
                )

        except Exception as error:

            self.test_failed += 1

            print(
                f"Decoder test {self.test_count}/"
                f"{self.test_limit}: ERROR | "
                f"{type(error).__name__}: {error}",
                flush=True
            )

        if self.test_count == self.test_limit:

            print(
                "DECODER TEST COMPLETE | "
                f"Total={self.test_count} | "
                f"Passed={self.test_success} | "
                f"Failed={self.test_failed} | "
                f"Review={self.test_review}",
                flush=True
            )

    async def read(self):

        if not self.pn or not self.sn:
            raise RuntimeError("Device identifiers missing")

        command = self.build_command()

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
            raise RuntimeError("Invalid device response")

        hex_data = result.get("dat")

        r = self.decode(hex_data)

        battery_power = self.signed(r[217])
        grid_power = self.signed(r[204])
        load_power = self.signed(r[213])
        solar_power = self.signed(r[223])

        modes = {
            0: "Power On",
            1: "Standby",
            2: "Mains",
            3: "Off-Grid",
            4: "Bypass",
            5: "Charging",
            6: "Fault"
        }

        data = {
            "timestamp": datetime.now(
                timezone.utc
            ).isoformat(),

            "response_ms": elapsed,

            "operating_mode": modes.get(
                r[201], "Unknown"
            ),

            "grid_voltage": r[202] / 10,
            "grid_frequency": r[203] / 100,
            "grid_power": grid_power,

            "output_voltage": r[210] / 10,
            "output_frequency": r[212] / 100,
            "load_power": load_power,
            "load_percent": r[225],

            "battery_voltage": r[215] / 10,
            "battery_current": self.signed(r[216]) / 10,
            "battery_power": battery_power,

            "battery_charge_power": max(
                battery_power, 0
            ),

            "battery_discharge_power": max(
                -battery_power, 0
            ),

            "solar_voltage": r[219] / 10,
            "solar_current": r[220] / 10,
            "solar_power": solar_power,

            "dc_temperature": r[226],
            "inverter_temperature": r[227],

            "balance_power": (
                grid_power
                + solar_power
                - load_power
                - battery_power
            )
        }

        self.compare_decoders(
            command,
            hex_data,
            data
        )

        return data


modbus = ModbusClient()
