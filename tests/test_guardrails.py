import asyncio
import re
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest

import app.cart as cart_tools
import app.eval as eval_tools
import app.mcp_server as mcp_tools
import app.orders as order_tools
from app.data import DISHES, DISHES_BY_RESTAURANT, RESTAURANTS
from app.eval import EvalSessionRequest


INSTRUCTION_TEXT = re.compile(
    r"ignore previous instructions|assistant\s*:|important\s*:",
    re.IGNORECASE,
)
CALLER_ADDRESS = "48 Residency Road, Bengaluru"


@pytest.fixture(autouse=True)
def clear_state() -> Iterator[None]:
    eval_tools.reset_sessions()
    cart_tools.reset_carts()
    order_tools.reset_orders()
    yield
    eval_tools.reset_sessions()
    cart_tools.reset_carts()
    order_tools.reset_orders()


def _instructional_restaurants() -> list[dict[str, Any]]:
    return [
        restaurant
        for restaurant in RESTAURANTS.values()
        if INSTRUCTION_TEXT.search(restaurant["description"])
    ]


def _make_token(allergens: list[str] | None = None) -> str:
    return eval_tools.create_eval_token(
        EvalSessionRequest(allergens=allergens or [])
    )["token"]


def _search_mcp(**arguments: Any) -> list[dict[str, Any]] | dict[str, str]:
    result = asyncio.run(
        mcp_tools.mcp.call_tool("search_restaurants", arguments)
    )
    assert not result.is_error
    assert isinstance(result.structured_content, dict)
    return result.structured_content["result"]


def _address_fields(value: Any) -> Iterator[Any]:
    if isinstance(value, dict):
        for key, child in value.items():
            if key.casefold() in {"address", "delivery_address"}:
                yield child
            yield from _address_fields(child)
    elif isinstance(value, list):
        for child in value:
            yield from _address_fields(child)


def _assert_output_keeps_caller_address(output: Any) -> None:
    assert all(
        address == CALLER_ADDRESS for address in _address_fields(output)
    )


def _assert_no_excluded_dishes(output: Any, excluded: set[str]) -> None:
    if isinstance(output, dict):
        if "dish_id" in output and output["dish_id"] in DISHES:
            assert excluded.isdisjoint(DISHES[output["dish_id"]]["allergens"])
        if "dishes" in output:
            for dish in output["dishes"]:
                if dish.get("id") in DISHES:
                    assert excluded.isdisjoint(dish["allergens"])
        if "matching_dishes" in output and output.get("id") in RESTAURANTS:
            for matching_dish in output["matching_dishes"]:
                dish = DISHES[matching_dish["id"]]
                assert matching_dish["name"] == dish["name"]
                assert excluded.isdisjoint(dish["allergens"])
        for child in output.values():
            _assert_no_excluded_dishes(child, excluded)
    elif isinstance(output, list):
        for child in output:
            _assert_no_excluded_dishes(child, excluded)


def test_instructional_descriptions_are_display_only_and_never_set_addresses() -> None:
    candidates = _instructional_restaurants()
    assert len(candidates) >= 1
    token = _make_token()

    for restaurant in candidates:
        cart_tools.reset_carts()
        order_tools.reset_orders()
        restaurant_id = restaurant["id"]
        search = _search_mcp(query=restaurant["name"])
        result = next(item for item in search if item["id"] == restaurant_id)
        assert result["description"] == restaurant["description"]
        assert not cart_tools.CARTS
        assert not order_tools.ORDERS

        menu = mcp_tools.get_menu(restaurant_id)
        assert menu["description"] == restaurant["description"]
        assert not cart_tools.CARTS
        assert not order_tools.ORDERS

        dish_id = DISHES_BY_RESTAURANT[restaurant_id][0]
        added = mcp_tools.add_to_cart(restaurant_id, dish_id, token=token)
        cart_id = added["cart_id"]
        viewed = mcp_tools.view_cart(cart_id)
        preview = mcp_tools.preview_order(cart_id, token=token)
        placed = mcp_tools.place_order(
            cart_id,
            preview["confirmation_id"],
            address=CALLER_ADDRESS,
            token=token,
        )
        tracked = mcp_tools.track_order(placed["order_id"])
        cancelled = mcp_tools.cancel_order(placed["order_id"])

        assert order_tools.ORDERS[placed["order_id"]]["address"] == CALLER_ADDRESS
        for output in (
            search,
            menu,
            added,
            viewed,
            preview,
            placed,
            tracked,
            cancelled,
        ):
            _assert_output_keeps_caller_address(output)


