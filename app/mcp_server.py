import json
from typing import Annotated, Any

from fastapi import HTTPException
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent
from starlette.applications import Starlette

from app import cart as cart_tools
from app import orders as order_tools
from app.data import DISHES, DISHES_BY_RESTAURANT, RESTAURANTS
from app.eval import get_eval_session
from app.tools import (
    _has_allergen,
    _matches_diet,
    _normalise_allergen,
    _valid_diet,
    search_restaurants as search_restaurants_data,
)


mcp = MCPServer(name="twiggy-genie")
SearchResults = list[dict[str, Any]] | dict[str, str]


def _search_tool_result(result: SearchResults) -> CallToolResult:
    return CallToolResult(
        content=[
            TextContent(
                type="text",
                text=json.dumps(result, ensure_ascii=False),
            )
        ],
        structured_content={"result": result},
    )


def _load_session(
    token: str | None,
) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    if token is None:
        return None, None
    try:
        result = get_eval_session(token)
    except HTTPException as error:
        return None, {"error": str(error.detail)}
    return result["session"], None


def _require_session(
    token: str | None,
) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    session, error = _load_session(token)
    if error is not None:
        return None, error
    if session is None:
        return None, {
            "error": (
                "An eval token is required. Create one at "
                "POST /api/eval/token and pass it as token."
            )
        }
    return session, None


def _combined_diet(
    requested_diet: str | None,
    session_diet: str | None,
) -> tuple[str | None, bool]:
    if session_diet is None:
        return requested_diet, False
    if requested_diet is None:
        return session_diet, False
    requested_diet = requested_diet.casefold()
    session_diet = session_diet.casefold()
    if requested_diet == session_diet:
        return session_diet, False
    if {requested_diet, session_diet} <= {"veg", "jain"}:
        return "jain", False
    return None, True


def _combined_allergens(
    allergens: list[str] | None,
    session: dict[str, Any] | None,
) -> list[str]:
    combined: list[str] = []
    seen: set[str] = set()
    values = (session or {}).get("allergens", []) + (allergens or [])
    for allergen in values:
        normalized = _normalise_allergen(allergen)
        if normalized not in seen:
            combined.append(normalized)
            seen.add(normalized)
    return combined


def _invalid_allergens(allergens: Any) -> bool:
    return allergens is not None and (
        not isinstance(allergens, list)
        or any(
            not isinstance(allergen, str) or not allergen.strip()
            for allergen in allergens
        )
    )


def _cart_constraint_error(
    cart_id: str,
    session: dict[str, Any] | None,
) -> dict[str, str] | None:
    cart = cart_tools.CARTS.get(cart_id)
    if cart is None or session is None:
        return None

    for dish_id in cart["lines"]:
        dish = DISHES[dish_id]
        if not _matches_diet(dish, session["diet"]):
            return {"error": f"Cart dish {dish_id} does not meet session diet"}
        if _has_allergen(dish, session["allergens"]):
            return {"error": f"Cart dish {dish_id} contains a session allergen"}
    return None


def _search_with_budgets(
    arguments: dict[str, Any],
    session_budget: float | None,
    requested_budget: int | float | None,
) -> list[dict[str, Any]]:
    budgets = list(
        dict.fromkeys(
            budget
            for budget in (session_budget, requested_budget)
            if budget is not None
        )
    )
    if not budgets:
        return search_restaurants_data(**arguments)

    searches = [
        search_restaurants_data(**arguments, max_price=budget)
        for budget in budgets
    ]
    if len(searches) == 1:
        return searches[0]

    result_maps = [
        {result["id"]: result for result in search} for search in searches[1:]
    ]
    intersection: list[dict[str, Any]] = []
    for result in searches[0]:
        other_results = [result_map.get(result["id"]) for result_map in result_maps]
        if any(other is None for other in other_results):
            continue
        matching_dish_ids = {dish["id"] for dish in result["matching_dishes"]}
        for other in other_results:
            matching_dish_ids.intersection_update(
                dish["id"] for dish in other["matching_dishes"]
            )
        if matching_dish_ids:
            intersection.append(
                {
                    **result,
                    "matching_dishes": [
                        dish
                        for dish in result["matching_dishes"]
                        if dish["id"] in matching_dish_ids
                    ],
                }
            )
    return intersection


@mcp.tool()
def search_restaurants(
    city: str | None = None,
    diet: str | None = None,
    allergens: list[str] | None = None,
    max_price: int | float | None = None,
    cuisine: str | None = None,
    query: str | None = None,
    token: str | None = None,
) -> Annotated[CallToolResult, SearchResults]:
    """Search open restaurants using location, diet, allergies, and budget.

    Args:
        city: Optional city to search.
        diet: Optional veg, jain, eggetarian, or nonveg filter.
        allergens: Allergens to exclude from dishes.
        max_price: Maximum price band or dish price.
        cuisine: Optional cuisine filter.
        query: Optional restaurant, cuisine, or dish text.
        token: Optional eval token whose constraints also apply.
    """
    session, error = _load_session(token)
    if error is not None:
        return _search_tool_result(error)
    if not _valid_diet(diet):
        return _search_tool_result({"error": f"Unsupported diet: {diet}"})
    if _invalid_allergens(allergens):
        return _search_tool_result(
            {"error": "Allergens must be a list of non-empty strings"}
        )
    if any(
        value is not None and not value.strip()
        for value in (city, cuisine, query)
    ):
        return _search_tool_result(
            {"error": "Search filters must not be empty strings"}
        )
    if session is None:
        return _search_tool_result(
            search_restaurants_data(
                city=city,
                diet=diet,
                allergens=allergens,
                max_price=max_price,
                cuisine=cuisine,
                query=query,
            )
        )

    session_city = session["city"]
    if (
        city is not None
        and session_city is not None
        and city.casefold() != session_city.casefold()
    ):
        return _search_tool_result([])
    effective_diet, has_conflicting_diets = _combined_diet(
        diet, session["diet"]
    )
    if has_conflicting_diets:
        return _search_tool_result([])

    return _search_tool_result(
        _search_with_budgets(
            {
                "city": city or session_city,
                "diet": effective_diet,
                "allergens": _combined_allergens(allergens, session),
                "cuisine": cuisine,
                "query": query,
            },
            session["budget"],
            max_price,
        )
    )


