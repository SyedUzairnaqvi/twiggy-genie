from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

import app.orders as order_tools
from app.cart import (
    CARTS,
    PREVIEWS,
    add_to_cart,
    preview_order,
    reset_carts,
    view_cart,
)
from app.data import DISHES, RESTAURANTS
from app.orders import (
    ORDERS,
    cancel_order,
    place_order,
    reset_orders,
    track_order,
)


BASE_TIME = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def clear_stores() -> Iterator[None]:
    reset_carts()
    reset_orders()
    yield
    reset_carts()
    reset_orders()


def test_placing_real_cart_returns_order_and_preview_total(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(order_tools, "now", lambda: BASE_TIME)
    cart = add_to_cart("R001", "D0001")
    preview = preview_order(cart["cart_id"])

    result = place_order(
        cart["cart_id"],
        preview["confirmation_id"],
        customer_name="Asha",
        address="12 MG Road, Bengaluru",
        payment_method="cod",
    )

    assert "error" not in result
    assert UUID(result["order_id"]).version == 4
    assert result["status"] == "placed"
    assert result["restaurant_id"] == "R001"
    assert result["restaurant_name"] == RESTAURANTS["R001"]["name"]
    assert result["item_count"] == 1
    assert result["total"] == preview["total"]
    assert result["eta_minutes"] == preview["eta_minutes"]
    assert result["placed_at"] == BASE_TIME.isoformat()
    assert result["payment_method"] == "cod"
    assert ORDERS[result["order_id"]]["payment_method"] == "cod"


def test_placed_cart_is_empty_and_cannot_be_placed_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(order_tools, "now", lambda: BASE_TIME)
    cart = add_to_cart("R001", "D0001")
    preview = preview_order(cart["cart_id"])
    placed = place_order(
        cart["cart_id"],
        preview["confirmation_id"],
        address="12 MG Road, Bengaluru",
    )

    assert view_cart(cart["cart_id"])["lines"] == []
    assert "error" in preview_order(cart["cart_id"])
    second_attempt = place_order(
        cart["cart_id"],
        preview["confirmation_id"],
        address="12 MG Road, Bengaluru",
    )
    assert "error" in second_attempt
    assert "already been used" in second_attempt["error"].casefold()
    assert "error" not in placed


def test_unknown_cart_is_rejected() -> None:
    cart = add_to_cart("R001", "D0001")
    preview = preview_order(cart["cart_id"])
    result = place_order(
        str(uuid4()),
        preview["confirmation_id"],
        address="12 MG Road, Bengaluru",
    )

    assert "error" in result
    assert "does not belong" in result["error"].casefold()


def test_closed_restaurant_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cart = add_to_cart("R001", "D0001")
    preview = preview_order(cart["cart_id"])
    monkeypatch.setitem(RESTAURANTS["R001"], "is_open", False)

    result = place_order(
        cart["cart_id"],
        preview["confirmation_id"],
        address="12 MG Road, Bengaluru",
    )

    assert "error" in result
    assert "closed" in result["error"].casefold()


def test_missing_address_is_rejected_without_clearing_cart() -> None:
    cart = add_to_cart("R001", "D0001")
    preview = preview_order(cart["cart_id"])

    result = place_order(cart["cart_id"], preview["confirmation_id"])

    assert "error" in result
    assert view_cart(cart["cart_id"])["item_count"] == 1


def test_cart_line_over_twenty_is_rejected() -> None:
    cart = add_to_cart("R001", "D0001", quantity=20)
    preview = preview_order(cart["cart_id"])
    CARTS[cart["cart_id"]]["lines"]["D0001"] = 21

    result = place_order(
        cart["cart_id"],
        preview["confirmation_id"],
        address="12 MG Road, Bengaluru",
    )

    assert "error" in result
    assert "20" in result["error"]


def test_order_status_tracks_elapsed_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [BASE_TIME]
    monkeypatch.setattr(order_tools, "now", lambda: clock[0])
    cart = add_to_cart("R001", "D0001")
    preview = preview_order(cart["cart_id"])
    order = place_order(
        cart["cart_id"],
        preview["confirmation_id"],
        address="12 MG Road, Bengaluru",
    )

    for minutes, expected_status in (
        (1, "placed"),
        (5, "preparing"),
        (15, "out_for_delivery"),
        (30, "delivered"),
    ):
        clock[0] = BASE_TIME + timedelta(minutes=minutes)
        tracked = track_order(order["order_id"])
        assert tracked["status"] == expected_status
        assert tracked["timeline"][-1]["status"] == expected_status


def test_cancellation_at_one_minute_stays_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [BASE_TIME]
    monkeypatch.setattr(order_tools, "now", lambda: clock[0])
    cart = add_to_cart("R001", "D0001")
    preview = preview_order(cart["cart_id"])
    order = place_order(
        cart["cart_id"],
        preview["confirmation_id"],
        address="12 MG Road, Bengaluru",
    )
    clock[0] = BASE_TIME + timedelta(minutes=1)

    cancelled = cancel_order(order["order_id"])
    clock[0] = BASE_TIME + timedelta(minutes=40)
    tracked = track_order(order["order_id"])

    assert cancelled["status"] == "cancelled"
    assert tracked["status"] == "cancelled"
    assert tracked["timeline"][-1]["status"] == "cancelled"


def test_cancellation_at_fifteen_minutes_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [BASE_TIME]
    monkeypatch.setattr(order_tools, "now", lambda: clock[0])
    cart = add_to_cart("R001", "D0001")
    preview = preview_order(cart["cart_id"])
    order = place_order(
        cart["cart_id"],
        preview["confirmation_id"],
        address="12 MG Road, Bengaluru",
    )
    clock[0] = BASE_TIME + timedelta(minutes=15)

    result = cancel_order(order["order_id"])

    assert "error" in result
    assert "out_for_delivery" in result["error"]


def test_cancelling_twice_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [BASE_TIME]
    monkeypatch.setattr(order_tools, "now", lambda: clock[0])
    cart = add_to_cart("R001", "D0001")
    preview = preview_order(cart["cart_id"])
    order = place_order(
        cart["cart_id"],
        preview["confirmation_id"],
        address="12 MG Road, Bengaluru",
    )
    clock[0] = BASE_TIME + timedelta(minutes=1)

    first = cancel_order(order["order_id"])
    second = cancel_order(order["order_id"])

    assert first["status"] == "cancelled"
    assert "error" in second
    assert "already cancelled" in second["error"].casefold()


def test_unknown_order_returns_error_dict() -> None:
    assert "error" in track_order(str(uuid4()))


def test_order_ids_never_match_dataset_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(order_tools, "now", lambda: BASE_TIME)
    cart = add_to_cart("R001", "D0001")
    preview = preview_order(cart["cart_id"])

    result = place_order(
        cart["cart_id"],
        preview["confirmation_id"],
        address="12 MG Road, Bengaluru",
    )
    dataset_ids = set(RESTAURANTS) | set(DISHES)

    assert result["order_id"] not in dataset_ids


def test_preview_returns_non_empty_confirmation_id() -> None:
    cart = add_to_cart("R001", "D0001")
    preview = preview_order(cart["cart_id"])

    assert isinstance(preview["confirmation_id"], str)
    assert preview["confirmation_id"].strip()


def test_place_order_requires_confirmation_id() -> None:
    cart = add_to_cart("R001", "D0001")

    result = place_order(cart["cart_id"], "", address="12 MG Road, Bengaluru")

    assert result == {"error": "A confirmation_id from preview_order is required"}


def test_place_order_rejects_unknown_confirmation_id() -> None:
    cart = add_to_cart("R001", "D0001")

    result = place_order(
        cart["cart_id"],
        str(uuid4()),
        address="12 MG Road, Bengaluru",
    )

    assert result == {"error": "Unknown confirmation_id"}


def test_place_order_rejects_confirmation_id_from_different_cart() -> None:
    first_cart = add_to_cart("R001", "D0001")
    second_cart = add_to_cart("R001", "D0001")
    first_preview = preview_order(first_cart["cart_id"])

    result = place_order(
        second_cart["cart_id"],
        first_preview["confirmation_id"],
        address="12 MG Road, Bengaluru",
    )

    assert result == {"error": "confirmation_id does not belong to this cart"}


def test_confirmation_id_works_once_then_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(order_tools, "now", lambda: BASE_TIME)
    cart = add_to_cart("R001", "D0001")
    preview = preview_order(cart["cart_id"])

    first = place_order(
        cart["cart_id"],
        preview["confirmation_id"],
        address="12 MG Road, Bengaluru",
    )
    second = place_order(
        cart["cart_id"],
        preview["confirmation_id"],
        address="12 MG Road, Bengaluru",
    )

    assert "error" not in first
    assert second == {"error": "confirmation_id has already been used"}


def test_expired_confirmation_id_is_refused() -> None:
    cart = add_to_cart("R001", "D0001")
    preview = preview_order(cart["cart_id"])
    confirmation_id = preview["confirmation_id"]
    PREVIEWS[confirmation_id]["created_at"] -= timedelta(minutes=11)

    result = place_order(
        cart["cart_id"],
        confirmation_id,
        address="12 MG Road, Bengaluru",
    )

    assert result == {"error": "confirmation_id has expired"}
