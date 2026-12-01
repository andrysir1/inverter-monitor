import os
import time
from datetime import datetime, timezone

from app.dess import dess


class ModbusClient:

    def __init__(self):
        self.pn = os.getenv("DESS_PN", "")
        self.sn = os.getenv("DESS_SN", "")
        self.devcode = os.getenv("DESS_DEVCODE", "2376")
        self.devaddr = int(os.getenv("DESS_DEVADDR", "1"))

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

        r = self.decode(result.get("dat"))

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

        return {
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


modbus = ModbusClient()
