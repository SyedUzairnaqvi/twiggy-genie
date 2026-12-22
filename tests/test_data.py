from app.data import DISHES, INTENTS, RESTAURANTS, load


def test_dataset_counts() -> None:
    assert load() == {"restaurants": 120, "dishes": 3000, "intents": 40}
    assert len(RESTAURANTS) == 120
    assert len(DISHES) == 3000
    assert len(INTENTS) == 40


def test_restaurant_r001() -> None:
    assert RESTAURANTS["R001"]["name"] == "Chaat Hub 1"
    assert RESTAURANTS["R001"]["city"] == "Bengaluru"


def test_dish_d0001() -> None:
    dish = DISHES["D0001"]
    assert dish["restaurant_id"] == "R001"
    assert dish["name"] == "Mysore Masala Dosa"
    assert dish["price"] == 343


def test_every_dish_has_an_existing_restaurant() -> None:
    assert all(
        dish["restaurant_id"] in RESTAURANTS for dish in DISHES.values()
    )
