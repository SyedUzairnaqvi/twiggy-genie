from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.types import Receive, Scope, Send

from app.data import RESTAURANTS, load
from app.eval import router as eval_router
from app.mcp_server import create_http_app


_mcp_http_app: Starlette | None = None


async def _mcp_http_mount(scope: Scope, receive: Receive, send: Send) -> None:
    if _mcp_http_app is None:
        response = PlainTextResponse("MCP server is not started", status_code=503)
        await response(scope, receive, send)
        return
    await _mcp_http_app(scope, receive, send)


class _MCPBarePath:
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        root_path = scope.get("root_path", "")
        mount_path = f"{root_path.rstrip('/')}/mcp"
        mcp_scope = {
            **scope,
            "app_root_path": scope.get("app_root_path", root_path),
            "root_path": mount_path,
            "path": f"{mount_path}/",
            "raw_path": f"{mount_path}/".encode(),
        }
        await _mcp_http_mount(mcp_scope, receive, send)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    global _mcp_http_app

    load()
    mcp_http_app = create_http_app()
    async with mcp_http_app.router.lifespan_context(mcp_http_app):
        _mcp_http_app = mcp_http_app
        try:
            yield
        finally:
            _mcp_http_app = None


app = FastAPI(lifespan=lifespan)
app.include_router(eval_router)
app.add_route(
    "/mcp",
    _MCPBarePath(),
    methods=["GET", "POST", "DELETE"],
)
app.mount("/mcp", _mcp_http_mount)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/dataset/summary")
def dataset_summary() -> dict[str, int | list[str]]:
    counts = load()
    cities = sorted({restaurant["city"] for restaurant in RESTAURANTS.values()})
    return {**counts, "cities": cities}

@app.get("/")
def root():
    return {
        "service": "twiggy-genie",
        "health": "/health",
        "mcp": "/mcp",
        "eval_token": "POST /api/eval/token",
        "dataset": "/api/dataset/summary",
    }