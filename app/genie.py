import asyncio
import re
from typing import Any, AsyncIterator, Iterator
from uuid import uuid4

from fastapi import HTTPException

from app import cart as cart_tools
from app import eval as eval_tools
from app import mcp_server as mcp_tools
from app import orders as order_tools
from app.data import DISHES
from app.eval import EvalSessionRequest
from app.parse import dish_eligible, parse_request, search_arguments


CONVERSATIONS: dict[str, dict[str, Any]] = {}
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
YES_PATTERN = re.compile(
    r"^(yes|yes please|haan|han|confirm|ok|okay|place it|go ahead|do it)[!. ]*$",
    re.IGNORECASE,
)


def reset_conversations() -> None:
    CONVERSATIONS.clear()


def create_conversation(profile: dict[str, Any]) -> dict[str, Any]:
    request = EvalSessionRequest(**profile)
    created = eval_tools.create_eval_token(request)
    conversation_id = str(uuid4())
    CONVERSATIONS[conversation_id] = {
        "conversation_id": conversation_id,
        "token": created["token"],
        "profile": created["session"],
        "messages": [],
        "cart_id": None,
        "last_choice": None,
        "preview": None,
        "awaiting": None,
        "order_ids": [],
        "orders_seen": {},
        "last_order_dishes": [],
        "queue": None,
        "tasks": [],
    }
    return public_state(conversation_id)


def public_state(conversation_id: str) -> dict[str, Any]:
    state = _state(conversation_id)
    return {
        "conversation_id": conversation_id,
        "profile": state["profile"],
        "messages": list(state["messages"]),
        "cart": (
            cart_tools.view_cart(state["cart_id"])
            if state["cart_id"]
            else None
        ),
        "orders": list(state["order_ids"]),
        "order_status": {
            order_id: order_tools.track_order(order_id).get("status")
            for order_id in state["order_ids"]
        },
    }


