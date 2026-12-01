import json
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.dess import dess
from app.modbus import modbus


@asynccontextmanager
async def lifespan(app: FastAPI):

    try:
        result = await dess.test_connection()

        print("DESS connection: OK", flush=True)

        print(
            "Expires in:",
            result["expires_in"],
            "seconds",
            flush=True
        )

        print("Starting Modbus test", flush=True)

        data = await modbus.read()

        print("Modbus read: OK", flush=True)

        print(
            json.dumps(
                data,
                indent=2,
                ensure_ascii=False
            ),
            flush=True
        )

    except Exception as error:
        print(
            "Inverter test error:",
            str(error),
            flush=True
        )

    yield


app = FastAPI(
    title="Inverter Monitor",
    version="0.3.0",
    lifespan=lifespan
)


@app.get("/")
def home():
    return {
        "application": "Inverter Monitor",
        "status": "online",
        "version": "0.3.0"
    }


@app.get("/health")
def health():
    return {"status": "ok"}
