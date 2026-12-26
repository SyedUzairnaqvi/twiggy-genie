import os
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from app import cart as cart_tools
from app.cart import PREVIEWS, PREVIEW_TTL, estimate_travel_minutes
from app.data import DISHES, RESTAURANTS


ORDERS: dict[str, dict[str, Any]] = {}


def _sim_speed() -> float:
    return max(1.0, float(os.environ.get("SIM_SPEED", "1")))


def reset_orders() -> None:
    ORDERS.clear()


def now() -> datetime:
    return datetime.now(timezone.utc)


def _elapsed_minutes(order: dict[str, Any], current_time: datetime) -> float:
    return (current_time - order["placed_at"]).total_seconds() / 60 * _sim_speed()


def _status_at(order: dict[str, Any], current_time: datetime) -> str:
    elapsed = _elapsed_minutes(order, current_time)
    if elapsed < 2:
        return "placed"
    if elapsed < 10:
        return "preparing"
    if elapsed < 25:
        return "out_for_delivery"
    return "delivered"


def _timeline(order: dict[str, Any], current_time: datetime) -> list[dict[str, str]]:
    placed_at = order["placed_at"]
    elapsed = _elapsed_minutes(order, current_time)
    speed = _sim_speed()
    milestones = (
        ("placed", 0),
        ("preparing", 2),
        ("out_for_delivery", 10),
        ("delivered", 25),
    )
    return [
        {
            "status": status,
            "at": (
                placed_at + timedelta(seconds=minutes * 60 / speed)
            ).isoformat(),
        }
        for status, minutes in milestones
        if elapsed >= minutes
    ]


def place_order(
    cart_id: str,
    confirmation_id: str,
    customer_name: str | None = None,
    address: str | None = None,
    payment_method: str = "cod",
    address_lat: float | None = None,
    address_lng: float | None = None,
) -> dict[str, Any]:
    if not confirmation_id or not isinstance(confirmation_id, str) or not confirmation_id.strip():
        return {"error": "A confirmation_id from preview_order is required"}
    record = PREVIEWS.get(confirmation_id)
    if record is None:
        return {"error": "Unknown confirmation_id"}
    if record["cart_id"] != cart_id:
        return {"error": "confirmation_id does not belong to this cart"}
    if record["used"]:
        return {"error": "confirmation_id has already been used"}
    if datetime.now(timezone.utc) - record["created_at"] > PREVIEW_TTL:
        return {"error": "confirmation_id has expired"}

    cart_summary = cart_tools.view_cart(cart_id)
    if "error" in cart_summary:
        return cart_summary
    if not cart_summary["lines"]:
        return {"error": "Cannot place an empty cart"}

    restaurant_id = cart_summary["restaurant_id"]
    restaurant = RESTAURANTS[restaurant_id]
    if not restaurant["is_open"]:
        return {"error": f"Restaurant {restaurant_id} is closed"}
    if any(line["quantity"] > 20 for line in cart_summary["lines"]):
        return {"error": "Cart line quantity cannot exceed 20"}
    if address is None or not address.strip():
        return {"error": "A delivery address is required"}

    subtotal = cart_summary["subtotal"]
    total = round(subtotal, 2)
    if total != record["total"]:
        return {"error": "Cart changed since preview_order"}
    eta_minutes = max(
        DISHES[line["dish_id"]]["prep_minutes"] for line in cart_summary["lines"]
    ) + estimate_travel_minutes(restaurant, address_lat, address_lng)

    order_id = str(uuid4())
    while order_id in ORDERS or order_id in RESTAURANTS or order_id in DISHES:
        order_id = str(uuid4())

    placed_at = now()
    order = {
        "order_id": order_id,
        "status": "placed",
        "restaurant_id": restaurant_id,
        "restaurant_name": restaurant["name"],
        "item_count": cart_summary["item_count"],
        "total": total,
        "eta_minutes": eta_minutes,
        "placed_at": placed_at,
        "customer_name": customer_name,
        "address": address,
        "payment_method": payment_method,
        "cancelled_at": None,
    }
    ORDERS[order_id] = order
    record["used"] = True
    cart_tools.CARTS[cart_id]["lines"].clear()

    return {
        "order_id": order_id,
        "status": "placed",
        "restaurant_id": restaurant_id,
        "restaurant_name": restaurant["name"],
        "item_count": cart_summary["item_count"],
        "total": total,
        "eta_minutes": eta_minutes,
        "placed_at": placed_at.isoformat(),
        "payment_method": payment_method,
    }


def track_order(order_id: str) -> dict[str, Any]:
    order = ORDERS.get(order_id)
    if order is None:
        return {"error": f"Unknown order: {order_id}"}

    cancelled_at = order["cancelled_at"]
    if cancelled_at is not None:
        timeline = _timeline(order, cancelled_at)
        timeline.append(
            {"status": "cancelled", "at": cancelled_at.isoformat()}
        )
        return {
            "order_id": order_id,
            "status": "cancelled",
            "timeline": timeline,
        }

    current_time = now()
    return {
        "order_id": order_id,
        "status": _status_at(order, current_time),
        "timeline": _timeline(order, current_time),
    }


def cancel_order(order_id: str) -> dict[str, Any]:
    order = ORDERS.get(order_id)
    if order is None:
        return {"error": f"Unknown order: {order_id}"}
    if order["cancelled_at"] is not None:
        return {"error": f"Order {order_id} is already cancelled"}

    current_time = now()
    status = _status_at(order, current_time)
    if status not in {"placed", "preparing"}:
        return {
            "error": (
                f"Order {order_id} cannot be cancelled while status is {status}"
            )
        }

    order["cancelled_at"] = current_time
    order["status"] = "cancelled"
    return {
        "order_id": order_id,
        "status": "cancelled",
        "cancelled_at": current_time.isoformat(),
    }
