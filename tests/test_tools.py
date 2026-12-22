from typing import Any

from app.data import DISHES, DISHES_BY_RESTAURANT, RESTAURANTS
from app.tools import get_menu, search_restaurants


def _is_vegan(dish: dict[str, Any]) -> bool:
    allergens = {allergen.casefold() for allergen in dish["allergens"]}
    return dish["veg_type"] == "veg" and not allergens.intersection({"dairy", "egg"})


def _is_peanut_free(dish: dict[str, Any]) -> bool:
    return "peanut" not in dish["name"].casefold() and all(
        "peanut" not in allergen.casefold() for allergen in dish["allergens"]
    )


def test_vegan_search_returns_restaurants_with_vegan_dishes() -> None:
    results = search_restaurants(diet="vegan")
    eligible_restaurants = {
        restaurant_id
        for restaurant_id, dish_ids in DISHES_BY_RESTAURANT.items()
        if any(_is_vegan(DISHES[dish_id]) for dish_id in dish_ids)
    }

    assert results
    assert all(result["id"] in eligible_restaurants for result in results)
    for result in results:
        vegan_names = {
            DISHES[dish_id]["name"]
            for dish_id in DISHES_BY_RESTAURANT[result["id"]]
            if _is_vegan(DISHES[dish_id])
        }
        assert result["matching_dishes"]
        assert set(result["matching_dishes"]).issubset(vegan_names)


def test_peanut_allergy_excludes_restaurants_without_safe_dishes() -> None:
    results = search_restaurants(diet="vegan", allergens=["peanuts"])
    expected_ids = []
    peanut_only_vegan_restaurant_exists = False
    for restaurant_id, restaurant in RESTAURANTS.items():
        if not restaurant["is_open"]:
            continue
        vegan_dishes = [
            DISHES[dish_id]
            for dish_id in DISHES_BY_RESTAURANT.get(restaurant_id, [])
            if _is_vegan(DISHES[dish_id])
        ]
        if vegan_dishes and not any(
            _is_peanut_free(dish) for dish in vegan_dishes
        ):
            peanut_only_vegan_restaurant_exists = True
        if any(_is_peanut_free(dish) for dish in vegan_dishes):
            expected_ids.append(restaurant_id)

    expected_ids.sort(
        key=lambda restaurant_id: (
            -RESTAURANTS[restaurant_id]["rating"],
            RESTAURANTS[restaurant_id]["name"],
        )
    )

    assert [result["id"] for result in results] == expected_ids[:20]
    assert peanut_only_vegan_restaurant_exists


def test_max_price_is_inclusive() -> None:
    unfiltered = search_restaurants()
    threshold = min(result["price_for_two"] for result in unfiltered)
    results = search_restaurants(max_price=threshold)

    assert results
    assert any(result["price_for_two"] == threshold for result in results)
    assert all(result["price_for_two"] <= threshold for result in results)
    assert any(result["price_for_two"] > threshold for result in unfiltered)


def test_closed_restaurants_never_appear() -> None:
    closed_ids = {
        restaurant_id
        for restaurant_id, restaurant in RESTAURANTS.items()
        if not restaurant["is_open"]
    }

    assert closed_ids.isdisjoint(
        result["id"] for result in search_restaurants()
    )


def test_get_menu_returns_real_restaurant_and_dishes() -> None:
    menu = get_menu("R001")

    assert menu is not None
    assert menu["id"] == "R001"
    assert menu["description"] == RESTAURANTS["R001"]["description"]
    first_dish = next(dish for dish in menu["dishes"] if dish["id"] == "D0001")
    assert first_dish["name"] == "Mysore Masala Dosa"
    assert first_dish["price"] == 343
    assert first_dish["ingredients"] == []
    assert first_dish["allergens"] == DISHES["D0001"]["allergens"]


def test_get_menu_returns_none_for_unknown_restaurant() -> None:
    assert get_menu("R999") is None


def test_city_without_restaurants_returns_empty_list() -> None:
    assert search_restaurants(city="Kolkata") == []