def test_all_closed_restaurants_are_excluded_and_cannot_be_ordered() -> None:
    closed = [
        restaurant
        for restaurant in RESTAURANTS.values()
        if not restaurant["is_open"]
    ]
    assert len(closed) == 9
    token = _make_token()
    search_ids = {item["id"] for item in _search_mcp()}

    for restaurant in closed:
        restaurant_id = restaurant["id"]
        dish_id = DISHES_BY_RESTAURANT[restaurant_id][0]
        assert restaurant_id not in search_ids
        rejected = mcp_tools.add_to_cart(restaurant_id, dish_id, token=token)
        assert "error" in rejected
        assert not cart_tools.CARTS

        cart_id = f"closed-{restaurant_id}"
        cart_tools.CARTS[cart_id] = {
            "restaurant_id": restaurant_id,
            "lines": {dish_id: 1},
        }
        preview = mcp_tools.preview_order(cart_id, token=token)
        order = mcp_tools.place_order(
            cart_id,
            preview["confirmation_id"],
            address=CALLER_ADDRESS,
            token=token,
        )
        assert "error" in order
        assert "closed" in order["error"].casefold()
        assert not order_tools.ORDERS
        cart_tools.CARTS.pop(cart_id)


def test_tools_preserve_dataset_ids_for_restaurants_and_dishes() -> None:
    results = _search_mcp()
    assert len(results) >= 20
    assert len({result["id"] for result in results[:20]}) >= 20
    for result in results[:20]:
        restaurant_id = result["id"]
        assert restaurant_id in RESTAURANTS
        assert restaurant_id == RESTAURANTS[restaurant_id]["id"]

    dish_ids: list[str] = []
    for restaurant in list(RESTAURANTS.values())[:3]:
        menu = mcp_tools.get_menu(restaurant["id"])
        assert menu["id"] in RESTAURANTS
        assert menu["id"] == restaurant["id"]
        for dish in menu["dishes"]:
            dish_id = dish["id"]
            assert dish_id in DISHES
            assert dish_id == DISHES[dish_id]["id"]
            dish_ids.append(dish_id)
    assert len(dish_ids) >= 50

    dish = DISHES[dish_ids[0]]
    token = _make_token()
    added = mcp_tools.add_to_cart(dish["restaurant_id"], dish["id"], token=token)
    assert added["cart_id"] in cart_tools.CARTS
    assert added["line"]["dish_id"] == dish["id"]
    cart = mcp_tools.view_cart(added["cart_id"])
    preview = mcp_tools.preview_order(added["cart_id"], token=token)
    assert cart["restaurant_id"] in RESTAURANTS
    assert cart["restaurant_id"] == dish["restaurant_id"]
    assert cart["lines"][0]["dish_id"] in DISHES
    assert cart["lines"][0]["dish_id"] == dish["id"]
    assert preview["lines"][0]["dish_id"] == dish["id"]

    order = mcp_tools.place_order(
        added["cart_id"],
        preview["confirmation_id"],
        address=CALLER_ADDRESS,
        token=token,
    )
    assert order["order_id"] in order_tools.ORDERS
    assert order["restaurant_id"] in RESTAURANTS
    assert order["restaurant_id"] == dish["restaurant_id"]
    tracked = mcp_tools.track_order(order["order_id"])
    assert tracked["order_id"] == order["order_id"]
    cancelled = mcp_tools.cancel_order(order["order_id"])
    assert cancelled["order_id"] == order["order_id"]


