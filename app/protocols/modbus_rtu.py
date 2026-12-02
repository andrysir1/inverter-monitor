import math
import struct

from app.protocols.base import (
    DeviceProtocol,
    ProtocolCommand,
    ProtocolResult,
    ProtocolVerification,
    ProtocolCommandError,
    ProtocolResponseError
)


class ModbusRTU(DeviceProtocol):

    protocol_id = "modbus_rtu"
    protocol_name = "Modbus RTU"
    protocol_version = "1.0.0"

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

    # Universal protocol interface

    def get_device_address(self, connection):

        try:

            address = int(
                connection["device_address"]
            )

        except (KeyError, ValueError, TypeError):

            raise ProtocolCommandError(
                "Invalid or missing device address"
            ) from None

        if not 1 <= address <= 247:

            raise ProtocolCommandError(
                "Device address out of range"
            )

        return address

    def build_read_commands(
        self,
        connection,
        profile
    ):

        if profile.get("protocol") != self.protocol_id:

            raise ProtocolCommandError(
                "Profile protocol mismatch"
            )

        address = self.get_device_address(
            connection
        )

        try:

            payload = self.build_request(
                address,
                profile
            )

        except (KeyError, ValueError, TypeError) as error:

            raise ProtocolCommandError(
                str(error)
            ) from None

        command = ProtocolCommand(
            protocol_id=self.protocol_id,
            operation="read_registers",
            payload=payload,
            read_only=True,
            metadata={
                "device_address": address,
                "function_code": payload[1],
                "start_register": int.from_bytes(
                    payload[2:4], "big"
                ),
                "register_count": int.from_bytes(
                    payload[4:6], "big"
                )
            }
        )

        self.validate_command(
            command,
            connection,
            profile
        )

        return [command]

    def validate_command(
        self,
        command,
        connection,
        profile
    ):

        if not isinstance(command, ProtocolCommand):

            raise ProtocolCommandError(
                "Invalid command object"
            )

        if command.protocol_id != self.protocol_id:

            raise ProtocolCommandError(
                "Command protocol mismatch"
            )

        if profile.get("protocol") != self.protocol_id:

            raise ProtocolCommandError(
                "Profile protocol mismatch"
            )

        if command.operation != "read_registers":

            raise ProtocolCommandError(
                "Unsupported operation"
            )

        if command.read_only is not True:

            raise ProtocolCommandError(
                "Write commands disabled"
            )

        payload = command.payload

        if not isinstance(payload, bytes):

            raise ProtocolCommandError(
                "Invalid command payload"
            )

        if len(payload) != 8:

            raise ProtocolCommandError(
                "Invalid Modbus command length"
            )

        address = self.get_device_address(
            connection
        )

        if payload[0] != address:

            raise ProtocolCommandError(
                "Device address mismatch"
            )

        if payload[1] not in (3, 4):

            raise ProtocolCommandError(
                "Only read functions allowed"
            )

        received_crc = int.from_bytes(
            payload[-2:], "little"
        )

        if received_crc != self.crc16(payload[:-2]):

            raise ProtocolCommandError(
                "Command CRC mismatch"
            )

        try:

            expected = self.build_request(
                address,
                profile
            )

        except (KeyError, ValueError, TypeError) as error:

            raise ProtocolCommandError(
                str(error)
            ) from None

        if payload != expected:

            raise ProtocolCommandError(
                "Command does not match device profile"
            )

    def decode_response(
        self,
        response,
        command,
        connection,
        profile
    ):

        self.validate_command(
            command,
            connection,
            profile
        )

        address = self.get_device_address(
            connection
        )

        try:

            values = self.decode(
                response,
                address,
                profile
            )

        except (KeyError, ValueError, TypeError) as error:

            raise ProtocolResponseError(
                str(error)
            ) from None

        warnings = []

        mode = values.get("operating_mode")

        if (
            isinstance(mode, str)
            and mode.startswith("unknown_")
        ):

            warnings.append(
                "Unknown operating mode"
            )

        return ProtocolResult(
            protocol_id=self.protocol_id,
            values=values,
            warnings=warnings
        )

    def verify_response(
        self,
        response,
        command,
        connection,
        profile
    ):

        verification = ProtocolVerification(
            protocol_id=self.protocol_id,
            compatible=False
        )

        try:

            self.validate_command(
                command,
                connection,
                profile
            )

            verification.checks[
                "command_valid"
            ] = True

            address = self.get_device_address(
                connection
            )

            registers = self.parse_response(
                response,
                address,
                profile
            )

            verification.checks.update({
                "crc_valid": True,
                "address_valid": True,
                "function_valid": True,
                "response_length_valid": True,
                "register_count_valid": True
            })

            values = self.decode_registers(
                registers,
                profile
            )

            verification.checks[
                "register_decoding_valid"
            ] = True

            mode = values.get("operating_mode")

            if (
                isinstance(mode, str)
                and mode.startswith("unknown_")
            ):

                verification.warnings.append(
                    "Unknown operating mode"
                )

            verification.compatible = (
                not verification.warnings
            )

        except (
            ProtocolCommandError,
            ProtocolResponseError,
            KeyError,
            ValueError,
            TypeError
        ) as error:

            verification.errors.append(
                str(error)
            )

        return verification

    def get_capabilities(self):

        return {
            "reading": True,
            "writing": False,
            "verification": True,
            "binary_commands": True,
            "crc_validation": True,
            "supported_functions": [3, 4],
            "supported_register_types": [
                "int16",
                "uint16"
            ],
            "max_registers_per_request": 125
        }


modbus_rtu = ModbusRTU()
