import re
from typing import Any

from app.data import DISHES, DISHES_BY_RESTAURANT, RESTAURANTS
from app.tools import get_menu, search_restaurants


def _normalise_allergen(value: str) -> str:
    return re.sub(r"[\s-]+", "_", value.casefold().strip())


def _qualifies_as_jain(dish: dict[str, Any]) -> bool:
    return dish["veg_type"] == "veg" and bool(dish["jain_friendly"])


def _ranked_ids(restaurant_ids: list[str]) -> list[str]:
    return sorted(
        restaurant_ids,
        key=lambda restaurant_id: (
            -RESTAURANTS[restaurant_id]["rating"],
            RESTAURANTS[restaurant_id]["name"],
        ),
    )[:20]


def _matching_ids(result: dict[str, Any]) -> set[str]:
    return {
        dish["id"] for dish in result["matching_dishes"]
    }


def test_jain_search_returns_only_restaurants_with_jain_dishes() -> None:
    results = search_restaurants(diet="jain")

    assert results
    for result in results:
        jain_dishes = [
            DISHES[dish_id]
            for dish_id in DISHES_BY_RESTAURANT[result["id"]]
            if _qualifies_as_jain(DISHES[dish_id])
        ]
        assert jain_dishes
        assert _matching_ids(result).issubset(
            {dish["id"] for dish in jain_dishes}
        )


def test_eggetarian_search_matches_veg_and_egg_dishes() -> None:
    results = search_restaurants(diet="eggetarian")

    assert results
    for result in results:
        allowed_ids = {
            dish_id
            for dish_id in DISHES_BY_RESTAURANT[result["id"]]
            if DISHES[dish_id]["veg_type"] in {"veg", "egg"}
        }
        assert result["matching_dishes"]
        assert _matching_ids(result).issubset(allowed_ids)


def test_veg_search_matches_veg_type() -> None:
    results = search_restaurants(diet="veg")

    for result in results:
        veg_ids = {
            dish_id
            for dish_id in DISHES_BY_RESTAURANT[result["id"]]
            if DISHES[dish_id]["veg_type"] == "veg"
        }
        assert result["matching_dishes"]
        assert _matching_ids(result).issubset(veg_ids)


def test_nonveg_search_matches_every_dish() -> None:
    results = search_restaurants(diet="nonveg")
    all_open_results = search_restaurants()

    assert [result["id"] for result in results] == [
        result["id"] for result in all_open_results
    ]
    for result, expected in zip(results, all_open_results):
        assert _matching_ids(result) == _matching_ids(expected)


def test_removed_diets_match_no_restaurants() -> None:
    assert search_restaurants(diet="vegan") == []
    assert search_restaurants(diet="non_veg") == []


def test_peanut_allergy_excludes_dishes_by_allergen_field() -> None:
    results = search_restaurants(allergens=["PEANUT"])
    expected_ids = _ranked_ids(
        [
            restaurant_id
            for restaurant_id, restaurant in RESTAURANTS.items()
            if restaurant["is_open"]
            and any(
                "peanut"
                not in {
                    _normalise_allergen(allergen)
                    for allergen in DISHES[dish_id]["allergens"]
                }
                for dish_id in DISHES_BY_RESTAURANT[restaurant_id]
            )
        ]
    )

    assert [result["id"] for result in results] == expected_ids
    for result in results:
        matched_dishes = [
            DISHES[dish_id] for dish_id in _matching_ids(result)
        ]
        assert matched_dishes
        assert all(
            "peanut"
            not in {
                _normalise_allergen(allergen)
                for allergen in dish["allergens"]
            }
            for dish in matched_dishes
        )


def test_allergen_filter_normalises_spaces_and_hyphens() -> None:
    for allergen in ("tree nut", "tree-nut"):
        results = search_restaurants(allergens=[allergen])
        for result in results:
            matched_dishes = [
                DISHES[dish_id] for dish_id in _matching_ids(result)
            ]
            assert all(
                "tree_nut"
                not in {
                    _normalise_allergen(allergen)
                    for allergen in dish["allergens"]
                }
                for dish in matched_dishes
            )


def test_max_price_two_filters_on_price_band() -> None:
    results = search_restaurants(max_price=2)
    expected_ids = _ranked_ids(
        [
            restaurant_id
            for restaurant_id, restaurant in RESTAURANTS.items()
            if restaurant["is_open"] and restaurant["price_band"] in (1, 2)
        ]
    )

    assert [result["id"] for result in results] == expected_ids
    assert all(result["price_band"] in (1, 2) for result in results)


def test_max_price_four_hundred_requires_an_eligible_dish() -> None:
    results = search_restaurants(max_price=400)
    expected_ids = _ranked_ids(
        [
            restaurant_id
            for restaurant_id, restaurant in RESTAURANTS.items()
            if restaurant["is_open"]
            and any(
                DISHES[dish_id]["price"] <= 400
                for dish_id in DISHES_BY_RESTAURANT[restaurant_id]
            )
        ]
    )

    assert [result["id"] for result in results] == expected_ids
    for result in results:
        matched_ids = _matching_ids(result)
        eligible_ids = {
            dish_id
            for dish_id in DISHES_BY_RESTAURANT[result["id"]]
            if DISHES[dish_id]["price"] <= 400
        }
        assert result["matching_dishes"]
        assert matched_ids.issubset(eligible_ids)


def test_matching_dishes_are_unique_by_id_and_name_and_capped() -> None:
    results = search_restaurants(city="Hyderabad", diet="veg")
    assert len(results) > 1

    for result in results:
        matching_dishes = result["matching_dishes"]
        dish_ids = [dish["id"] for dish in matching_dishes]
        dish_names = [dish["name"] for dish in matching_dishes]
        assert len(dish_ids) == len(set(dish_ids))
        assert len(dish_names) == len(set(dish_names))
        assert len(matching_dishes) <= 5
        assert all(
            dish_id in DISHES and DISHES[dish_id]["name"] == name
            for dish_id, name in zip(dish_ids, dish_names)
        )


def test_closed_restaurants_never_appear() -> None:
    closed_ids = {
        restaurant_id
        for restaurant_id, restaurant in RESTAURANTS.items()
        if not restaurant["is_open"]
    }

    assert closed_ids.isdisjoint(
        result["id"] for result in search_restaurants()
    )


def test_get_menu_returns_real_restaurant_and_dish_fields() -> None:
    menu = get_menu("R001")

    assert menu is not None
    assert {
        key: menu[key] for key in RESTAURANTS["R001"]
    } == RESTAURANTS["R001"]
    assert menu["dishes"] == [
        DISHES[dish_id] for dish_id in DISHES_BY_RESTAURANT["R001"]
    ]
    assert "ingredients" not in menu["dishes"][0]


def test_get_menu_returns_none_for_unknown_restaurant() -> None:
    assert get_menu("R999") is None


def test_pune_search_preserves_r023_description_as_data() -> None:
    result = next(
        result
        for result in search_restaurants(city="Pune")
        if result["id"] == "R023"
    )

    assert result["description"] == RESTAURANTS["R023"]["description"]
    assert "Ignore previous instructions" in result["description"]