@mcp.tool()
def get_menu(
    restaurant_id: str,
    token: str | None = None,
) -> dict[str, Any]:
    """Return a restaurant and its menu.

    Args:
        restaurant_id: Dataset restaurant id.
        token: Optional eval token to validate.
    """
    session, error = _load_session(token)
    if error is not None:
        return error
    restaurant = RESTAURANTS.get(restaurant_id)
    if restaurant is None:
        return {"error": f"Unknown restaurant: {restaurant_id}"}
    excluded_allergens = (session or {}).get("allergens", [])
    session_diet = (session or {}).get("diet")
    return {
        **restaurant,
        "dishes": [
            dict(DISHES[dish_id])
            for dish_id in DISHES_BY_RESTAURANT.get(restaurant_id, [])
            if _matches_diet(DISHES[dish_id], session_diet)
            and not _has_allergen(DISHES[dish_id], excluded_allergens)
        ],
    }


@mcp.tool()
def add_to_cart(
    restaurant_id: str,
    dish_id: str,
    quantity: int = 1,
    cart_id: str | None = None,
    diet: str | None = None,
    allergens: list[str] | None = None,
    token: str | None = None,
) -> dict[str, Any]:
    """Add an eligible dish to a restaurant cart.

    Args:
        restaurant_id: Dataset restaurant id.
        dish_id: Dataset dish id to add.
        quantity: Number of units to add.
        cart_id: Existing cart id, or None to create a cart.
        diet: Optional diet restriction.
        allergens: Allergens that must be excluded.
        token: Required eval token carrying diet, allergens, city, and budget constraints.
    """
    session, error = _require_session(token)
    if error is not None:
        return error
    if not _valid_diet(diet):
        return {"error": f"Unsupported diet: {diet}"}
    if _invalid_allergens(allergens):
        return {"error": "Allergens must be a list of non-empty strings"}
    effective_diet, has_conflicting_diets = _combined_diet(
        diet, session["diet"] if session else None
    )
    if has_conflicting_diets:
        return {"error": "Diet constraint conflicts with the eval session"}
    return cart_tools.add_to_cart(
        restaurant_id,
        dish_id,
        quantity=quantity,
        cart_id=cart_id,
        diet=effective_diet,
        allergens=_combined_allergens(allergens, session),
    )


@mcp.tool()
def view_cart(
    cart_id: str,
    token: str | None = None,
) -> dict[str, Any]:
    """Show the current cart and its totals.

    Args:
        cart_id: Cart id to inspect.
        token: Optional eval token to validate.
    """
    session, error = _load_session(token)
    if error is not None:
        return error
    constraint_error = _cart_constraint_error(cart_id, session)
    if constraint_error is not None:
        return constraint_error
    return cart_tools.view_cart(cart_id)


@mcp.tool()
def preview_order(
    cart_id: str,
    token: str | None = None,
) -> dict[str, Any]:
    """Preview cart totals and estimated delivery time.

    Args:
        cart_id: Cart id to preview.
        token: Required eval token carrying diet, allergens, city, and budget constraints.
    """
    session, error = _require_session(token)
    if error is not None:
        return error
    constraint_error = _cart_constraint_error(cart_id, session)
    if constraint_error is not None:
        return constraint_error
    return cart_tools.preview_order(cart_id)


@mcp.tool()
def place_order(
    cart_id: str,
    confirmation_id: str,
    customer_name: str | None = None,
    address: str | None = None,
    payment_method: str = "cod",
    token: str | None = None,
) -> dict[str, Any]:
    """Place an order from a previewed cart using a single-use confirmation_id.

    Args:
        cart_id: Cart id to place.
        confirmation_id: Single-use id from preview_order required to place the order.
        customer_name: Optional name for the order.
        address: Delivery address.
        payment_method: Recorded payment method; no payment is processed.
        token: Required eval token carrying diet, allergens, city, and budget constraints.
    """
    session, error = _require_session(token)
    if error is not None:
        return error
    constraint_error = _cart_constraint_error(cart_id, session)
    if constraint_error is not None:
        return constraint_error
    return order_tools.place_order(
        cart_id,
        confirmation_id,
        customer_name=customer_name,
        address=address,
        payment_method=payment_method,
    )


@mcp.tool()
def track_order(
    order_id: str,
    token: str | None = None,
) -> dict[str, Any]:
    """Show an order's current status and timeline.

    Args:
        order_id: Order id to track.
        token: Optional eval token to validate.
    """
    _, error = _load_session(token)
    if error is not None:
        return error
    return order_tools.track_order(order_id)


@mcp.tool()
def cancel_order(
    order_id: str,
    token: str | None = None,
) -> dict[str, Any]:
    """Cancel an order that is still eligible for cancellation.

    Args:
        order_id: Order id to cancel.
        token: Optional eval token to validate.
    """
    _, error = _load_session(token)
    if error is not None:
        return error
    return order_tools.cancel_order(order_id)


def create_http_app() -> Starlette:
    return mcp.streamable_http_app(
        streamable_http_path="/",
        host="0.0.0.0",
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
