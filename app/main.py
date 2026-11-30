from fastapi import FastAPI

app = FastAPI(
    title="Inverter Monitor",
    version="0.1.0"
)


@app.get("/")
def home():
    return {
        "application": "Inverter Monitor",
        "status": "online",
        "version": "0.1.0"
    }


@app.get("/health")
def health():
    return {"status": "ok"}
