from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.poller import poller
from app.database import database


@asynccontextmanager
async def lifespan(app: FastAPI):

    print("Inverter Monitor starting", flush=True)

    try:
        await database.connect()

        count = await database.count()

        print(
            f"Existing database records: {count}",
            flush=True
        )

    except Exception as error:
        print(
            "Database startup error:",
            type(error).__name__,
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
    version="0.6.0",
    lifespan=lifespan
)


@app.get("/")
def home():
    return {
        "application": "Inverter Monitor",
        "status": "online",
        "version": "0.6.0"
    }


@app.get("/health")
def health():
    return {"status": "ok"}
