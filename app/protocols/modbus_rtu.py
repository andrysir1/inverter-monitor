import math
import struct


class ModbusRTU:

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

        return crc

    def build_request(self, device_address, profile):

        address = int(device_address)

        reading = profile["reading"]

        function = int(reading["function_code"])
        start = int(reading["start_register"])
        count = int(reading["register_count"])

        if not 1 <= address <= 247:
            raise ValueError("Invalid device address")

        if function not in (3, 4):
            raise ValueError("Only read functions allowed")

        if not 1 <= count <= 125:
            raise ValueError("Invalid register count")

        if start < 0 or start + count > 65536:
            raise ValueError("Invalid register range")

        request = struct.pack(
            ">BBHH",
            address,
            function,
            start,
            count
        )

        crc = self.crc16(request)

        return request + struct.pack("<H", crc)

    def build_command(self, device_address, profile):

        request = self.build_request(
            device_address,
            profile
        )

        return request.hex(" ").upper()

    def parse_response(
        self,
        response,
        device_address,
        profile
    ):

        if isinstance(response, str):

            try:
                response = bytes.fromhex(response)

            except ValueError:
                raise ValueError("Invalid HEX response")

        elif isinstance(response, (bytes, bytearray)):

            response = bytes(response)

        else:
            raise ValueError("Unsupported response format")

        if len(response) < 5:
            raise ValueError("Response too short")

        received_crc = int.from_bytes(
            response[-2:],
            byteorder="little"
        )

        calculated_crc = self.crc16(response[:-2])

        if received_crc != calculated_crc:
            raise ValueError("CRC mismatch")

        if response[0] != int(device_address):
            raise ValueError("Device address mismatch")

        reading = profile["reading"]

        function = int(reading["function_code"])
        count = int(reading["register_count"])

        if response[1] == (function | 0x80):

            raise ValueError(
                f"Modbus exception: {response[2]}"
            )

        if response[1] != function:
            raise ValueError("Function code mismatch")

        expected_bytes = count * 2

        if response[2] != expected_bytes:
            raise ValueError("Invalid byte count")

        if len(response) != expected_bytes + 5:
            raise ValueError("Invalid response length")

        registers = struct.unpack(
            f">{count}H",
            response[3:-2]
        )

        start = int(reading["start_register"])

        return {
            start + index: value
            for index, value in enumerate(registers)
        }

    def decode_registers(self, registers, profile):

        result = {}

        for name, definition in profile["registers"].items():

            address = int(definition["address"])

            if address not in registers:

                raise ValueError(
                    f"Missing register: {address}"
                )

            value = registers[address]

            register_type = definition["type"]

            if register_type == "int16":

                if value >= 32768:
                    value -= 65536

            elif register_type != "uint16":

                raise ValueError(
                    f"Unsupported register type: {register_type}"
                )

            if "values" in definition:

                result[name] = definition["values"].get(
                    str(value),
                    f"unknown_{value}"
                )

                continue

            scale = float(definition.get("scale", 1))

            if not math.isfinite(scale):
                raise ValueError("Invalid register scale")

            if scale == 1:
                result[name] = value
            else:
                result[name] = round(value * scale, 6)

        return result

    def calculate_derived(self, data, profile):

        result = dict(data)

        battery_power = result.get("battery_power")

        battery = profile.get("battery", {})

        if battery_power is not None:

            if (
                battery.get("positive_power") == "charging"
                and battery.get("negative_power") == "discharging"
            ):

                result["battery_charge_power"] = max(
                    0, battery_power
                )

                result["battery_discharge_power"] = max(
                    0, -battery_power
                )

        fields = [
            "solar_power",
            "grid_power",
            "load_power",
            "battery_charge_power",
            "battery_discharge_power"
        ]

        if all(
            result.get(field) is not None
            for field in fields
        ):

            result["balance_power"] = (
                result["solar_power"]
                + result["grid_power"]
                + result["battery_discharge_power"]
                - result["load_power"]
                - result["battery_charge_power"]
            )

        return result

    def decode(
        self,
        response,
        device_address,
        profile
    ):

        registers = self.parse_response(
            response,
            device_address,
            profile
        )

        data = self.decode_registers(
            registers,
            profile
        )

        return self.calculate_derived(
            data,
            profile
        )


modbus_rtu = ModbusRTU()
