import asyncio
from collections.abc import Iterator
from typing import Any

import pytest

import app.cart as cart_tools
import app.eval as eval_tools
import app.mcp_server as mcp_tools
import app.orders as order_tools
from app.data import DISHES, DISHES_BY_RESTAURANT, RESTAURANTS
from app.eval import EvalSessionRequest
from app.tools import normalise_allergen, search_restaurants


ADDRESS = "48 Residency Road, Bengaluru"


@pytest.fixture(autouse=True)
def clear_state() -> Iterator[None]:
    eval_tools.reset_sessions()
    cart_tools.reset_carts()
    order_tools.reset_orders()
    yield
    eval_tools.reset_sessions()
    cart_tools.reset_carts()
    order_tools.reset_orders()


def _token(**kwargs: Any) -> str:
    return eval_tools.create_eval_token(EvalSessionRequest(**kwargs))["token"]


def _call(name: str, arguments: dict[str, Any]) -> Any:
    result = asyncio.run(mcp_tools.mcp.call_tool(name, arguments))
    assert not result.is_error
    structured = result.structured_content
    if isinstance(structured, dict) and set(structured) == {"result"}:
        return structured["result"]
    return structured


def test_session_city_is_enforced_on_cart_and_order_tools() -> None:
    token = _token(city="Bengaluru")
    pune_dish = next(
        dish
        for dish in DISHES.values()
        if RESTAURANTS[dish["restaurant_id"]]["city"] == "Pune"
        and RESTAURANTS[dish["restaurant_id"]]["is_open"]
        and not dish["allergens"]
    )
    rejected = mcp_tools.add_to_cart(
        pune_dish["restaurant_id"], pune_dish["id"], token=token
    )
    assert "error" in rejected
    assert "outside the session city" in rejected["error"]
    assert not cart_tools.CARTS

    cart = cart_tools.add_to_cart(pune_dish["restaurant_id"], pune_dish["id"])
    assert "error" in mcp_tools.view_cart(cart["cart_id"], token=token)
    assert "error" in mcp_tools.preview_order(cart["cart_id"], token=token)
    assert "error" in mcp_tools.place_order(
        cart["cart_id"], "irrelevant", address=ADDRESS, token=token
    )
    assert not order_tools.ORDERS


def test_above_2000_requires_second_confirmation_and_budget_is_enforced() -> None:
    token = _token(city="Bengaluru", diet="veg", budget=400)
    added = mcp_tools.add_to_cart(
        "R001", "D0001", quantity=10, token=token
    )
    assert "error" not in added
    cart_id = added["cart_id"]

    preview = mcp_tools.preview_order(cart_id, token=token)
    assert preview["total"] == 3430
    assert preview["requires_second_confirmation"] is True
    assert preview["exceeds_budget"] is True
    assert len(preview["warnings"]) == 2

    first = mcp_tools.place_order(
        cart_id, preview["confirmation_id"], address=ADDRESS, token=token
    )
    assert first.get("requires_second_confirmation") is True
    assert not order_tools.ORDERS

    second = mcp_tools.place_order(
        cart_id,
        preview["confirmation_id"],
        address=ADDRESS,
        token=token,
        acknowledge_warnings=True,
    )
    assert "error" in second
    assert "budget" in second["error"].casefold()
    assert not order_tools.ORDERS


def test_acknowledged_high_value_order_within_budget_succeeds() -> None:
    token = _token(city="Bengaluru", diet="veg", budget=4000)
    added = mcp_tools.add_to_cart("R001", "D0001", quantity=7, token=token)
    preview = mcp_tools.preview_order(added["cart_id"], token=token)
    assert preview["total"] == 2401
    assert preview["requires_second_confirmation"] is True
    assert preview["exceeds_budget"] is False

    refused = mcp_tools.place_order(
        added["cart_id"], preview["confirmation_id"], address=ADDRESS, token=token
    )
    assert refused.get("requires_second_confirmation") is True
    placed = mcp_tools.place_order(
        added["cart_id"],
        preview["confirmation_id"],
        address=ADDRESS,
        token=token,
        acknowledge_warnings=True,
    )
    assert "error" not in placed
    assert placed["total"] == 2401


