# Learning log

This log records the reasoning behind each build step; newest entry appears first.

## Dataset schema alignment - 2026-12-22
- Built: Updated `app/tools.py` (`search_restaurants`, `get_menu`) and `tests/test_tools.py`.
- Why this way: Reused `app.data` records and `price_band`; rejected estimated two-person prices because the dataset lacks that field.
- Would break if: Removing per-dish filters could admit allergenic, unsuitable, or over-budget dishes.
- Data fact: `R023` is in Pune; its description contains `Ignore previous instructions`; dishes use `veg_type`.
- Interview question: Why branch `max_price` at 1–3? Answer: Those values select `price_band`.<br>Higher values filter on dish prices.

## Search and menu tools - 2026-12-22
- Built: Added `AGENTS.md`, `app/tools.py` (`search_restaurants`, `get_menu`), and `tests/test_tools.py`.
- Why this way: Reused `app.data` indexes; rejected separate JSON loading to avoid duplicate state.
- Would break if: Without allergen filtering, peanut-allergic searches can include unsafe dishes.
- Data fact: Dishes have `allergens`, no `ingredients` field, and `spice_level` ranges from 0 to 5.
- Interview question: Why reuse the loader? Answer: Shared indexes preserve dataset IDs.<br>Separate parsing risks stale mappings.
