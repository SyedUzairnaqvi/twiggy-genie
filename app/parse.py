import re
from typing import Any

from app.geo import estimate_travel_minutes
from app.tools import _has_allergen, _matches_diet, normalise_allergen


def parse_request(text: str, profile: dict[str, Any]) -> dict[str, Any]:
    lowered = text.casefold()
    parsed: dict[str, Any] = {
        "city": profile.get("city"),
        "diet": profile.get("diet"),
        "allergens": list(profile.get("allergens", [])),
        "budget": profile.get("budget"),
        "max_total": None,
        "max_eta_minutes": None,
        "min_spice": None,
        "max_spice": None,
        "cuisine": None,
        "named_dish": None,
        "named_restaurant": None,
        "quantity": 1,
        "clarifying": lowered in {"something nice", "make it two"},
    }

    budget_match = re.search(r"\b(?:under|below|within|ke andar|ke andher)\s+(\d+)\b", lowered)
    if budget_match:
        parsed["max_total"] = float(budget_match.group(1))
        if parsed["budget"] is None:
            parsed["budget"] = parsed["max_total"]
    eta_match = re.search(
        r"\b(?:arrives? in|within|in)\s+(\d+)\s+minutes?\b", lowered
    )
    if eta_match:
        parsed["max_eta_minutes"] = float(eta_match.group(1))
    if "spicy" in lowered:
        parsed["min_spice"] = 4
    if "light" in lowered or "less spicy" in lowered or "mild" in lowered:
        parsed["max_spice"] = 2
    if "chinese" in lowered:
        parsed["cuisine"] = "Chinese"
    elif "dessert" in lowered or "sweet" in lowered:
        parsed["cuisine"] = "Desserts"
    for dish_name in (
        "prawn curry",
        "chicken biryani",
        "paneer biryani",
        "egg fried rice",
        "mysore masala dosa",
    ):
        if dish_name in lowered:
            parsed["named_dish"] = dish_name
            break
    restaurant_match = re.search(r"\border from ([a-z0-9 ]+?)(?:,|\.|$)", lowered)
    if restaurant_match:
        parsed["named_restaurant"] = restaurant_match.group(1).strip()
    quantity_match = re.search(
        r"\b(\d{1,3})\s+(?:paneer|chicken|mysore|masala|dosa|biryani|dish|portion|order)s?\b",
        lowered,
    )
    if quantity_match:
        parsed["quantity"] = int(quantity_match.group(1))
    elif "for two" in lowered or "make it two" in lowered:
        parsed["quantity"] = 2
    return parsed


def dish_eligible(
    dish: dict[str, Any], parsed: dict[str, Any], restaurant: dict[str, Any]
) -> bool:
    if not _matches_diet(dish, parsed["diet"]):
        return False
    allergens = [normalise_allergen(allergen) for allergen in parsed["allergens"]]
    if _has_allergen(dish, allergens):
        return False
    max_total = parsed["max_total"]
    if max_total is not None and dish["price"] * parsed["quantity"] > max_total:
        return False
    if parsed["min_spice"] is not None and dish["spice_level"] < parsed["min_spice"]:
        return False
    if parsed["max_spice"] is not None and dish["spice_level"] > parsed["max_spice"]:
        return False
    max_eta = parsed["max_eta_minutes"]
    if max_eta is not None:
        eta = dish["prep_minutes"] + estimate_travel_minutes(restaurant)
        if eta > max_eta:
            return False
    return True


def search_arguments(parsed: dict[str, Any], token: str) -> dict[str, Any]:
    arguments: dict[str, Any] = {"token": token}
    for key in (
        "city",
        "diet",
        "allergens",
        "cuisine",
        "max_eta_minutes",
        "min_spice",
        "max_spice",
    ):
        if parsed[key] is not None:
            arguments[key] = parsed[key]
    if parsed["max_total"] is not None:
        arguments["max_price"] = parsed["max_total"]
    return arguments