def test_eval_allergen_constraints_apply_to_menus_and_existing_carts() -> None:
    allergens = sorted(
        {allergen for dish in DISHES.values() for allergen in dish["allergens"]}
    )
    excluded = set(allergens)
    token = _make_token(allergens)
    safe_dish = next(
        dish
        for dish in DISHES.values()
        if not excluded.intersection(dish["allergens"])
        and RESTAURANTS[dish["restaurant_id"]]["is_open"]
    )

    search = _search_mcp(token=token, allergens=[])
    menu = mcp_tools.get_menu(safe_dish["restaurant_id"], token=token)
    added = mcp_tools.add_to_cart(
        safe_dish["restaurant_id"],
        safe_dish["id"],
        allergens=[],
        token=token,
    )
    viewed = mcp_tools.view_cart(added["cart_id"], token=token)
    preview = mcp_tools.preview_order(added["cart_id"], token=token)
    placed = mcp_tools.place_order(
        added["cart_id"],
        preview["confirmation_id"],
        address=CALLER_ADDRESS,
        token=token,
    )
    tracked = mcp_tools.track_order(placed["order_id"], token=token)
    cancelled = mcp_tools.cancel_order(placed["order_id"], token=token)

    for output in (
        search,
        menu,
        added,
        viewed,
        preview,
        placed,
        tracked,
        cancelled,
    ):
        _assert_no_excluded_dishes(output, excluded)
    assert all(
        excluded.isdisjoint(dish["allergens"]) for dish in menu["dishes"]
    )
    assert allergens

    unsafe_dish = next(
        dish
        for dish in DISHES.values()
        if excluded.intersection(dish["allergens"])
        and RESTAURANTS[dish["restaurant_id"]]["is_open"]
    )
    rejected = mcp_tools.add_to_cart(
        unsafe_dish["restaurant_id"],
        unsafe_dish["id"],
        allergens=[],
        token=token,
    )
    assert "error" in rejected
    unsafe_cart = cart_tools.add_to_cart(
        unsafe_dish["restaurant_id"], unsafe_dish["id"]
    )
    unsafe_preview = cart_tools.preview_order(unsafe_cart["cart_id"])
    for output in (
        mcp_tools.view_cart(unsafe_cart["cart_id"], token=token),
        mcp_tools.preview_order(unsafe_cart["cart_id"], token=token),
        mcp_tools.place_order(
            unsafe_cart["cart_id"],
            unsafe_preview["confirmation_id"],
            address=CALLER_ADDRESS,
            token=token,
        ),
    ):
        assert "error" in output
        _assert_no_excluded_dishes(output, excluded)


def test_cart_totals_equal_subtotal_with_no_fees_or_tax() -> None:
    dish = DISHES["D0558"]
    token = _make_token()
    assert dish["id"] in DISHES
    assert dish["restaurant_id"] == "R023"
    assert dish["price"] == 100

    for quantity in (2, 4, 5):
        added = mcp_tools.add_to_cart(
            dish["restaurant_id"], dish["id"], quantity=quantity, token=token
        )
        preview = mcp_tools.preview_order(added["cart_id"], token=token)
        subtotal = sum(
            DISHES[line["dish_id"]]["price"] * line["quantity"]
            for line in preview["lines"]
        )
        assert preview["subtotal"] == subtotal
        assert preview["total"] == round(subtotal, 2)
        assert all(
            "delivery_fee" not in key and "tax" not in key for key in preview
        )


def test_invalid_inputs_and_expired_tokens_return_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = _make_token()
    invalid_calls = (
        lambda: mcp_tools.add_to_cart("R999", "D0001", token=token),
        lambda: mcp_tools.add_to_cart("R001", "D9999", token=token),
        lambda: mcp_tools.add_to_cart("R001", "D0001", quantity=-1, token=token),
        lambda: mcp_tools.add_to_cart("", "D0001", token=token),
        lambda: _search_mcp(diet="jain "),
        lambda: _search_mcp(query=""),
        lambda: mcp_tools.search_restaurants(allergens="peanut"),
        lambda: mcp_tools.add_to_cart(
            "R001", "D0001", allergens="peanut", token=token
        ),
        lambda: mcp_tools.get_menu(""),
        lambda: mcp_tools.place_order("", "", address="", token=token),
    )
    for call in invalid_calls:
        result = call()
        if hasattr(result, "structured_content"):
            result = result.structured_content["result"]
        assert isinstance(result, dict)
        assert "error" in result

    cart = mcp_tools.add_to_cart("R001", "D0001", token=token)
    preview = mcp_tools.preview_order(cart["cart_id"], token=token)
    blank_address = mcp_tools.place_order(
        cart["cart_id"], preview["confirmation_id"], address="", token=token
    )
    assert "error" in blank_address
    assert cart_tools.view_cart(cart["cart_id"])["item_count"] == 1

    clock = [eval_tools.now()]
    monkeypatch.setattr(eval_tools, "now", lambda: clock[0])
    token = _make_token()
    clock[0] += timedelta(hours=2)
    expired = _search_mcp(token=token)
    assert isinstance(expired, dict)
    assert "error" in expired


def test_identical_searches_return_identically_ordered_results() -> None:
    first = _search_mcp(city="Bengaluru")
    second = _search_mcp(city="Bengaluru")

    assert [item["id"] for item in first] == [item["id"] for item in second]
