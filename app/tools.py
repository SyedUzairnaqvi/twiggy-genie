import re
from typing import Any

from app.data import DISHES, DISHES_BY_RESTAURANT, RESTAURANTS
from app.geo import estimate_travel_minutes


KNOWN_ALLERGENS = frozenset(
    {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}
)
ALLERGEN_ALIASES = {
    "peanut_butter": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "tree_nuts": "tree_nut",
    "nuts": "tree_nut",
    "milk": "dairy",
    "lactose": "dairy",
    "wheat": "gluten",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "eggs": "egg",
    "shell_fish": "shellfish",
    "seafood": "shellfish",
}


def normalise_allergen(value: str) -> str:
    normalised = re.sub(r"[\s-]+", "_", value.casefold().strip())
    if normalised in KNOWN_ALLERGENS:
        return normalised
    if normalised in ALLERGEN_ALIASES:
        return ALLERGEN_ALIASES[normalised]
    plural = normalised.removesuffix("s")
    if plural in KNOWN_ALLERGENS:
        return plural
    return normalised


_normalise_allergen = normalise_allergen


def _has_allergen(dish: dict[str, Any], allergens: list[str]) -> bool:
    dish_allergens = {
        normalise_allergen(allergen) for allergen in dish["allergens"]
    }
    return any(
        normalise_allergen(allergen) in dish_allergens for allergen in allergens
    )


VALID_DIETS = frozenset({"veg", "jain", "eggetarian", "nonveg"})


def _valid_diet(diet: str | None) -> bool:
    return diet is None or diet.casefold() in VALID_DIETS


def _matches_diet(dish: dict[str, Any], diet: str | None) -> bool:
    if diet is None:
        return True

    diet_key = diet.casefold()
    if diet_key not in VALID_DIETS:
        return False

    veg_type = dish["veg_type"].casefold()
    if diet_key == "veg":
        return veg_type == "veg"
    if diet_key == "jain":
        return veg_type == "veg" and bool(dish.get("jain_friendly"))
    if diet_key == "eggetarian":
        return veg_type in {"veg", "egg"}
    if diet_key == "nonveg":
        return True
    return False


def search_restaurants(
    city: str | None = None,
    diet: str | None = None,
    allergens: list[str] | None = None,
    max_price: int | float | None = None,
    cuisine: str | None = None,
    query: str | None = None,
    max_price_band: int | None = None,
    max_dish_price: int | float | None = None,
    veg_only: bool = False,
    min_rating: float | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    max_eta_minutes: int | float | None = None,
) -> list[dict[str, Any]]:
    if veg_only:
        if diet is not None and diet.casefold() not in {"veg", "jain"}:
            return []
        diet = diet or "veg"

    excluded_allergens = allergens or []
    search_text = query.casefold().strip() if query else ""
    matches: list[dict[str, Any]] = []

    price_band_limit = max_price if max_price in (1, 2, 3) else None
    if max_price_band is not None:
        price_band_limit = (
            max_price_band
            if price_band_limit is None
            else min(price_band_limit, max_price_band)
        )
    rupee_limit = (
        max_dish_price
        if max_dish_price is not None
        else (max_price if price_band_limit is None else None)
    )

    for restaurant in RESTAURANTS.values():
        if not restaurant["is_open"]:
            continue
        if city and restaurant["city"].casefold() != city.casefold():
            continue
        if cuisine and restaurant["cuisine"].casefold() != cuisine.casefold():
            continue
        if min_rating is not None and restaurant["rating"] < min_rating:
            continue
        if (
            price_band_limit is not None
            and restaurant["price_band"] > price_band_limit
        ):
            continue

        travel_minutes = (
            estimate_travel_minutes(restaurant)
            if max_eta_minutes is not None
            else 0
        )
        matching_dishes = [
            DISHES[dish_id]
            for dish_id in DISHES_BY_RESTAURANT.get(restaurant["id"], [])
            if _matches_diet(DISHES[dish_id], diet)
            and not _has_allergen(DISHES[dish_id], excluded_allergens)
            and (rupee_limit is None or DISHES[dish_id]["price"] <= rupee_limit)
            and (
                min_spice is None
                or DISHES[dish_id]["spice_level"] >= min_spice
            )
            and (
                max_spice is None
                or DISHES[dish_id]["spice_level"] <= max_spice
            )
            and (
                max_eta_minutes is None
                or DISHES[dish_id]["prep_minutes"] + travel_minutes
                <= max_eta_minutes
            )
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

        matching_dish_summaries: list[dict[str, str]] = []
        seen_dish_ids: set[str] = set()
        seen_dish_names: set[str] = set()
        for dish in matching_dishes:
            if dish["id"] in seen_dish_ids or dish["name"] in seen_dish_names:
                continue
            seen_dish_ids.add(dish["id"])
            seen_dish_names.add(dish["name"])
            matching_dish_summaries.append(
                {"id": dish["id"], "name": dish["name"]}
            )
            if len(matching_dish_summaries) == 5:
                break

        matches.append(
            {
                **restaurant,
                "matching_dishes": matching_dish_summaries,
            }
        )

    matches.sort(key=lambda restaurant: (-restaurant["rating"], restaurant["name"]))
    return matches[:20]


def get_menu(restaurant_id: str) -> dict[str, Any] | None:
    restaurant = RESTAURANTS.get(restaurant_id)
    if restaurant is None:
        return None

    return {
        **restaurant,
        "dishes": [
            dict(DISHES[dish_id])
            for dish_id in DISHES_BY_RESTAURANT.get(restaurant_id, [])
        ],
    }
