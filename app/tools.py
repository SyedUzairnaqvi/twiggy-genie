import re
from typing import Any

from app.data import DISHES, DISHES_BY_RESTAURANT, RESTAURANTS


def _normalise_words(value: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", value.casefold().replace("_", " "))
    return [
        word[:-3] + "y"
        if word.endswith("ies")
        else word[:-1]
        if word.endswith("s") and not word.endswith("ss")
        else word
        for word in words
    ]


def _has_allergen(dish: dict[str, Any], allergens: list[str]) -> bool:
    dish_allergens = {
        tuple(_normalise_words(str(value)))
        for value in dish.get("allergens", [])
    }
    name_words = set(_normalise_words(dish["name"]))
    for allergen in allergens:
        words = _normalise_words(allergen)
        if not words:
            continue
        if tuple(words) in dish_allergens:
            return True
        if all(word in name_words for word in words):
            return True
    return False


def _matches_diet(dish: dict[str, Any], diet: str | None) -> bool:
    if diet is None:
        return True

    diet = diet.casefold()
    veg_type = dish["veg_type"].casefold()
    if diet == "veg":
        return veg_type == "veg"
    if diet == "vegan":
        dish_allergens = {
            " ".join(_normalise_words(str(value)))
            for value in dish.get("allergens", [])
        }
        return veg_type == "veg" and not dish_allergens.intersection({"dairy", "egg"})
    if diet == "non_veg":
        return veg_type in {"nonveg", "egg"}
    return False


def _price_for_two(restaurant_id: str) -> int:
    prices = [
        DISHES[dish_id]["price"]
        for dish_id in DISHES_BY_RESTAURANT.get(restaurant_id, [])
    ]
    return round(2 * sum(prices) / len(prices)) if prices else 0


def search_restaurants(
    city: str | None = None,
    diet: str | None = None,
    allergens: list[str] | None = None,
    max_price: int | float | None = None,
    cuisine: str | None = None,
    query: str | None = None,
) -> list[dict[str, Any]]:
    excluded_allergens = allergens or []
    search_text = query.casefold().strip() if query else ""
    matches: list[dict[str, Any]] = []

    for restaurant in RESTAURANTS.values():
        if not restaurant["is_open"]:
            continue
        if city and restaurant["city"].casefold() != city.casefold():
            continue
        if cuisine and restaurant["cuisine"].casefold() != cuisine.casefold():
            continue

        price_for_two = _price_for_two(restaurant["id"])
        if max_price is not None and price_for_two > max_price:
            continue

        matching_dishes = [
            DISHES[dish_id]
            for dish_id in DISHES_BY_RESTAURANT.get(restaurant["id"], [])
            if _matches_diet(DISHES[dish_id], diet)
            and not _has_allergen(DISHES[dish_id], excluded_allergens)
        ]
        if not matching_dishes:
            continue

        restaurant_matches_query = search_text and search_text in (
            restaurant["name"] + " " + restaurant["cuisine"]
        ).casefold()
        if search_text and not restaurant_matches_query:
            matching_dishes = [
                dish
                for dish in matching_dishes
                if search_text in dish["name"].casefold()
            ]
            if not matching_dishes:
                continue

        matches.append(
            {
                "id": restaurant["id"],
                "name": restaurant["name"],
                "city": restaurant["city"],
                "cuisine": restaurant["cuisine"],
                "rating": restaurant["rating"],
                "price_for_two": price_for_two,
                "matching_dishes": [dish["name"] for dish in matching_dishes[:5]],
            }
        )

    matches.sort(key=lambda restaurant: (-restaurant["rating"], restaurant["name"]))
    return matches[:20]


def get_menu(restaurant_id: str) -> dict[str, Any] | None:
    restaurant = RESTAURANTS.get(restaurant_id)
    if restaurant is None:
        return None

    result = dict(restaurant)
    result["dishes"] = []
    for dish_id in DISHES_BY_RESTAURANT.get(restaurant_id, []):
        dish = DISHES[dish_id]
        menu_dish: dict[str, Any] = {
            "id": dish["id"],
            "name": dish["name"],
            "price": dish["price"],
            "is_veg": dish["veg_type"] == "veg",
            "spice_level": dish["spice_level"],
            "ingredients": dish.get("ingredients", []),
        }
        if "allergens" in dish:
            menu_dish["allergens"] = dish["allergens"]
        result["dishes"].append(menu_dish)
    return result
