import json
from pathlib import Path
from typing import Any


DATA_DIR = Path(__file__).resolve().parent.parent / "data"

RESTAURANTS: dict[str, dict[str, Any]] = {}
DISHES: dict[str, dict[str, Any]] = {}
DISHES_BY_RESTAURANT: dict[str, list[str]] = {}
INTENTS: list[dict[str, Any]] = []
_loaded = False


def load() -> dict[str, int]:
    global _loaded

    if not _loaded:
        datasets: dict[str, list[dict[str, Any]]] = {}
        for filename in ("restaurants.json", "dishes.json", "intents.json"):
            path = DATA_DIR / filename
            if not path.is_file():
                raise FileNotFoundError(f"Required dataset file not found: {path}")
            with path.open(encoding="utf-8") as file:
                datasets[filename] = json.load(file)

        RESTAURANTS.update(
            (restaurant["id"], restaurant)
            for restaurant in datasets["restaurants.json"]
        )
        DISHES.update((dish["id"], dish) for dish in datasets["dishes.json"])
        for dish in datasets["dishes.json"]:
            DISHES_BY_RESTAURANT.setdefault(dish["restaurant_id"], []).append(
                dish["id"]
            )
        INTENTS.extend(datasets["intents.json"])
        _loaded = True

    return {
        "restaurants": len(RESTAURANTS),
        "dishes": len(DISHES),
        "intents": len(INTENTS),
    }


load()
