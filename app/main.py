import asyncio

from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException
from fastapi.responses import JSONResponse
from fastapi.encoders import jsonable_encoder

from app.poller import poller
from app.database import database
from app.settings import settings
from app.users import users
from app.statistics import statistics
from app.security import require_user
from app.dashboard import dashboard_page
from app.profile_loader import profile_loader
from app.energy.api import router as energy_router


def initialize_transports():

    from app.transports.loader import transport_loader

    count = transport_loader.load()

    if count < 1:
        raise RuntimeError("No transports loaded")

    for transport in transport_loader.list_transports():
        print(
            "Available transport: "
            + transport["transport_id"],
            flush=True
        )

    return transport_loader


async def test_transports(loader):

    from app.transports.base import (
        TransportEndpoint,
        TransportCapabilityError
    )

    candidates = loader.find_transports("https")

    if not candidates:
        raise RuntimeError("HTTPS transport missing")

    print("HTTPS transport matching: OK", flush=True)

    first = None
    second = None

    try:

        first = loader.create_transport(
            TransportEndpoint(
                transport_id="http",
                endpoint_id="test_transport_1",
                parameters={
                    "url":
                    "https://web.dessmonitor.com/public/"
                }
            )
        )

        second = loader.create_transport(
            TransportEndpoint(
                transport_id="http",
                endpoint_id="test_transport_2",
                parameters={
                    "url":
                    "https://web.dessmonitor.com/public/"
                }
            )
        )

        if first is second:
            raise RuntimeError("Transport isolation failed")

        if first.lock is second.lock:
            raise RuntimeError("Transport lock isolation failed")

        await first.connect()
        await second.connect()

        if first.client is second.client:
            raise RuntimeError("Transport client isolation failed")

        print("Transport instance isolation: OK", flush=True)

        config = loader.get_transport_config("http")

        if config["transport_id"] != first.transport_id:
            raise RuntimeError("Transport configuration mismatch")

        print("Transport configuration: OK", flush=True)

        try:
            loader.create_transport(
                TransportEndpoint(
                    transport_id="http",
                    endpoint_id="insecure_test",
                    parameters={
                        "url":
                        "http://web.dessmonitor.com/public/"
                    }
                )
            )

        except TransportCapabilityError:
            print("Insecure HTTP blocking: OK", flush=True)

        else:
            raise RuntimeError("Insecure HTTP was not blocked")

        result = await first.test_connection()

        if not result.get("reachable"):
            raise RuntimeError("HTTPS endpoint unreachable")

        if not result.get("encrypted"):
            raise RuntimeError("HTTPS encryption missing")

        print("HTTPS connection test: OK", flush=True)

    finally:

        if first is not None:
            await first.disconnect()

        if second is not None:
            await second.disconnect()


def initialize_clouds():

    from app.clouds.loader import cloud_loader

    count = cloud_loader.load()

    if count < 1:
        raise RuntimeError("No cloud providers loaded")

    for provider in cloud_loader.list_providers(
        available_only=False
    ):
        print(
            "Available cloud provider: "
            + provider["provider_id"],
            flush=True
        )

    return cloud_loader


async def test_cloud_instances(loader):

    first = None
    second = None

    try:

        first = loader.create_provider(
            "dessmonitor",
            username="test_account_1"
        )

        second = loader.create_provider(
            "dessmonitor",
            username="test_account_2"
        )

        if first is second:
            raise RuntimeError("Cloud instance isolation failed")

        if first.username == second.username:
            raise RuntimeError("Cloud account isolation failed")

        if first.auth_lock is second.auth_lock:
            raise RuntimeError("Cloud auth lock isolation failed")

        if first.request_lock is second.request_lock:
            raise RuntimeError("Cloud request lock isolation failed")

        if first.token or second.token:
            raise RuntimeError("Unexpected cloud authorization")

        print("Cloud instance isolation: OK", flush=True)

        config = loader.get_provider_config("dessmonitor")

        if config["provider_id"] != first.provider_id:
            raise RuntimeError("Cloud configuration mismatch")

        print("Cloud configuration: OK", flush=True)

    finally:

        if first is not None:
            await first.close()

        if second is not None:
            await second.close()


def initialize_gateways():

    from app.gateways.loader import gateway_loader

    count = gateway_loader.load()

    if count < 1:
        raise RuntimeError("No gateway adapters loaded")

    for adapter in gateway_loader.list_adapters():
        print(
            "Available gateway adapter: "
            + adapter["gateway_adapter_id"],
            flush=True
        )

    return gateway_loader


