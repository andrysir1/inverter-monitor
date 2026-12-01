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

    await poller.start()

    try:
        yield

    finally:
        await poller.stop()
        await database.close()


app = FastAPI(
    title="Inverter Monitor",
    version="0.11.0",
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
