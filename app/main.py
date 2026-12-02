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


def initialize_transports():

    from app.transports.loader import transport_loader

    count = transport_loader.load()

    if count == 0:
        raise RuntimeError(
            "No transports loaded"
        )

    for transport in transport_loader.list_transports():

        print(
            "Available transport: "
            + transport["transport_id"],
            flush=True
        )

    print(
        "Transport registry initialization: OK",
        flush=True
    )

    return transport_loader


async def test_transports(transport_loader):

    from app.transports.base import (
        TransportEndpoint,
        TransportCapabilityError
    )

    first = None
    second = None
    insecure = None

    try:

        candidates = transport_loader.find_transports(
            "https"
        )

        if not candidates:

            raise RuntimeError(
                "HTTPS transport missing"
            )

        transport_id = candidates[0]["transport_id"]

        print(
            "HTTPS transport matching test: OK",
            flush=True
        )

        first_endpoint = TransportEndpoint(

            transport_id=transport_id,

            endpoint_id="test_endpoint_1",

            parameters={
                "url": "https://web.dessmonitor.com/public/"
            }
        )

        second_endpoint = TransportEndpoint(

            transport_id=transport_id,

            endpoint_id="test_endpoint_2",

            parameters={
                "url": "https://web.dessmonitor.com/public/"
            }
        )

        first = transport_loader.create_transport(
            first_endpoint
        )

        second = transport_loader.create_transport(
            second_endpoint
        )

        if first is second:

            raise RuntimeError(
                "Transport instances shared"
            )

        if first.lock is second.lock:

            raise RuntimeError(
                "Transport locks shared"
            )

        await first.connect()

        await second.connect()

        if (
            first.client is None
            or second.client is None
            or first.client is second.client
        ):

            raise RuntimeError(
                "Transport client isolation failed"
            )

        print(
            "Transport instance isolation test: OK",
            flush=True
        )

        config = transport_loader.get_transport_config(
            transport_id
        )

        info = first.get_transport_info()

        for field in [
            "transport_id",
            "transport_name",
            "transport_version"
        ]:

            if info[field] != config[field]:

                raise RuntimeError(
                    "Transport configuration mismatch"
                )

        print(
            "Transport configuration test: OK",
            flush=True
        )

        insecure_endpoint = TransportEndpoint(

            transport_id=transport_id,

            endpoint_id="insecure_test",

            parameters={
                "url": "http://web.dessmonitor.com/public/"
            }
        )

        try:

            insecure = transport_loader.create_transport(
                insecure_endpoint
            )

        except TransportCapabilityError:

            print(
                "Unencrypted HTTP blocking test: OK",
                flush=True
            )

        else:

            raise RuntimeError(
                "Unencrypted HTTP was not blocked"
            )

        result = await first.test_connection()

        if result.get("reachable") is not True:

            raise RuntimeError(
                "HTTPS endpoint unreachable"
            )

        if result.get("encrypted") is not True:

            raise RuntimeError(
                "HTTPS encryption missing"
            )

        print(
            "HTTPS connection test: OK"
            + " | HTTP status: "
            + str(result.get("status_code"))
            + " | Response: "
            + str(result.get("elapsed_ms"))
            + " ms",
            flush=True
        )

        print(
            "Transport adapter initialization test: OK",
            flush=True
        )

    finally:

        for transport in [
            first,
            second,
            insecure
        ]:

            if transport is not None:

                try:

                    await transport.disconnect()

                except Exception as error:

                    print(
                        "Transport cleanup error: "
                        + type(error).__name__,
                        flush=True
                    )


def initialize_clouds():

    from app.clouds.loader import cloud_loader

    count = cloud_loader.load()

    if count == 0:

        raise RuntimeError(
            "No cloud providers loaded"
        )

    providers = cloud_loader.list_providers(
        available_only=False
    )

    for provider in providers:

        print(
            "Available cloud adapter: "
            + provider["provider_id"],
            flush=True
        )

    print(
        "Cloud registry initialization: OK",
        flush=True
    )

    return cloud_loader


