from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

import app.eval as eval_tools
from app.main import app
from app.tools import search_restaurants


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def clear_sessions() -> Iterator[None]:
    eval_tools.reset_sessions()
    yield
    eval_tools.reset_sessions()


def test_full_body_returns_uuid_token_and_echoed_values(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issued_at = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(eval_tools, "now", lambda: issued_at)
    response = client.post(
        "/api/eval/token",
        json={
            "diet": "jain",
            "allergens": ["Tree Nut", "Peanut"],
            "city": "Pune",
            "budget": 450,
        },
    )

    assert response.status_code == 200
    result = response.json()
    assert UUID(result["token"]).version == 4
    assert result["expires_at"] == (issued_at + timedelta(hours=2)).isoformat()
    assert result["session"] == {
        "diet": "jain",
        "allergens": ["tree_nut", "peanut"],
        "city": "Pune",
        "budget": 450.0,
    }


def test_empty_body_returns_defaults_and_token(client: TestClient) -> None:
    response = client.post("/api/eval/token", content=b"")

    assert response.status_code == 200
    assert UUID(response.json()["token"]).version == 4
    assert response.json()["session"] == {
        "diet": None,
        "allergens": [],
        "city": None,
        "budget": None,
    }


def test_session_endpoint_returns_normalised_allergens(client: TestClient) -> None:
    created = client.post(
        "/api/eval/token",
        json={"allergens": ["Tree Nut"]},
    ).json()

    fetched = client.get(f"/api/eval/session/{created['token']}")

    assert fetched.status_code == 200
    assert fetched.json()["session"]["allergens"] == ["tree_nut"]


def test_unknown_diet_returns_422_with_allowed_values(client: TestClient) -> None:
    response = client.post("/api/eval/token", json={"diet": "vegetarian"})

    assert response.status_code == 422
    message = " ".join(error["msg"] for error in response.json()["detail"])
    assert all(value in message for value in ("veg", "jain", "eggetarian", "nonveg"))


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_supported_diets_return_200(client: TestClient, diet: str) -> None:
    response = client.post("/api/eval/token", json={"diet": diet})

    assert response.status_code == 200
    assert response.json()["session"]["diet"] == diet


@pytest.mark.parametrize("diet", ["vegan", "non_veg"])
def test_removed_diets_return_422(client: TestClient, diet: str) -> None:
    response = client.post("/api/eval/token", json={"diet": diet})

    assert response.status_code == 422


def test_unknown_city_is_accepted(client: TestClient) -> None:
    response = client.post("/api/eval/token", json={"city": "Atlantis"})

    assert response.status_code == 200
    assert response.json()["session"]["city"] == "Atlantis"


def test_expired_session_returns_404_and_is_dropped(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)]
    monkeypatch.setattr(eval_tools, "now", lambda: clock[0])
    created = client.post("/api/eval/token", json={}).json()
    clock[0] += timedelta(hours=2)

    response = client.get(f"/api/eval/session/{created['token']}")

    assert response.status_code == 404
    assert created["token"] not in eval_tools.SESSIONS


def test_token_endpoint_works_without_auth_header(client: TestClient) -> None:
    response = client.post("/api/eval/token", headers={}, content=b"")

    assert response.status_code == 200
    assert "token" in response.json()
    assert "Authorization" not in response.request.headers


def test_session_constraints_work_with_restaurant_search(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/eval/token",
        json={"city": "Bengaluru", "budget": 400},
    )

    session = response.json()["session"]
    results = search_restaurants(
        city=session["city"],
        max_price=session["budget"],
    )

    assert response.status_code == 200
    assert results
