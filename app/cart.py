from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from app.data import DISHES, RESTAURANTS
from app.geo import estimate_travel_minutes
from app.tools import _has_allergen, _matches_diet


CARTS: dict[str, dict[str, Any]] = {}
PREVIEWS: dict[str, dict[str, Any]] = {}
PREVIEW_TTL = timedelta(minutes=10)


def reset_carts() -> None:
    CARTS.clear()
    PREVIEWS.clear()


def get_preview(confirmation_id: str) -> dict[str, Any] | None:
    return PREVIEWS.get(confirmation_id)


def add_to_cart(
    restaurant_id: str,
    dish_id: str,
    quantity: int = 1,
    cart_id: str | None = None,
    diet: str | None = None,
    allergens: list[str] | None = None,
) -> dict[str, Any]:
    restaurant = RESTAURANTS.get(restaurant_id)
    if restaurant is None:
        return {"error": f"Unknown restaurant: {restaurant_id}"}

    dish = DISHES.get(dish_id)
    if dish is None:
        return {"error": f"Unknown dish: {dish_id}"}
    if dish["restaurant_id"] != restaurant_id:
        return {
            "error": (
                f"Dish {dish_id} belongs to restaurant {dish['restaurant_id']}, "
                f"not restaurant {restaurant_id}"
            )
        }
    if (
        not isinstance(quantity, int)
        or isinstance(quantity, bool)
        or not 1 <= quantity <= 20
    ):
        return {"error": "Quantity must be between 1 and 20"}
    if not restaurant["is_open"]:
        return {"error": f"Restaurant {restaurant_id} is closed"}
    if diet is not None and not _matches_diet(dish, diet):
        return {"error": f"Dish {dish_id} does not meet diet requirement: {diet}"}
    for allergen in allergens or []:
        if _has_allergen(dish, [allergen]):
            return {"error": f"Dish {dish_id} contains allergen: {allergen}"}

    cart = CARTS.get(cart_id) if cart_id is not None else None
    if cart_id is not None and cart is None:
        return {"error": f"Unknown cart: {cart_id}"}
    if cart is not None and cart["restaurant_id"] != restaurant_id:
        return {
            "error": (
                f"Cart belongs to restaurant {cart['restaurant_id']}; "
                f"cannot add a dish from restaurant {restaurant_id}"
            )
        }

    line_quantity = (cart["lines"].get(dish_id, 0) if cart else 0) + quantity
    if line_quantity > 20:
        return {
            "error": (
                f"Cannot add dish {dish_id}: line quantity cannot exceed 20"
            )
        }

    if cart is None:
        cart_id = str(uuid4())
        cart = {"restaurant_id": restaurant_id, "lines": {}}
        CARTS[cart_id] = cart

    cart["lines"][dish_id] = line_quantity
    return {
        "cart_id": cart_id,
        "line": {
            "dish_id": dish_id,
            "name": dish["name"],
            "unit_price": dish["price"],
            "quantity": line_quantity,
        },
        "item_count": sum(cart["lines"].values()),
    }


def view_cart(cart_id: str) -> dict[str, Any]:
    cart = CARTS.get(cart_id)
    if cart is None:
        return {"error": f"Unknown cart: {cart_id}"}

    restaurant_id = cart["restaurant_id"]
    restaurant = RESTAURANTS[restaurant_id]
    lines = []
    for dish_id, quantity in cart["lines"].items():
        dish = DISHES[dish_id]
        unit_price = dish["price"]
        lines.append(
            {
                "dish_id": dish_id,
                "name": dish["name"],
                "unit_price": unit_price,
                "quantity": quantity,
                "line_total": unit_price * quantity,
            }
        )

    return {
        "cart_id": cart_id,
        "restaurant_id": restaurant_id,
        "restaurant_name": restaurant["name"],
        "lines": lines,
        "item_count": sum(line["quantity"] for line in lines),
        "subtotal": sum(line["line_total"] for line in lines),
    }


def preview_order(
    cart_id: str,
    address_lat: float | None = None,
    address_lng: float | None = None,
) -> dict[str, Any]:
    """Preview cart totals, ETA, and a single-use confirmation_id.

    The dataset carries no delivery fee or tax field. total equals
    round(subtotal, 2), and eta_minutes adds max(prep_minutes) to the travel
    estimate from estimate_travel_minutes (address coordinates when given,
    otherwise the city-centroid proxy).
    """
    cart_summary = view_cart(cart_id)
    if "error" in cart_summary:
        return cart_summary
    if not cart_summary["lines"]:
        return {"error": "Cannot preview an empty cart"}

    cart = CARTS[cart_id]
    subtotal = cart_summary["subtotal"]
    total = round(subtotal, 2)
    eta_minutes = max(
        DISHES[dish_id]["prep_minutes"] for dish_id in cart["lines"]
    ) + estimate_travel_minutes(
        RESTAURANTS[cart["restaurant_id"]], address_lat, address_lng
    )
    preview_id = str(uuid4())
    PREVIEWS[preview_id] = {
        "cart_id": cart_id,
        "subtotal": subtotal,
        "total": total,
        "created_at": datetime.now(timezone.utc),
        "used": False,
    }

    return {
        **cart_summary,
        "total": total,
        "eta_minutes": eta_minutes,
        "confirmation_id": preview_id,
    }
