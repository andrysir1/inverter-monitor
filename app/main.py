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


def initialize_protocols():

    from app.protocols.loader import protocol_loader

    protocols = protocol_loader.load()

    if not protocols:

        raise RuntimeError(
            "No enabled protocols"
        )

    for info in protocols:

        print(
            "Available protocol:",
            info["protocol_id"],
            "| Name:",
            info["protocol_name"],
            "| Version:",
            info["protocol_version"],
            flush=True
        )

    return protocol_loader


def test_protocol_matching(
    candidates,
    protocol_loader
):

    if not candidates:

        raise RuntimeError(
            "No matching device profiles"
        )

    for candidate in candidates:

        profile = profile_loader.get_profile(
            candidate["profile_id"]
        )

        if profile is None:

            raise RuntimeError(
                "Device profile missing"
            )

        protocol = protocol_loader.get_protocol(
            profile["protocol"]
        )

        print(
            "Profile protocol:",
            profile["profile_id"],
            "->",
            protocol.protocol_id,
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
                "Non-read command rejected"
            )

        print(
            "Universal command:",
            command.operation,
            "| Protocol:",
            command.protocol_id,
            "| Payload:",
            command.payload.hex(" ").upper(),
            flush=True
        )

    print(
        "Universal command test: OK",
        flush=True
    )


@asynccontextmanager
async def lifespan(app: FastAPI):

    print("Inverter Monitor starting", flush=True)

    try:

        await database.connect()

        await settings.create_tables()
        await users.create_tables()

        count = await database.count()

        print(
            f"Existing database records: {count}",
            flush=True
        )

        print(
            "User settings initialized: OK",
            flush=True
        )

        print(
            "User accounts initialized: OK",
            flush=True
        )

    except Exception as error:

        print(
            "Database startup error:",
            type(error).__name__,
            flush=True
        )

    protocol_loader = None

    try:

        protocol_loader = initialize_protocols()

    except Exception as error:

        print(
            "Protocol library error:",
            type(error).__name__,
            str(error),
            flush=True
        )

    candidates = []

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
                "Profile candidate:",
                candidate["profile_id"],
                "| Protocol:",
                candidate["protocol"],
                "| Score:",
                candidate["score"],
                flush=True
            )

        if candidates:

            print(
                "Profile matching test: OK",
                flush=True
            )

        else:

            print(
                "Profile matching test: NO MATCH",
                flush=True
            )

    except Exception as error:

        print(
            "Profile library error:",
            type(error).__name__,
            str(error),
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
                "Universal protocol test error:",
                type(error).__name__,
                str(error),
                flush=True
            )

    await poller.start()

    try:

        yield

    finally:

        await poller.stop()
        await database.close()


app = FastAPI(
    title="Inverter Monitor",
    version="0.12.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None
)


@app.get("/")
def home(user=Depends(require_user)):

    return dashboard_page()


@app.get("/health")
def health():

    return {"status": "ok"}


@app.get("/api/temporary/live")
async def temporary_live(
    user=Depends(require_user)
):

    if poller.latest is None:

        raise HTTPException(
            status_code=503,
            detail="Waiting for inverter data"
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

    data = {
        field: poller.latest.get(field)
        for field in fields
    }

    return JSONResponse(
        content=jsonable_encoder(data),
        headers={"Cache-Control": "no-store"}
    )


@app.get("/api/temporary/statistics")
async def temporary_statistics(
    user=Depends(require_user)
):

    try:

        result = await statistics.today()

    except Exception as error:

        print(
            "Statistics error:",
            type(error).__name__,
            flush=True
        )

        raise HTTPException(
            status_code=503,
            detail="Statistics unavailable"
        )

    return JSONResponse(
        content=jsonable_encoder(result),
        headers={"Cache-Control": "no-store"}
    )