async def test_gateways(loader, cloud_loader):

    from app.clouds.base import CloudDevice

    from app.gateways.base import (
        GatewayInfo,
        GatewayDevice,
        GatewayError,
        GatewayCapabilityError
    )

    candidates = loader.find_adapters(
        connection_mode="cloud",
        gateway_type="wifi"
    )

    if not any(
        item["gateway_adapter_id"] == "cloud"
        for item in candidates
    ):
        raise RuntimeError("Cloud Wi-Fi gateway adapter missing")

    print("Cloud Wi-Fi gateway matching: OK", flush=True)

    unknown_candidates = loader.find_adapters(
        connection_mode="cloud",
        gateway_type="unknown"
    )

    if not unknown_candidates:
        raise RuntimeError("Unknown gateway matching failed")

    print("Unknown gateway matching: OK", flush=True)

    provider = cloud_loader.create_provider(
        "dessmonitor",
        username="gateway_test_account"
    )

    first = None
    second = None

    try:

        first = loader.create_gateway(
            "cloud",
            GatewayInfo(
                gateway_id="test_gateway_1",
                gateway_type="wifi",
                provider_id="dessmonitor"
            ),
            provider=provider
        )

        second = loader.create_gateway(
            "cloud",
            GatewayInfo(
                gateway_id="test_gateway_2",
                gateway_type="wifi",
                provider_id="dessmonitor"
            ),
            provider=provider
        )

        if first is second:
            raise RuntimeError("Gateway instance isolation failed")

        if first.devices is second.devices:
            raise RuntimeError("Gateway device isolation failed")

        print("Gateway instance isolation: OK", flush=True)

        if first.provider is not second.provider:
            raise RuntimeError("Shared cloud provider test failed")

        print("Shared cloud provider: OK", flush=True)

        for number in [1, 2]:

            device_id = f"test_device_{number}"

            device = GatewayDevice(
                device_id=device_id,
                gateway_id="test_gateway_1",
                device_type="inverter",
                device_address=str(number)
            )

            cloud_device = CloudDevice(
                provider="dessmonitor",
                device_id=device_id,
                gateway_id="test_gateway_1",
                device_address=number
            )

            first.register_device(device, cloud_device)

        if len(first.get_registered_devices()) != 2:
            raise RuntimeError("Multiple gateway devices test failed")

        if second.get_registered_devices():
            raise RuntimeError("Gateway device separation failed")

        print("Multiple devices per gateway: OK", flush=True)

        try:
            second.register_device(
                GatewayDevice(
                    device_id="wrong_device",
                    gateway_id="test_gateway_1"
                ),
                CloudDevice(
                    provider="dessmonitor",
                    device_id="wrong_device",
                    gateway_id="test_gateway_1"
                )
            )

        except GatewayError:
            print("Gateway mismatch rejection: OK", flush=True)

        else:
            raise RuntimeError("Gateway mismatch was not rejected")

        try:
            first.register_device(
                GatewayDevice(
                    device_id="test_device_1",
                    gateway_id="test_gateway_1"
                ),
                CloudDevice(
                    provider="dessmonitor",
                    device_id="test_device_1",
                    gateway_id="test_gateway_1"
                )
            )

        except GatewayError:
            print("Duplicate device rejection: OK", flush=True)

        else:
            raise RuntimeError("Duplicate device was not rejected")

        try:
            loader.create_gateway(
                "cloud",
                GatewayInfo(
                    gateway_id="wrong_provider_gateway",
                    gateway_type="wifi",
                    provider_id="other_provider"
                ),
                provider=provider
            )

        except GatewayCapabilityError:
            print("Provider mismatch rejection: OK", flush=True)

        else:
            raise RuntimeError("Provider mismatch was not rejected")

        try:
            await first.exchange(
                GatewayDevice(
                    device_id="unregistered_device",
                    gateway_id="test_gateway_1"
                ),
                b"\x01"
            )

        except GatewayError:
            print("Unregistered device rejection: OK", flush=True)

        else:
            raise RuntimeError("Unregistered device was not rejected")

        info = await first.get_gateway_info()

        if info.gateway_id != "test_gateway_1":
            raise RuntimeError("Gateway information mismatch")

        if info.provider_id != "dessmonitor":
            raise RuntimeError("Gateway provider information mismatch")

        print("Gateway information: OK", flush=True)

        config = loader.get_adapter_config("cloud")

        if (
            config["gateway_adapter_id"]
            != first.gateway_adapter_id
        ):
            raise RuntimeError("Gateway configuration mismatch")

        print("Gateway configuration: OK", flush=True)

        if not first.unregister_device("test_device_1"):
            raise RuntimeError("Gateway device removal failed")

        if len(first.get_registered_devices()) != 1:
            raise RuntimeError("Gateway device removal mismatch")

        print("Gateway device removal: OK", flush=True)

        if provider.token:
            raise RuntimeError("Unexpected test authorization")

        print("GATEWAY TEST COMPLETE: ALL PASSED", flush=True)

    finally:

        if first is not None:
            await first.disconnect()

        if second is not None:
            await second.disconnect()

        await provider.close()


