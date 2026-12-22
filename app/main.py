from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from app.data import RESTAURANTS, load
from app.eval import router as eval_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    load()
    yield


app = FastAPI(lifespan=lifespan)
app.include_router(eval_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/dataset/summary")
def dataset_summary() -> dict[str, int | list[str]]:
    counts = load()
    cities = sorted({restaurant["city"] for restaurant in RESTAURANTS.values()})
    return {**counts, "cities": cities}