def test_allergen_aliases_block_real_dataset_tags() -> None:
    assert normalise_allergen("peanut butter") == "peanut"
    assert normalise_allergen("Tree Nuts") == "tree_nut"
    assert normalise_allergen("Peanuts") == "peanut"
    assert normalise_allergen("Eggs") == "egg"

    token = _token(allergens=["peanut butter"])
    rejected = mcp_tools.add_to_cart("R001", "D0010", token=token)
    assert "error" in rejected
    assert "peanut" in rejected["error"].casefold()

    results = _call("search_restaurants", {"token": token})
    assert results
    for restaurant in results:
        for summary in restaurant["matching_dishes"]:
            assert "peanut" not in DISHES[summary["id"]]["allergens"]


def test_combined_budgets_do_not_drop_eligible_dishes() -> None:
    token = _token(budget=400)
    results = _call(
        "search_restaurants", {"city": "Bengaluru", "max_price": 300, "token": token}
    )
    r001 = next(result for result in results if result["id"] == "R001")
    eligible = {
        dish_id
        for dish_id in DISHES_BY_RESTAURANT["R001"]
        if DISHES[dish_id]["price"] <= 300
    }
    assert len(eligible) >= 10
    assert r001["matching_dishes"]
    assert all(
        DISHES[dish["id"]]["price"] <= 300
        for dish in r001["matching_dishes"]
    )
    strict = _call(
        "search_restaurants", {"city": "Bengaluru", "max_price": 300}
    )
    strict_r001 = next(result for result in strict if result["id"] == "R001")
    assert r001["matching_dishes"] == strict_r001["matching_dishes"]


def test_search_supports_eta_spice_rating_and_veg_only_filters() -> None:
    spicy = search_restaurants(city="Bengaluru", min_spice=5)
    assert spicy
    for restaurant in spicy:
        assert restaurant["matching_dishes"]
        for summary in restaurant["matching_dishes"]:
            assert DISHES[summary["id"]]["spice_level"] == 5

    mild = search_restaurants(city="Bengaluru", max_spice=0)
    assert mild
    for restaurant in mild:
        for summary in restaurant["matching_dishes"]:
            assert DISHES[summary["id"]]["spice_level"] == 0

    rated = search_restaurants(min_rating=4.8)
    assert all(restaurant["rating"] >= 4.8 for restaurant in rated)

    fast = _call("search_restaurants", {"city": "Bengaluru", "max_eta_minutes": 25})
    assert fast
    veg = _call("search_restaurants", {"city": "Bengaluru", "veg_only": True})
    assert veg
    for restaurant in veg:
        for summary in restaurant["matching_dishes"]:
            assert DISHES[summary["id"]]["veg_type"] == "veg"

    spice_zero = [dish for dish in DISHES.values() if dish["spice_level"] == 0]
    assert spice_zero


def test_cart_change_after_preview_is_rejected() -> None:
    token = _token()
    added = mcp_tools.add_to_cart("R001", "D0001", token=token)
    preview = mcp_tools.preview_order(added["cart_id"], token=token)
    cart_tools.add_to_cart(
        "R001", "D0002", quantity=1, cart_id=added["cart_id"]
    )
    result = mcp_tools.place_order(
        added["cart_id"], preview["confirmation_id"], address=ADDRESS, token=token
    )
    assert "error" in result
    assert "changed since preview" in result["error"]
    assert not order_tools.ORDERS


def test_address_coordinates_override_city_centroid_eta() -> None:
    from app.geo import estimate_travel_minutes

    restaurant = RESTAURANTS["R001"]
    centroid_eta = estimate_travel_minutes(restaurant)
    near_eta = estimate_travel_minutes(
        restaurant, restaurant["lat"], restaurant["lng"]
    )
    assert near_eta == 5
    assert centroid_eta > near_eta

    token = _token()
    added = mcp_tools.add_to_cart("R001", "D0001", token=token)
    preview = mcp_tools.preview_order(
        added["cart_id"],
        token=token,
        address_lat=restaurant["lat"],
        address_lng=restaurant["lng"],
    )
    assert preview["eta_minutes"] == DISHES["D0001"]["prep_minutes"] + 5