async def test_cloud_instances(cloud_loader):

    first = None
    second = None

    try:

        first = cloud_loader.create_provider(
            "dessmonitor",
            username="test_account_1"
        )

        second = cloud_loader.create_provider(
            "dessmonitor",
            username="test_account_2"
        )

        if first is second:

            raise RuntimeError(
                "Cloud instances are shared"
            )

        if first.username == second.username:

            raise RuntimeError(
                "Cloud account isolation failed"
            )

        if first.auth_lock is second.auth_lock:

            raise RuntimeError(
                "Cloud authentication lock shared"
            )

        if first.request_lock is second.request_lock:

            raise RuntimeError(
                "Cloud request lock shared"
            )

        if (
            first.token is not None
            or second.token is not None
        ):

            raise RuntimeError(
                "Unexpected cloud authorization"
            )

        config = cloud_loader.get_provider_config(
            "dessmonitor"
        )

        info = first.get_provider_info()

        for field in [
            "provider_id",
            "provider_name",
            "provider_version"
        ]:

            if info[field] != config[field]:

                raise RuntimeError(
                    "Cloud configuration mismatch"
                )

        print(
            "Cloud configuration test: OK",
            flush=True
        )

        print(
            "Cloud instance isolation test: OK",
            flush=True
        )

        print(
            "Cloud adapter initialization test: OK",
            flush=True
        )

    finally:

        if first is not None:
            await first.close()

        if second is not None:
            await second.close()


def initialize_protocols():

    from app.protocols.loader import protocol_loader

    count = protocol_loader.load()

    if count == 0:

        raise RuntimeError(
            "No protocols loaded"
        )

    for protocol in protocol_loader.list_protocols():

        print(
            "Available protocol: "
            + protocol["protocol_id"],
            flush=True
        )

    return protocol_loader


def test_protocol_matching(
    candidates,
    protocol_loader
):

    for candidate in candidates:

        profile = profile_loader.get_profile(
            candidate["profile_id"]
        )

        protocol = protocol_loader.get_protocol(
            profile["protocol"]
        )

        if protocol is None:

            raise RuntimeError(
                "Profile protocol missing"
            )

        print(
            "Profile protocol match: "
            + candidate["profile_id"]
            + " -> "
            + protocol.protocol_id,
            flush=True
        )

    print(
        "Protocol matching test: OK",
        flush=True
    )


def test_universal_command(
    candidate,
    protocol_loader
):

    profile = profile_loader.get_profile(
        candidate["profile_id"]
    )

    protocol = protocol_loader.get_protocol(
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

        raise RuntimeError(
            "No read commands generated"
        )

    for command in commands:

        protocol.validate_command(
            command,
            connection,
            profile
        )

        if command.read_only is not True:

            raise RuntimeError(
                "Unsafe test command"
            )

        print(
            "Universal command: "
            + command.operation
            + " | "
            + command.protocol_id
            + " | "
            + command.payload.hex(" ").upper(),
            flush=True
        )

    print(
        "Universal command test: OK",
        flush=True
    )


@asynccontextmanager
async def lifespan(app: FastAPI):

    print(
        "Inverter Monitor v0.14.0 starting",
        flush=True
    )

    try:

        await database.connect()

        await settings.create_tables()

        await users.create_tables()

        count = await database.count()

        print(
            f"Database connected. Existing records: {count}",
            flush=True
        )

    except Exception as error:

        print(
            "Database initialization error: "
            + type(error).__name__,
            flush=True
        )

    try:

        transport_loader = initialize_transports()

        await test_transports(
            transport_loader
        )

    except Exception as error:

        print(
            "Transport initialization error: "
            + type(error).__name__,
            flush=True
        )

    try:

        cloud_loader = initialize_clouds()

        await test_cloud_instances(
            cloud_loader
        )

    except Exception as error:

        print(
            "Cloud initialization error: "
            + type(error).__name__,
            flush=True
        )

    protocol_loader = None

    candidates = []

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

        if candidates:

            print(
                "Profile matching test: OK",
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
                candidates,
                protocol_loader
            )

            test_universal_command(
                candidates[0],
                protocol_loader
            )

        except Exception as error:

            print(
                "Universal protocol test error: "
                + type(error).__name__,
                flush=True
            )

    try:

        await poller.start()

        yield

    finally:

        await poller.stop()

        await database.close()

        print(
            "Inverter Monitor stopped",
            flush=True
        )


app = FastAPI(

    title="Inverter Monitor",

    version="0.14.0",

    lifespan=lifespan,

    docs_url=None,

    redoc_url=None,

    openapi_url=None
)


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

    latest = poller.latest

    if latest is None:

        raise HTTPException(
            status_code=503,
            detail="Measurements not available"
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
        field: latest.get(field)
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

        return JSONResponse(

            content=jsonable_encoder(result),

            headers={
                "Cache-Control": "no-store"
            }
        )

    except Exception:

        raise HTTPException(
            status_code=503,
            detail="Statistics temporarily unavailable"
        ) from None