def initialize_protocols():

    from app.protocols.loader import protocol_loader

    protocols = protocol_loader.load()

    if not protocols:
        raise RuntimeError("No protocols loaded")

    for protocol in protocols:
        print(
            "Available protocol: "
            + protocol["protocol_id"],
            flush=True
        )

    print("Protocol initialization: OK", flush=True)

    return protocol_loader


def test_protocol_matching(loader, candidates):

    for candidate in candidates:

        protocol = loader.get_protocol(
            candidate["protocol"]
        )

        print(
            "Profile protocol matching: "
            + candidate["profile_id"]
            + " -> "
            + protocol.protocol_id
            + " | OK",
            flush=True
        )


def test_universal_command(loader, candidates):

    if not candidates:
        raise RuntimeError("No device profile candidates")

    profile = profile_loader.get_profile(
        candidates[0]["profile_id"]
    )

    protocol = loader.get_protocol(
        profile["protocol"]
    )

    connection = {
        "device_address": 1
    }

    commands = protocol.build_read_commands(
        connection,
        profile
    )

    if not commands:
        raise RuntimeError("No protocol commands generated")

    for command in commands:

        protocol.validate_command(
            command,
            connection,
            profile
        )

        if command.read_only is not True:
            raise RuntimeError("Unsafe test command")

        print(
            "Universal command: "
            + command.protocol_id
            + " | "
            + command.operation
            + " | "
            + command.payload.hex(" ").upper(),
            flush=True
        )

    print("Universal command validation: OK", flush=True)


def initialize_devices():

    from app.devices.loader import device_loader

    if device_loader.load() < 1:
        raise RuntimeError("No device adapters loaded")

    print("Device initialization: OK", flush=True)

    return device_loader


