import asyncio
import inspect
import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.mcp_server as mcp_tools
from app.cart import CARTS, reset_carts
from app.data import DISHES, DISHES_BY_RESTAURANT
from app.eval import reset_sessions
from app.main import app
from app.orders import reset_orders
from app.tools import search_restaurants as search_restaurants_data


EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


@pytest.fixture(autouse=True)
def clear_state() -> Iterator[None]:
    reset_sessions()
    reset_carts()
    reset_orders()
    yield
    reset_sessions()
    reset_carts()
    reset_orders()


def _call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any] | list[Any]:
    result = asyncio.run(mcp_tools.mcp.call_tool(name, arguments))
    assert not result.is_error
    structured = result.structured_content
    if isinstance(structured, dict) and set(structured) == {"result"}:
        return structured["result"]
    return structured


def test_registry_has_exact_names_docs_and_optional_tokens() -> None:
    tools = asyncio.run(mcp_tools.mcp.list_tools())
    names = {tool.name for tool in tools}

    assert names == EXPECTED_TOOLS
    for tool in tools:
        function = getattr(mcp_tools, tool.name)
        assert inspect.getdoc(function)
        assert tool.description
        assert "token" in tool.input_schema["properties"]
        assert "token" not in tool.input_schema.get("required", [])


def test_token_allergen_blocks_bad_dish_with_reason() -> None:
    with TestClient(app) as client:
        token_response = client.post(
            "/api/eval/token",
            json={"allergens": ["Peanut"]},
        )
    token = token_response.json()["token"]

    result = _call_tool(
        "add_to_cart",
        {
            "restaurant_id": "R001",
            "dish_id": "D0010",
            "token": token,
        },
    )

    assert isinstance(result, dict)
    assert "peanut" in result["error"].casefold()
    assert not CARTS


def test_search_tool_works_without_token() -> None:
    results = _call_tool(
        "search_restaurants",
        {"city": "Bengaluru"},
    )

    assert isinstance(results, list)
    assert results
    assert all(result["city"] == "Bengaluru" for result in results)


def test_cart_and_order_mutations_require_eval_token() -> None:
    calls = (
        ("add_to_cart", {"restaurant_id": "R001", "dish_id": "D0001"}),
        ("preview_order", {"cart_id": "missing-cart"}),
        (
            "place_order",
            {
                "cart_id": "missing-cart",
                "confirmation_id": "missing-confirmation",
                "address": "12 MG Road, Bengaluru",
            },
        ),
    )

    for tool_name, arguments in calls:
        result = _call_tool(tool_name, arguments)
        assert isinstance(result, dict)
        assert "error" in result
        assert "token" in result["error"].casefold()

    search_results = _call_tool("search_restaurants", {"city": "Bengaluru"})
    assert isinstance(search_results, list)
    assert search_results


def test_search_mcp_result_is_one_full_ordered_list() -> None:
    arguments = {"city": "Hyderabad", "diet": "veg"}
    plain_results = search_restaurants_data(**arguments)
    mcp_result = asyncio.run(
        mcp_tools.mcp.call_tool("search_restaurants", arguments)
    )

    assert not mcp_result.is_error
    assert isinstance(mcp_result.structured_content, dict)
    results = mcp_result.structured_content["result"]
    assert isinstance(results, list)
    assert len(results) > 1
    assert [result["id"] for result in results] == [
        result["id"] for result in plain_results
    ]
    assert len(mcp_result.content) == 1
    assert json.loads(mcp_result.content[0].text) == results
    for restaurant in results:
        dish_ids = [dish["id"] for dish in restaurant["matching_dishes"]]
        assert len(dish_ids) == len(set(dish_ids))


@pytest.mark.parametrize("path", ["/mcp", "/mcp/"])
def test_mcp_initialize_works_without_redirect(path: str) -> None:
    headers = {
        "accept": "application/json, text/event-stream",
        "content-type": "application/json",
    }
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "slash-test", "version": "1.0"},
        },
    }
    with TestClient(app, follow_redirects=False) as client:
        response = client.post(path, headers=headers, json=request)

    assert response.status_code == 200
    assert response.headers.get("mcp-session-id")


def test_token_constraints_narrow_search() -> None:
    with TestClient(app) as client:
        token = client.post(
            "/api/eval/token",
            json={
                "diet": "veg",
                "allergens": ["peanut"],
                "city": "Bengaluru",
                "budget": 400,
            },
        ).json()["token"]

    results = _call_tool("search_restaurants", {"token": token})

    assert isinstance(results, list)
    assert results
    for result in results:
        assert result["city"] == "Bengaluru"
        matching_ids = {dish["id"] for dish in result["matching_dishes"]}
        eligible_ids = {
            dish_id
            for dish_id in DISHES_BY_RESTAURANT[result["id"]]
            if DISHES[dish_id]["veg_type"] == "veg"
            and DISHES[dish_id]["price"] <= 400
            and "peanut" not in DISHES[dish_id]["allergens"]
        }
        assert matching_ids
        assert matching_ids.issubset(eligible_ids)