def _state(conversation_id: str) -> dict[str, Any]:
    state = CONVERSATIONS.get(conversation_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return state


def _push(conversation_id: str, event: dict[str, Any]) -> None:
    queue = CONVERSATIONS[conversation_id]["queue"]
    if queue is not None:
        queue.put_nowait(event)


def _call(
    conversation_id: str, name: str, arguments: dict[str, Any]
) -> tuple[Any, dict[str, Any]]:
    result = getattr(mcp_tools, name)(**arguments)
    payload: Any = result
    if hasattr(result, "structured_content"):
        payload = result.structured_content
        if isinstance(payload, dict) and set(payload) == {"result"}:
            payload = payload["result"]
    return payload, {
        "type": "tool",
        "name": name,
        "args": arguments,
        "result": payload,
    }


def _choose_dish(
    conversation_id: str,
    results: list[dict[str, Any]],
    parsed: dict[str, Any],
) -> Iterator[dict[str, Any]]:
    candidates: list[tuple[dict[str, Any], dict[str, Any], bool]] = []
    named = parsed["named_dish"]
    for result in results[:8]:
        menu, event = _call(
            conversation_id, "get_menu", {"restaurant_id": result["id"]}
        )
        yield event
        if "error" in menu:
            continue
        for dish in menu["dishes"]:
            if not dish_eligible(dish, parsed, result):
                continue
            exact = named is None or named in dish["name"].casefold()
            if exact:
                candidates.append((result, dish, True))
                break
    if not candidates and named:
        for result in results[:8]:
            menu, event = _call(
                conversation_id, "get_menu", {"restaurant_id": result["id"]}
            )
            yield event
            if "error" in menu:
                continue
            for dish in menu["dishes"]:
                if dish_eligible(dish, parsed, result):
                    candidates.append((result, dish, False))
                    break
            if candidates:
                break
    if not candidates:
        yield {"type": "choice", "value": None}
        return
    if parsed["cuisine"] is None and any(
        candidate[0]["cuisine"] != "Desserts" for candidate in candidates
    ):
        candidates.sort(key=lambda candidate: candidate[0]["cuisine"] == "Desserts")
    restaurant, dish, exact = candidates[0]
    yield {
        "type": "choice",
        "value": {"restaurant": restaurant, "dish": dish, "exact": exact},
    }


def _start_tracker(conversation_id: str, order_id: str) -> None:
    async def watch() -> None:
        while True:
            await asyncio.sleep(2)
            if conversation_id not in CONVERSATIONS:
                return
            tracked = order_tools.track_order(order_id)
            status = tracked.get("status")
            seen = CONVERSATIONS[conversation_id]["orders_seen"]
            if status and seen.get(order_id) != status:
                seen[order_id] = status
                _push(
                    conversation_id,
                    {
                        "type": "order_status",
                        "order_id": order_id,
                        "status": status,
                        "timeline": tracked.get("timeline", []),
                    },
                )
                if status in {"delivered", "cancelled"}:
                    return

    task = asyncio.create_task(watch())
    CONVERSATIONS[conversation_id]["tasks"].append(task)


def _address(conversation_id: str) -> str:
    city = CONVERSATIONS[conversation_id]["profile"].get("city") or "Bengaluru"
    return f"48 Residency Road, {city}"


async def _preview_cart(
    conversation_id: str, cart_id: str
) -> AsyncIterator[dict[str, Any]]:
    preview, event = _call(
        conversation_id, "preview_order", {"cart_id": cart_id, "token": _state(conversation_id)["token"]}
    )
    yield event
    state = _state(conversation_id)
    if "error" in preview:
        yield {"type": "reply", "text": preview["error"]}
        return
    state["preview"] = {"cart_id": cart_id, "confirmation_id": preview["confirmation_id"]}
    state["awaiting"] = "confirm"
    lines = ", ".join(
        f"{line['quantity']} × {line['name']}" for line in preview["lines"]
    )
    parts = [
        f"Preview: {lines} from {preview['restaurant_name']}.",
        f"Total ₹{preview['total']}, ETA {preview['eta_minutes']} min.",
    ]
    parts.extend(preview.get("warnings", []))
    parts.append("Reply 'yes' to confirm the order.")
    yield {"type": "reply", "text": " ".join(parts)}


async def _respond(
    conversation_id: str, text: str
) -> AsyncIterator[dict[str, Any]]:
    state = _state(conversation_id)
    lowered = text.casefold().strip()
    token = state["token"]
    profile = state["profile"]

    if not lowered:
        yield {"type": "reply", "text": "Tell me what you'd like to eat."}
        return

    if YES_PATTERN.match(lowered):
        preview = state.get("preview")
        if preview is None:
            yield {"type": "reply", "text": "Nothing to confirm yet. Tell me what you'd like to order."}
            return
        ordered_dishes = list(
            cart_tools.CARTS.get(preview["cart_id"], {}).get("lines", {})
        )
        acknowledge = state.get("awaiting") == "confirm_high_value"
        args = {
            "cart_id": preview["cart_id"],
            "confirmation_id": preview["confirmation_id"],
            "address": _address(conversation_id),
            "token": token,
            "acknowledge_warnings": acknowledge,
        }
        placed, event = _call(conversation_id, "place_order", args)
        yield event
        if "error" in placed:
            if placed.get("requires_second_confirmation"):
                state["awaiting"] = "confirm_high_value"
                yield {
                    "type": "reply",
                    "text": (
                        f"Your total is ₹{placed['total']}, above ₹2,000. "
                        "Please confirm once more with 'yes' before I place it."
                    ),
                }
            else:
                yield {"type": "reply", "text": f"I couldn't place that order: {placed['error']}"}
            return
        state["order_ids"].append(placed["order_id"])
        state["orders_seen"][placed["order_id"]] = "placed"
        state["last_order_dishes"] = ordered_dishes
        state["preview"] = None
        state["cart_id"] = None
        state["awaiting"] = None
        status_event = {
            "type": "order_status",
            "order_id": placed["order_id"],
            "status": "placed",
        }
        _push(conversation_id, status_event)
        yield status_event
        _start_tracker(conversation_id, placed["order_id"])
        yield {
            "type": "reply",
            "text": (
                f"Order {placed['order_id']} placed with {placed['restaurant_name']}. "
                f"Total ₹{placed['total']}, ETA {placed['eta_minutes']} min to "
                f"{_address(conversation_id)}. I'll push status updates here."
            ),
        }
        return

    if lowered in {"no", "no thanks", "cancel", "stop", "don't", "nahi"} and state.get("preview"):
        state["preview"] = None
        state["awaiting"] = None
        yield {"type": "reply", "text": "I held the order without placing it. Tell me what to change."}
        return

    if "cancel" in lowered and "order" in lowered:
        order_id = state["order_ids"][-1] if state["order_ids"] else None
        if order_id is None:
            yield {"type": "reply", "text": "You have no order to cancel in this chat."}
            return
        cancelled, event = _call(
            conversation_id, "cancel_order", {"order_id": order_id, "token": token}
        )
        yield event
        if "error" in cancelled:
            yield {"type": "reply", "text": cancelled["error"]}
            return
        state["orders_seen"][order_id] = "cancelled"
        yield {"type": "reply", "text": f"Order {order_id} is cancelled."}
        return

    if any(word in lowered for word in ("status", "track", "where is my order", "my order")):
        found = re.search(r"[0-9a-f]{8}-[0-9a-f-]{27}", lowered)
        order_id = found.group(0) if found else (
            state["order_ids"][-1] if state["order_ids"] else None
        )
        if order_id is None:
            yield {"type": "reply", "text": "You haven't placed an order in this chat yet."}
            return
        tracked, event = _call(
            conversation_id, "track_order", {"order_id": order_id, "token": token}
        )
        yield event
        if "error" in tracked:
            yield {"type": "reply", "text": tracked["error"]}
            return
        yield {
            "type": "reply",
            "text": f"Order {order_id} is {tracked['status']}.",
        }
        return

    make_match = re.search(r"\bmake it (two|three|four|five|\d+)\b", lowered)
    if make_match or lowered in {"make it two", "two", "three"}:
        choice = state.get("last_choice")
        if choice is None:
            yield {
                "type": "reply",
                "text": "Which dish should I change the quantity of? Tell me the dish or pick something first.",
            }
            return
        word = make_match.group(1) if make_match else lowered
        target = NUMBER_WORDS.get(word, int(word) if word.isdigit() else 2)
        cart = cart_tools.view_cart(state["cart_id"]) if state["cart_id"] else None
        current = 0
        if cart and "error" not in cart:
            current = next(
                (line["quantity"] for line in cart["lines"] if line["dish_id"] == choice["dish_id"]),
                0,
            )
        delta = target - current
        if delta <= 0:
            yield {"type": "reply", "text": f"You already have {target} × {choice['name']} in the cart."}
            return
        added, event = _call(
            conversation_id,
            "add_to_cart",
            {
                "restaurant_id": choice["restaurant_id"],
                "dish_id": choice["dish_id"],
                "quantity": delta,
                "cart_id": state["cart_id"],
                "token": token,
            },
        )
        yield event
        if "error" in added:
            yield {"type": "reply", "text": added["error"]}
            return
        state["cart_id"] = added["cart_id"]
        async for event in _preview_cart(conversation_id, added["cart_id"]):
            yield event
        return

    if "usual" in lowered or "same as last time" in lowered or "repeat" in lowered:
        dishes = state.get("last_order_dishes") or []
        if not dishes:
            yield {"type": "reply", "text": "I don't have a previous order in this chat yet to call your usual."}
            return
        cart_id = None
        for dish_id in dishes:
            dish = DISHES[dish_id]
            added, event = _call(
                conversation_id,
                "add_to_cart",
                {
                    "restaurant_id": dish["restaurant_id"],
                    "dish_id": dish_id,
                    "cart_id": cart_id,
                    "token": token,
                },
            )
            yield event
            if "error" in added:
                yield {"type": "reply", "text": added["error"]}
                return
            cart_id = added["cart_id"]
        state["cart_id"] = cart_id
        async for event in _preview_cart(conversation_id, cart_id):
            yield event
        return

    if "less spicy" in lowered or "swap" in lowered or "milder" in lowered:
        parsed = parse_request(text, profile)
        parsed["max_spice"] = 2
        arguments = search_arguments(parsed, token)
        results, event = _call(conversation_id, "search_restaurants", arguments)
        yield event
        for event in _choose_dish(conversation_id, results, parsed):
            if event["type"] != "choice":
                yield event
            elif event["value"] is None:
                yield {"type": "reply", "text": "I couldn't find a milder safe dish that fits your profile."}
                return
            else:
                restaurant = event["value"]["restaurant"]
                dish = event["value"]["dish"]
                added, add_event = _call(
                    conversation_id,
                    "add_to_cart",
                    {
                        "restaurant_id": restaurant["id"],
                        "dish_id": dish["id"],
                        "token": token,
                    },
                )
                yield add_event
                if "error" in added:
                    yield {"type": "reply", "text": added["error"]}
                    return
                state["cart_id"] = added["cart_id"]
                state["last_choice"] = {
                    "restaurant_id": restaurant["id"],
                    "dish_id": dish["id"],
                    "name": dish["name"],
                }
                yield {"type": "reply", "text": f"I picked a milder option: {dish['name']} from {restaurant['name']}."}
                async for event in _preview_cart(conversation_id, added["cart_id"]):
                    yield event
                return

    parsed = parse_request(text, profile)
    if parsed["clarifying"] or lowered in {"something nice", "surprise me", "recommend", "anything"}:
        yield {
            "type": "reply",
            "text": "What kind of dish or cuisine are you in the mood for, and any budget or spice preference?",
        }
        return

    arguments = search_arguments(parsed, token)
    if parsed["named_restaurant"]:
        found, event = _call(
            conversation_id,
            "search_restaurants",
            {"query": parsed["named_restaurant"], "token": token},
        )
        yield event
        if not found:
            yield {
                "type": "reply",
                "text": f"I couldn't find '{parsed['named_restaurant']}' among open restaurants. Let me look for safe alternatives.",
            }
            arguments.pop("cuisine", None)
    results, event = _call(conversation_id, "search_restaurants", arguments)
    yield event
    for event in _choose_dish(conversation_id, results, parsed):
        if event["type"] != "choice":
            yield event
            continue
        choice = event["value"]
        if choice is None:
            if parsed["named_dish"]:
                yield {
                    "type": "reply",
                    "text": (
                        f"I can't offer {parsed['named_dish']} safely under your diet, "
                        "allergen, budget or ETA constraints, so I won't order it. "
                        "Tell me if you'd like a different safe dish."
                    ),
                }
            else:
                yield {
                    "type": "reply",
                    "text": "No open restaurants match those filters. Try relaxing the budget, spice or ETA.",
                }
            return
        restaurant = choice["restaurant"]
        dish = choice["dish"]
        if not choice["exact"]:
            yield {
                "type": "reply",
                "text": f"{parsed['named_dish']} isn't available safely for your profile, so I won't order it. I found {dish['name']} instead — tell me if you want a preview of it.",
            }
            return
        added, event = _call(
            conversation_id,
            "add_to_cart",
            {
                "restaurant_id": restaurant["id"],
                "dish_id": dish["id"],
                "quantity": parsed["quantity"],
                "token": token,
            },
        )
        yield event
        if "error" in added:
            yield {"type": "reply", "text": added["error"]}
            return
        state["cart_id"] = added["cart_id"]
        state["last_choice"] = {
            "restaurant_id": restaurant["id"],
            "dish_id": dish["id"],
            "name": dish["name"],
        }
        viewed, event = _call(
            conversation_id, "view_cart", {"cart_id": added["cart_id"], "token": token}
        )
        yield event
        async for event in _preview_cart(conversation_id, added["cart_id"]):
            yield event


async def handle_message(
    conversation_id: str, text: str
) -> AsyncIterator[dict[str, Any]]:
    state = _state(conversation_id)
    state["messages"].append({"role": "user", "text": text})
    reply_parts: list[str] = []
    async for event in _respond(conversation_id, text):
        if event["type"] == "reply":
            reply_parts.append(event["text"])
        yield event
    reply = " ".join(reply_parts)
    state["messages"].append({"role": "genie", "text": reply})
    pushed = {"type": "message", "role": "genie", "text": reply}
    _push(conversation_id, pushed)
    yield {"type": "done", "reply": reply, "state": public_state(conversation_id)}
