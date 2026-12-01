import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.poller import poller
from app.database import database


@asynccontextmanager
async def lifespan(app: FastAPI):

    print("Inverter Monitor starting", flush=True)

    await poller.start()

    try:
        try:
            await database.connect()

            for _ in range(30):
                if poller.latest is not None:
                    break

                await asyncio.sleep(1)

            if poller.latest is None:
                raise RuntimeError(
                    "No inverter data available"
                )

            await database.save(poller.latest)

            print("Database test write: OK", flush=True)

            count = await database.count()

            print(
                f"Database records: {count}",
                flush=True
            )

        except Exception as error:
            print(
                "Database test error:",
                type(error).__name__,
                flush=True
            )

        yield

    finally:
        await poller.stop()
        await database.close()


app = FastAPI(
    title="Inverter Monitor",
    version="0.5.0",
    lifespan=lifespan
)


@app.get("/")
def home():
    return {
        "application": "Inverter Monitor",
        "status": "online",
        "version": "0.5.0"
    }


@app.get("/health")
def health():
    return {"status": "ok"}
