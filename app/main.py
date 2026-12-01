from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.poller import poller


@asynccontextmanager
async def lifespan(app: FastAPI):

    print("Inverter Monitor starting", flush=True)

    await poller.start()

    try:
        yield
    finally:
        await poller.stop()


app = FastAPI(
    title="Inverter Monitor",
    version="0.4.0",
    lifespan=lifespan
)


@app.get("/")
def home():
    return {
        "application": "Inverter Monitor",
        "status": "online",
        "version": "0.4.0"
    }


@app.get("/health")
def health():
    return {"status": "ok"}
