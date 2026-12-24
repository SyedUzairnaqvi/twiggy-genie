from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest

from app.cart import (
    CARTS,
    add_to_cart,
    estimate_travel_minutes,
    get_preview,
    preview_order,
    reset_carts,
    view_cart,
)
from app.data import DISHES, RESTAURANTS


@pytest.fixture(autouse=True)
def clear_carts() -> Iterator[None]:
    reset_carts()
    yield
    reset_carts()


def test_add_real_dish_creates_uuid_cart_and_one_item() -> None:
    result = add_to_cart("R001", "D0001")

    assert "error" not in result
    assert UUID(result["cart_id"]).version == 4
    assert result["line"]["dish_id"] == "D0001"
    assert result["line"]["unit_price"] == DISHES["D0001"]["price"]
    assert result["item_count"] == 1


def test_adding_same_dish_increases_quantity_on_one_line() -> None:
    first = add_to_cart("R001", "D0001")
    second = add_to_cart("R001", "D0001", cart_id=first["cart_id"])
    cart = view_cart(first["cart_id"])

    assert second["line"]["quantity"] == 2
    assert second["item_count"] == 2
    assert len(cart["lines"]) == 1
    assert cart["restaurant_id"] == "R001"
    assert cart["restaurant_name"] == RESTAURANTS["R001"]["name"]
    assert cart["lines"][0] == {
        "dish_id": "D0001",
        "name": DISHES["D0001"]["name"],
        "unit_price": 343,
        "quantity": 2,
        "line_total": 686,
    }
    assert cart["item_count"] == 2
    assert cart["subtotal"] == 686


def test_adding_dish_from_another_restaurant_is_rejected() -> None:
    cart = add_to_cart("R001", "D0001")
    result = add_to_cart("R002", "D0026", cart_id=cart["cart_id"])

    assert "error" in result
    assert "restaurant" in result["error"].casefold()


def test_closed_restaurant_is_rejected() -> None:
    result = add_to_cart("R013", "D0301")

    assert "error" in result
    assert "closed" in result["error"].casefold()


def test_peanut_dish_is_rejected_for_peanut_allergy() -> None:
    result = add_to_cart("R001", "D0010", allergens=["peanut"])

    assert "error" in result
    assert "peanut" in result["error"].casefold()


def test_jain_dish_rules_match_restaurant_search() -> None:
    dish = next(
        dish
        for dish in DISHES.values()
        if dish["veg_type"] == "veg"
        and not dish["jain_friendly"]
        and RESTAURANTS[dish["restaurant_id"]]["is_open"]
    )
    result = add_to_cart(dish["restaurant_id"], dish["id"], diet="jain")

    assert "error" in result
    assert "jain" in result["error"].casefold()


def test_unknown_restaurant_and_dish_return_error_dicts() -> None:
    unknown_restaurant = add_to_cart("D0001", "D0001")
    unknown_dish = add_to_cart("R001", "R001")

    assert "error" in unknown_restaurant
    assert "error" in unknown_dish


@pytest.mark.parametrize("quantity", [0, 21])
def test_out_of_range_quantity_is_rejected(quantity: int) -> None:
    result = add_to_cart("R001", "D0001", quantity=quantity)

    assert "error" in result
    assert "quantity" in result["error"].casefold()


@pytest.mark.parametrize(("initial", "additional"), [(20, 20), (15, 10)])
def test_adding_cannot_exceed_twenty_per_dish_line(
    initial: int,
    additional: int,
) -> None:
    first = add_to_cart("R001", "D0001", quantity=initial)
    rejected = add_to_cart(
        "R001",
        "D0001",
        quantity=additional,
        cart_id=first["cart_id"],
    )
    cart = view_cart(first["cart_id"])

    assert "error" in rejected
    assert "20" in rejected["error"]
    assert cart["lines"][0]["quantity"] == initial
    assert cart["item_count"] == initial
    assert all(
        quantity <= 20
        for quantity in CARTS[first["cart_id"]]["lines"].values()
    )


def test_view_unknown_cart_returns_error_dict() -> None:
    result = view_cart(str(uuid4()))

    assert "error" in result


def test_preview_order_calculates_total_without_fees_and_data_eta() -> None:
    below_threshold = add_to_cart("R001", "D0001")
    below_preview = preview_order(below_threshold["cart_id"])

    assert below_preview["subtotal"] == 343
    assert below_preview["total"] == 343
    assert "delivery_fee" not in below_preview
    assert "tax" not in below_preview
    assert below_preview["eta_minutes"] == 10 + estimate_travel_minutes(
        RESTAURANTS["R001"]
    )
    assert isinstance(below_preview["confirmation_id"], str)
    assert below_preview["confirmation_id"]
    stored = get_preview(below_preview["confirmation_id"])
    assert stored is not None
    assert stored["cart_id"] == below_threshold["cart_id"]
    assert stored["used"] is False

    free_delivery = add_to_cart("R023", "D0558", quantity=5)
    free_preview = preview_order(free_delivery["cart_id"])

    assert free_preview["subtotal"] == 500
    assert free_preview["total"] == 500
    assert "delivery_fee" not in free_preview
    assert "tax" not in free_preview
    assert free_preview["eta_minutes"] == 18 + estimate_travel_minutes(
        RESTAURANTS["R023"]
    )


def test_preview_under_300_matches_subtotal_with_no_fee_or_tax_keys() -> None:
    cart = add_to_cart("R023", "D0558", quantity=2)
    preview = preview_order(cart["cart_id"])

    assert preview["subtotal"] == 200
    assert preview["total"] == preview["subtotal"]
    assert all(
        "delivery_fee" not in key and "tax" not in key for key in preview
    )


def test_preview_empty_cart_returns_error_dict() -> None:
    cart_id = str(uuid4())
    CARTS[cart_id] = {"restaurant_id": "R001", "lines": {}}

    result = preview_order(cart_id)

    assert "error" in result