async def test_devices(
    loader,
    cloud_loader,
    gateway_loader,
    protocol_loader
):

    from dataclasses import replace
    from unittest.mock import AsyncMock

    from app.devices.base import (
        DeviceInfo,
        DeviceConnection,
        DeviceCapabilityError,
        DeviceOwnershipError,
        DeviceCompatibilityError
    )

    from app.clouds.base import CloudDevice

    from app.gateways.base import (
        GatewayInfo,
        GatewayDevice
    )

    def check(condition, message):

        if not condition:
            raise RuntimeError(message)

    candidates = loader.find_adapters(
        device_type="hybrid_inverter",
        connection_mode="cloud",
        connection_route="cloud_direct",
        available_only=False
    )

    check(
        any(
            x["device_adapter_id"] == "profiled"
            for x in candidates
        ),
        "Device matching failed"
    )

    check(
        not loader.list_adapters(),
        "Development adapter exposed"
    )

    print("Device matching and availability: OK", flush=True)

    profile = profile_loader.get_profile(
        "anenji_4_2kw_24v"
    )

    protocol = protocol_loader.get_protocol(
        profile["protocol"]
    )

    providers = []
    devices = []
    gateway = None

    try:

        for number in (1, 2):

            provider = cloud_loader.create_provider(
                "dessmonitor",
                username=f"device_test_{number}"
            )

            providers.append(provider)

            provider.authenticate = AsyncMock(
                return_value=None
            )

            provider.exchange = AsyncMock(
                side_effect=RuntimeError(
                    "Unexpected exchange"
                )
            )

            info = DeviceInfo(
                device_id=f"test_internal_{number}",
                user_id=f"test_user_{number}",
                device_type="hybrid_inverter",
                profile_id=profile["profile_id"],
                profile_version=profile.get("version"),
                protocol_id=protocol.protocol_id
            )

            connection = DeviceConnection(
                connection_id=f"test_connection_{number}",
                device_id=info.device_id,
                user_id=info.user_id,
                connection_mode="cloud",
                provider_id="dessmonitor",
                cloud_account_id=f"test_account_{number}",
                external_device_id="test_external",
                device_address="1",
                device_code="2376"
            )

            external = CloudDevice(
                provider="dessmonitor",
                device_id="test_external",
                device_address=1,
                device_code=2376
            )

            params = dict(
                profile=profile,
                protocol=protocol,
                provider=provider,
                cloud_device=external
            )

            device = loader.create_device(
                "profiled",
                info,
                connection,
                info.user_id,
                internal_test=True,
                **params
            )

            devices.append(device)

            try:
                loader.create_device(
                    "profiled",
                    info,
                    connection,
                    "other_user",
                    internal_test=True,
                    **params
                )

            except DeviceOwnershipError:
                pass

            else:
                raise RuntimeError("Foreign user accepted")

            try:
                loader.create_device(
                    "profiled",
                    info,
                    connection,
                    info.user_id,
                    **params
                )

            except DeviceCapabilityError:
                pass

            else:
                raise RuntimeError("Development adapter accessible")

            try:
                loader.create_device(
                    "profiled",
                    info,
                    replace(
                        connection,
                        device_address="2"
                    ),
                    info.user_id,
                    internal_test=True,
                    **params
                )

            except DeviceCapabilityError:
                pass

            else:
                raise RuntimeError("Address mismatch accepted")

        first, second = devices

        check(
            first is not second
            and first.lock is not second.lock
            and first.provider is not second.provider,
            "Device isolation failed"
        )

        print(
            "Device isolation and ownership checks: OK",
            flush=True
        )

        commands = first.build_read_commands()

        check(
            len(commands) == 1
            and commands[0].read_only is True,
            "Unexpected read commands"
        )

        check(
            commands[0].payload.hex().upper()
            == "010300C9001FD43C",
            "Unexpected Modbus command"
        )

        try:
            await first._exchange(
                replace(
                    commands[0],
                    read_only=False
                )
            )

        except DeviceCapabilityError:
            pass

        else:
            raise RuntimeError("Write command accepted")

        try:
            await first.execute_control("test", {})

        except DeviceCapabilityError:
            pass

        else:
            raise RuntimeError("Control accepted")

        try:
            await first.read()

        except DeviceCompatibilityError:
            pass

        else:
            raise RuntimeError("Unverified reading accepted")

        check(
            providers[0].exchange.await_count == 0,
            "Unexpected exchange"
        )

        print(
            "Read command and control blocking: OK",
            flush=True
        )

        registers = {
            201: 3,
            202: 2450,
            203: 5000,
            205: 2300,
            207: 5000,
            210: 2300,
            212: 5000,
            213: 400,
            215: 267,
            216: 40,
            217: 100,
            219: 1000,
            220: 60,
            223: 600,
            225: 10,
            226: 20,
            227: 25
        }

        frame = bytes([1, 3, 62]) + b"".join(
            registers.get(i, 0).to_bytes(2, "big")
            for i in range(201, 232)
        )

        crc = 0xFFFF

        for byte in frame:

            crc ^= byte

            for _ in range(8):

                crc = (
                    (crc >> 1)
                    ^ (0xA001 if crc & 1 else 0)
                )

        frame += crc.to_bytes(2, "little")

        providers[0].exchange.side_effect = None
        providers[0].exchange.return_value = frame

        result = await first.verify()

        check(
            result.compatible,
            "Synthetic verification failed"
        )

        measurement = await first.read()

        check(
            measurement.user_id == first.device.user_id
            and measurement.device_id == first.device.device_id
            and measurement.values.get("load_power") == 400
            and measurement.values.get("solar_power") == 600,
            "Synthetic measurement mismatch"
        )

        check(
            not (await second.get_status()).verified
            and providers[1].exchange.await_count == 0,
            "Device state leaked"
        )

        print(
            "Synthetic direct verification and reading: OK",
            flush=True
        )

        gateway = gateway_loader.create_gateway(
            "cloud",
            GatewayInfo(
                gateway_id="test_gateway",
                gateway_type="wifi",
                provider_id="dessmonitor"
            ),
            provider=providers[0]
        )

        gateway_device = GatewayDevice(
            device_id="test_external",
            gateway_id="test_gateway",
            device_address="1",
            device_code="2376"
        )

        cloud_device = replace(
            first.cloud_device,
            gateway_id="test_gateway"
        )

        gateway.register_device(
            gateway_device,
            cloud_device
        )

        routed = loader.create_device(
            "profiled",
            first.device,
            replace(
                first.connection,
                gateway_id="test_gateway",
                gateway_adapter_id="cloud"
            ),
            first.device.user_id,
            internal_test=True,
            profile=profile,
            protocol=protocol,
            gateway=gateway,
            gateway_device=gateway_device
        )

        devices.append(routed)

        check(
            (await routed.verify()).compatible,
            "Gateway verification failed"
        )

        check(
            (await routed.read()).values
            == measurement.values,
            "Gateway reading mismatch"
        )

        print(
            "Synthetic gateway verification and reading: OK",
            flush=True
        )

        providers[0].exchange.return_value = (
            frame[:-1] + bytes([frame[-1] ^ 1])
        )

        check(
            not (await routed.verify()).compatible,
            "Invalid CRC accepted"
        )

        print("Invalid response rejection: OK", flush=True)

        print(
            "DEVICE TEST COMPLETE: ALL PASSED",
            flush=True
        )

    finally:

        for device in devices:
            await device.disconnect()

        if gateway is not None:
            await gateway.disconnect()

        for provider in providers:
            await provider.close()


