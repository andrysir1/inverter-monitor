import os
import asyncio
import math

from app.clouds.base import CloudDevice
from app.clouds.loader import cloud_loader

from app.gateways.base import GatewayInfo, GatewayDevice
from app.gateways.loader import gateway_loader

from app.devices.base import DeviceInfo, DeviceConnection
from app.devices.loader import device_loader

from app.protocols.loader import protocol_loader
from app.profile_loader import profile_loader
from app.profile_verifier import profile_verifier


class LiveDeviceTest:

    def __init__(self):

        self.running = False
        self.last_result = None
        self.lock = asyncio.Lock()

    def get_environment(self):

        required = [
            "DESS_USER",
            "DESS_PASSWORD_HASH",
            "DESS_PN",
            "DESS_SN",
            "DESS_DEVCODE",
            "DESS_DEVADDR"
        ]

        config = {}

        for key in required:

            value = os.getenv(key)

            if not value:

                raise RuntimeError(
                    "Missing configuration: " + key
                )

            config[key] = value

        return config

    def check_measurement(self, values):

        errors = []

        ranges = {
            "grid_voltage": (0, 300),
            "output_voltage": (0, 300),
            "grid_frequency": (0, 70),
            "output_frequency": (0, 70),
            "battery_voltage": (0, 36),
            "battery_current": (-300, 300),
            "battery_power": (-10000, 10000),
            "load_power": (0, 8400),
            "solar_power": (0, 10000),
            "dc_temperature": (-50, 150),
            "inverter_temperature": (-50, 150)
        }

        for field, limits in ranges.items():

            value = values.get(field)

            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):

                errors.append(
                    field + ": invalid value"
                )

                continue

            if not limits[0] <= value <= limits[1]:

                errors.append(
                    field + ": outside test range"
                )

        if values.get("battery_voltage") == 0:

            errors.append(
                "Battery voltage unavailable"
            )

        return errors

    async def run(self, samples=3, interval=10):

        if (
            isinstance(samples, bool)
            or not isinstance(samples, int)
            or not 3 <= samples <= 10
        ):

            raise ValueError(
                "Samples must be between 3 and 10"
            )

        if (
            isinstance(interval, bool)
            or not isinstance(interval, (int, float))
            or not math.isfinite(interval)
            or not 10 <= interval <= 60
        ):

            raise ValueError(
                "Interval must be between 10 and 60 seconds"
            )

        async with self.lock:

            self.running = True

            provider = None
            gateway = None
            device = None

            result = {
                "status": "running",
                "requested_samples": samples,
                "successful_samples": 0,
                "failed_samples": 0,
                "measurements": [],
                "errors": []
            }

            try:

                print(
                    "LIVE DEVICE TEST STARTED",
                    flush=True
                )

                config = self.get_environment()

                cloud_loader.load()
                gateway_loader.load()
                protocol_loader.load()
                device_loader.load()
                profile_loader.ensure_loaded()

                device_code = int(
                    config["DESS_DEVCODE"]
                )

                device_address = int(
                    config["DESS_DEVADDR"]
                )

                candidates = profile_loader.find_candidates(
                    provider="dessmonitor",
                    device_code=device_code,
                    manufacturer="ANENJI",
                    model="4.2 kW 24 V"
                )

                if not candidates:

                    raise RuntimeError(
                        "No matching profile"
                    )

                if len(candidates) != 1:

                    raise RuntimeError(
                        "Ambiguous device profile"
                    )

                profile = profile_loader.get_profile(
                    candidates[0]["profile_id"]
                )

                protocol = protocol_loader.get_protocol(
                    profile["protocol"]
                )

                print(
                    "Live profile: "
                    + profile["profile_id"],
                    flush=True
                )

                print(
                    "Live protocol: "
                    + protocol.protocol_id,
                    flush=True
                )

                provider = cloud_loader.create_provider(
                    "dessmonitor",
                    username=config["DESS_USER"],
                    password_hash=config[
                        "DESS_PASSWORD_HASH"
                    ]
                )

                cloud_device = CloudDevice(
                    provider="dessmonitor",
                    device_id="live_test_external",
                    pn=config["DESS_PN"],
                    sn=config["DESS_SN"],
                    device_code=device_code,
                    device_address=device_address,
                    gateway_id="live_test_gateway"
                )

                gateway = gateway_loader.create_gateway(
                    "cloud",
                    GatewayInfo(
                        gateway_id="live_test_gateway",
                        gateway_type="unknown",
                        provider_id="dessmonitor",
                        transport_id="http",
                        connection_type="https"
                    ),
                    provider=provider
                )

                gateway_device = GatewayDevice(
                    device_id=cloud_device.device_id,
                    gateway_id="live_test_gateway",
                    device_type="hybrid_inverter",
                    device_address=str(device_address),
                    device_code=str(device_code)
                )

                gateway.register_device(
                    gateway_device,
                    cloud_device
                )

                info = DeviceInfo(
                    device_id="live_test_device",
                    user_id="internal_live_test",
                    device_type="hybrid_inverter",
                    manufacturer="ANENJI",
                    model="4.2 kW 24 V",
                    rated_power_w=4200,
                    nominal_voltage=24,
                    profile_id=profile["profile_id"],
                    profile_version=profile.get("version"),
                    protocol_id=protocol.protocol_id
                )

                connection = DeviceConnection(
                    connection_id="live_test_connection",
                    device_id=info.device_id,
                    user_id=info.user_id,
                    connection_mode="cloud",
                    provider_id="dessmonitor",
                    cloud_account_id="internal_test_account",
                    transport_id="http",
                    gateway_id="live_test_gateway",
                    gateway_adapter_id="cloud",
                    external_device_id=cloud_device.device_id,
                    device_address=str(device_address),
                    device_code=str(device_code)
                )

                device = device_loader.create_device(
                    "profiled",
                    info,
                    connection,
                    info.user_id,
                    internal_test=True,
                    profile=profile,
                    protocol=protocol,
                    gateway=gateway,
                    gateway_device=gateway_device
                )

                commands = device.build_read_commands()

                if not commands:

                    raise RuntimeError(
                        "No read commands generated"
                    )

                for command in commands:

                    if command.read_only is not True:

                        raise RuntimeError(
                            "Unsafe command blocked"
                        )

                print(
                    "Live read-only command validation: OK",
                    flush=True
                )

                verification = await device.verify()

                if not verification.compatible:

                    raise RuntimeError(
                        "Live device verification failed"
                    )

                print(
                    "Live device verification: OK",
                    flush=True
                )

                for number in range(1, samples + 1):

                    await asyncio.sleep(interval)

                    try:

                        measurement = await device.read()

                        values = measurement.values

                        errors = self.check_measurement(
                            values
                        )

                        if errors:

                            result["failed_samples"] += 1
                            result["errors"].extend(errors)

                            print(
                                f"LIVE SAMPLE {number}: "
                                "VALUE CHECK FAILED",
                                flush=True
                            )

                            continue

                        result["successful_samples"] += 1

                        result["measurements"].append({
                            "timestamp":
                                measurement.measured_at.isoformat(),

                            "response_ms":
                                measurement.response_ms,

                            "values":
                                dict(values)
                        })

                        print(
                            f"LIVE SAMPLE {number}: OK"
                            f" | PV={values.get('solar_power')} W"
                            f" | Grid={values.get('grid_power')} W"
                            f" | Load={values.get('load_power')} W"
                            f" | Battery={values.get('battery_power')} W"
                            f" | Voltage={values.get('battery_voltage')} V"
                            f" | Response={measurement.response_ms} ms",
                            flush=True
                        )

                    except Exception as error:

                        result["failed_samples"] += 1

                        result["errors"].append(
                            type(error).__name__
                        )

                        print(
                            f"LIVE SAMPLE {number}: FAILED"
                            + " | "
                            + type(error).__name__,
                            flush=True
                        )

                if (
                    result["successful_samples"] == samples
                    and result["failed_samples"] == 0
                ):

                    result["status"] = "passed"

                    print(
                        "LIVE DEVICE TEST COMPLETE: ALL PASSED",
                        flush=True
                    )

                else:

                    result["status"] = "failed"

                    print(
                        "LIVE DEVICE TEST COMPLETE: FAILED",
                        flush=True
                    )

            except Exception as error:

                result["status"] = "failed"

                result["errors"].append(
                    type(error).__name__
                )

                print(
                    "LIVE DEVICE TEST ERROR: "
                    + type(error).__name__,
                    flush=True
                )

            finally:

                try:

                    if device is not None:

                        await device.disconnect()

                finally:

                    try:

                        if gateway is not None:

                            await gateway.disconnect()

                    finally:

                        try:

                            if provider is not None:

                                await provider.close()

                        finally:

                            self.running = False
                            self.last_result = result

                            print(
                                "LIVE TEST SUMMARY"
                                f" | Status={result['status']}"
                                f" | Passed={result['successful_samples']}"
                                f" | Failed={result['failed_samples']}",
                                flush=True
                            )

            return result


live_device_test = LiveDeviceTest()
