from contextlib import asynccontextmanager

from fastapi import FastAPI
from app.dess import dess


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
    except Exception as error:
        print(
            "DESS connection error:",
            str(error),
            flush=True
        )

    yield


app = FastAPI(
    title="Inverter Monitor",
    version="0.2.0",
    lifespan=lifespan
)


@app.get("/")
def home():
    return {
        "application": "Inverter Monitor",
        "status": "online",
        "version": "0.2.0"
    }


@app.get("/health")
def health():
    return {"status": "ok"}
