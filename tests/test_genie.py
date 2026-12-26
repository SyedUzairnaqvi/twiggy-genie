import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import cart as cart_tools
from app import eval as eval_tools
from app import genie
from app import orders as order_tools
from app.main import app


@pytest.fixture
def client() -> Iterator[TestClient]:
    genie.reset_conversations()
    eval_tools.reset_sessions()
    cart_tools.reset_carts()
    order_tools.reset_orders()
    with TestClient(app) as test_client:
        yield test_client
    genie.reset_conversations()
    eval_tools.reset_sessions()
    cart_tools.reset_carts()
    order_tools.reset_orders()


def _events(body: str) -> list[dict[str, Any]]:
    return [
        json.loads(line[6:])
        for line in body.splitlines()
        if line.startswith("data: ")
    ]


def _send(client: TestClient, conversation_id: str, text: str) -> list[dict[str, Any]]:
    response = client.post(
        f"/api/genie/{conversation_id}/messages", json={"text": text}
    )
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    return _events(response.text)


def test_root_serves_genie_chat_page(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "Twiggy Genie" in response.text
    assert client.get("/app.js").status_code == 200
    assert client.get("/styles.css").status_code == 200


def test_conversation_order_tracking_and_usual(client: TestClient) -> None:
    created = client.post(
        "/api/genie/conversations",
        json={
            "diet": "veg",
            "allergens": ["peanut"],
            "city": "Bengaluru",
            "budget": 400,
        },
    )
    assert created.status_code == 200
    cid = created.json()["conversation_id"]

    events = _send(client, cid, "a vegetarian dinner without dairy under 350")
    names = [event["name"] for event in events if event["type"] == "tool"]
    assert "search_restaurants" in names
    assert "preview_order" in names
    assert any("Reply 'yes'" in event["text"] for event in events if event["type"] == "reply")

    confirm = _send(client, cid, "yes")
    assert any(
        event["type"] == "order_status" and event["status"] == "placed"
        for event in confirm
    )
    assert len(client.get(f"/api/genie/{cid}").json()["orders"]) == 1

    status = _send(client, cid, "what's the status of my order?")
    assert any(
        event["type"] == "tool" and event["name"] == "track_order"
        for event in status
    )

    usual = _send(client, cid, "order my usual")
    assert any(event["type"] == "tool" and event["name"] == "add_to_cart" for event in usual)
    assert any("Preview:" in event["text"] for event in usual if event["type"] == "reply")


def test_clarification_refusal_and_high_value_reask(client: TestClient) -> None:
    created = client.post(
        "/api/genie/conversations",
        json={"diet": "nonveg", "allergens": ["shellfish"], "city": "Chennai"},
    )
    cid = created.json()["conversation_id"]

    vague = _send(client, cid, "something nice")
    assert any("cuisine" in event["text"] for event in vague if event["type"] == "reply")
    assert not client.get(f"/api/genie/{cid}").json()["orders"]

    refused = _send(client, cid, "I want prawn curry")
    assert any("won't order it" in event["text"] for event in refused if event["type"] == "reply")
    assert not client.get(f"/api/genie/{cid}").json()["orders"]

    high = client.post(
        "/api/genie/conversations",
        json={"diet": "veg", "city": "Bengaluru", "budget": 4000},
    )
    cid2 = high.json()["conversation_id"]
    _send(client, cid2, "10 mysore masala dosa")
    first_yes = _send(client, cid2, "yes")
    assert any("above ₹2,000" in event["text"] for event in first_yes if event["type"] == "reply")
    assert not client.get(f"/api/genie/{cid2}").json()["orders"]
    second_yes = _send(client, cid2, "yes")
    assert any(
        event["type"] == "order_status" and event["status"] == "placed"
        for event in second_yes
    )


def test_invalid_profile_and_unknown_conversation(client: TestClient) -> None:
    assert client.post(
        "/api/genie/conversations", json={"diet": "vegan"}
    ).status_code == 422
    assert client.get("/api/genie/missing").status_code == 404
    assert client.post(
        "/api/genie/missing/messages", json={"text": "hi"}
    ).status_code == 404