async def run_device_manager_test():

    print(
        "Preparing device manager test",
        flush=True
    )

    try:

        from app.devices.manager_test import (
            device_manager_test
        )

        result = await asyncio.wait_for(
            device_manager_test.run(),
            timeout=30
        )

        if result.get("status") == "passed":

            print(
                "DEVICE MANAGER STARTUP TEST: PASSED",
                flush=True
            )

            return True

        print(
            "DEVICE MANAGER STARTUP TEST: REVIEW REQUIRED",
            flush=True
        )

        return False

    except asyncio.TimeoutError:

        print(
            "DEVICE MANAGER STARTUP TEST: TIMEOUT",
            flush=True
        )

        return False

    except Exception as error:

        print(
            "DEVICE MANAGER STARTUP TEST ERROR: "
            + type(error).__name__,
            flush=True
        )

        return False


async def run_live_device_test():

    from app.devices.live_test import live_device_test

    print(
        "Preparing real inverter test",
        flush=True
    )

    try:

        result = await asyncio.wait_for(
            live_device_test.run(
                samples=3,
                interval=10
            ),
            timeout=120
        )

        if result.get("status") == "passed":

            print(
                "REAL INVERTER TEST: PASSED",
                flush=True
            )

            return True

        print(
            "REAL INVERTER TEST: FAILED",
            flush=True
        )

        return False

    except asyncio.TimeoutError:

        print(
            "REAL INVERTER TEST: TIMEOUT",
            flush=True
        )

        return False

    except Exception as error:

        print(
            "REAL INVERTER TEST ERROR: "
            + type(error).__name__,
            flush=True
        )

        return False


async def run_device_storage_test():

    try:
        from app.devices.storage_test import device_storage_test

        result = await asyncio.wait_for(
            device_storage_test.run(),
            timeout=60
        )

        if result.get("status") == "passed":
            print("DEVICE STORAGE STARTUP TEST: PASSED", flush=True)
            return True

        print("DEVICE STORAGE STARTUP TEST: REVIEW REQUIRED", flush=True)

    except asyncio.TimeoutError:
        print("DEVICE STORAGE STARTUP TEST: TIMEOUT", flush=True)

    except Exception as error:
        print(
            "DEVICE STORAGE STARTUP TEST ERROR: "
            + type(error).__name__,
            flush=True
        )

    return False


