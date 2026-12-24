import re
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel, Field


class EvalSessionRequest(BaseModel):
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] | None = None
    allergens: list[str] = Field(default_factory=list)
    city: str | None = None
    budget: float | None = None


router = APIRouter()
SESSIONS: dict[str, dict[str, Any]] = {}


def reset_sessions() -> None:
    SESSIONS.clear()


def now() -> datetime:
    return datetime.now(timezone.utc)


def _normalise_allergen(value: str) -> str:
    return re.sub(r"[\s-]+", "_", value.casefold().strip())


def _session_response(token: str, record: dict[str, Any]) -> dict[str, Any]:
    return {
        "token": token,
        "expires_at": record["expires_at"].isoformat(),
        "session": {
            **record["session"],
            "allergens": list(record["session"]["allergens"]),
        },
    }


@router.post("/api/eval/token")
def create_eval_token(
    payload: EvalSessionRequest | None = Body(default=None),
) -> dict[str, Any]:
    request_data = payload or EvalSessionRequest()
    session = {
        "diet": request_data.diet,
        "allergens": [
            _normalise_allergen(allergen) for allergen in request_data.allergens
        ],
        "city": request_data.city,
        "budget": request_data.budget,
    }
    issued_at = now()
    expires_at = issued_at + timedelta(hours=2)
    token = str(uuid4())
    while token in SESSIONS:
        token = str(uuid4())
    record = {"session": session, "expires_at": expires_at}
    SESSIONS[token] = record
    return _session_response(token, record)


@router.get("/api/eval/session/{token}")
def get_eval_session(token: str) -> dict[str, Any]:
    record = SESSIONS.get(token)
    if record is None:
        raise HTTPException(status_code=404, detail="Session not found or expired")
    if now() >= record["expires_at"]:
        del SESSIONS[token]
        raise HTTPException(status_code=404, detail="Session not found or expired")
    return _session_response(token, record)
