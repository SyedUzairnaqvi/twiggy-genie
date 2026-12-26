import asyncio
import json
from typing import Any, AsyncIterator, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app import genie


router = APIRouter()


class GenieProfile(BaseModel):
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] | None = None
    allergens: list[str] = Field(default_factory=list)
    city: str | None = None
    budget: float | None = None


class GenieMessage(BaseModel):
    text: str


def _sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


@router.post("/api/genie/conversations")
def start_conversation(profile: GenieProfile) -> dict[str, Any]:
    return genie.create_conversation(profile.model_dump())


@router.get("/api/genie/{conversation_id}")
def conversation_state(conversation_id: str) -> dict[str, Any]:
    return genie.public_state(conversation_id)


@router.post("/api/genie/{conversation_id}/messages")
async def send_message(
    conversation_id: str, message: GenieMessage
) -> StreamingResponse:
    genie._state(conversation_id)

    async def stream() -> AsyncIterator[str]:
        async for event in genie.handle_message(conversation_id, message.text):
            yield _sse(event)

    return StreamingResponse(stream(), media_type="text/event-stream")


@router.get("/api/genie/{conversation_id}/stream")
async def conversation_events(conversation_id: str) -> StreamingResponse:
    state = genie._state(conversation_id)
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    state["queue"] = queue

    async def stream() -> AsyncIterator[str]:
        yield _sse({"type": "connected", "state": genie.public_state(conversation_id)})
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                    yield _sse(event)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            if state.get("queue") is queue:
                state["queue"] = None

    return StreamingResponse(stream(), media_type="text/event-stream")