@asynccontextmanager
async def lifespan(app: FastAPI):

    print(
        "Inverter Monitor v0.21.0 starting",
        flush=True
    )

    transport_loader = None
    cloud_loader = None
    gateway_loader = None
    protocol_loader = None

    candidates = []

    device_tests_passed = False

    try:

        await database.connect()

        await settings.create_tables()

        await users.create_tables()

        count = await database.count()

        print(
            f"Database connected | Records: {count}",
            flush=True
        )

    except Exception as error:

        print(
            "Database initialization error: "
            + type(error).__name__,
            flush=True
        )

    await run_device_storage_test()

    try:

        transport_loader = initialize_transports()

        await test_transports(transport_loader)

    except Exception as error:

        print(
            "Transport initialization error: "
            + type(error).__name__,
            flush=True
        )

    try:

        cloud_loader = initialize_clouds()

        await test_cloud_instances(cloud_loader)

    except Exception as error:

        print(
            "Cloud initialization error: "
            + type(error).__name__,
            flush=True
        )

    try:

        gateway_loader = initialize_gateways()

        if cloud_loader is None:
            raise RuntimeError("Cloud loader unavailable")

        await test_gateways(
            gateway_loader,
            cloud_loader
        )

    except Exception as error:

        print(
            "Gateway initialization error: "
            + type(error).__name__,
            flush=True
        )

    try:

        protocol_loader = initialize_protocols()

    except Exception as error:

        print(
            "Protocol initialization error: "
            + type(error).__name__,
            flush=True
        )

    try:

        profile_loader.load()

        candidates = profile_loader.find_candidates(
            provider="dessmonitor",
            device_code=2376,
            manufacturer="ANENJI",
            model="4.2 kW 24 V"
        )

        for candidate in candidates:

            print(
                "Profile candidate: "
                + candidate["profile_id"]
                + " | Score: "
                + str(candidate["score"]),
                flush=True
            )

    except Exception as error:

        print(
            "Profile initialization error: "
            + type(error).__name__,
            flush=True
        )

    if protocol_loader is not None and candidates:

        try:

            test_protocol_matching(
                protocol_loader,
                candidates
            )

            test_universal_command(
                protocol_loader,
                candidates
            )

        except Exception as error:

            print(
                "Protocol test error: "
                + type(error).__name__,
                flush=True
            )

    try:

        device_loader = initialize_devices()

        if (
            cloud_loader is None
            or gateway_loader is None
            or protocol_loader is None
        ):

            raise RuntimeError(
                "Device test dependencies unavailable"
            )

        await test_devices(
            device_loader,
            cloud_loader,
            gateway_loader,
            protocol_loader
        )

        device_tests_passed = True

    except Exception as error:

        print(
            "Device test error: "
            + type(error).__name__,
            flush=True
        )

    await run_device_manager_test()

    if device_tests_passed:

        try:

            print(
                "Legacy poller not started yet",
                flush=True
            )

            await run_live_device_test()

        except Exception as error:

            print(
                "Live test initialization error: "
                + type(error).__name__,
                flush=True
            )

    else:

        print(
            "Live device test skipped: "
            "synthetic tests not passed",
            flush=True
        )

    print(
        "Starting legacy monitoring",
        flush=True
    )

    energy_worker = None

    try:

        await poller.start()

        try:
            from app.energy.worker import energy_worker

            await energy_worker.initialize()
            await energy_worker.start()
            print("ENERGY WORKER STARTED", flush=True)

        except Exception as error:
            print(
                "Energy worker startup error: "
                + type(error).__name__,
                flush=True
            )

        yield

    finally:

        try:
            if energy_worker is not None:
                await energy_worker.stop()
        finally:
            try:
                await poller.stop()
            finally:
                await database.close()

        print(
            "Inverter Monitor stopped",
            flush=True
        )


app = FastAPI(
    title="Inverter Monitor",
    version="0.21.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None
)


app.include_router(energy_router)


@app.get("/")
async def dashboard(
    user=Depends(require_user)
):

    return dashboard_page()


@app.get("/health")
async def health():

    return {
        "status": "ok"
    }


@app.get("/api/temporary/live")
async def temporary_live(
    user=Depends(require_user)
):

    if not poller.latest:

        raise HTTPException(
            status_code=503,
            detail="Live data unavailable"
        )

    fields = [
        "timestamp",
        "operating_mode",
        "grid_voltage",
        "grid_power",
        "output_voltage",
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
        "inverter_temperature",
        "dc_temperature"
    ]

    result = {
        field: poller.latest.get(field)
        for field in fields
    }

    return JSONResponse(
        content=jsonable_encoder(result),
        headers={
            "Cache-Control": "no-store"
        }
    )


@app.get("/api/temporary/statistics")
async def temporary_statistics(
    user=Depends(require_user)
):

    try:

        result = await statistics.today()

    except Exception:

        raise HTTPException(
            status_code=503,
            detail="Statistics unavailable"
        ) from None

    return JSONResponse(
        content=jsonable_encoder(result),
        headers={
            "Cache-Control": "no-store"
        }
    )
