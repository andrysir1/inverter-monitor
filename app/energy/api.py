from datetime import date

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query
)

from fastapi.responses import JSONResponse
from fastapi.encoders import jsonable_encoder

from app.security import require_user
from app.energy.reader import energy_reader


router = APIRouter(
    prefix="/api/temporary/energy",
    tags=["Energy statistics"],
    dependencies=[Depends(require_user)]
)


def build_response(data):

    return JSONResponse(
        content=jsonable_encoder(data),
        headers={
            "Cache-Control": "no-store"
        }
    )


@router.get("/daily")
async def daily_statistics(
    selected_date: date | None = Query(
        default=None,
        alias="date"
    )
):

    try:

        result = await energy_reader.daily(
            selected_date
        )

        return build_response(result)

    except Exception as error:

        print(
            "Daily energy API error: "
            + type(error).__name__,
            flush=True
        )

        raise HTTPException(
            status_code=503,
            detail="Daily statistics unavailable"
        ) from None


@router.get("/monthly")
async def monthly_statistics(
    year: int | None = Query(
        default=None,
        ge=2000,
        le=2100
    ),
    month: int | None = Query(
        default=None,
        ge=1,
        le=12
    )
):

    if (year is None) != (month is None):

        raise HTTPException(
            status_code=422,
            detail="Specify both year and month"
        )

    try:

        result = await energy_reader.monthly(
            year=year,
            month=month
        )

        return build_response(result)

    except Exception as error:

        print(
            "Monthly energy API error: "
            + type(error).__name__,
            flush=True
        )

        raise HTTPException(
            status_code=503,
            detail="Monthly statistics unavailable"
        ) from None


@router.get("/capabilities")
async def energy_capabilities():

    return build_response({
        "api_version": "1.0.0",
        "reader_version":
            energy_reader.reader_version,
        "capabilities":
            energy_reader.get_capabilities()
    })
