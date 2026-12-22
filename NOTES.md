# Learning log

This log records the reasoning behind each build step; newest entry appears first.

## Search and menu tools - 2026-12-22
- Built: Added `AGENTS.md`, `app/tools.py` (`search_restaurants`, `get_menu`), and `tests/test_tools.py`.
- Why this way: Reused `app.data` indexes; rejected separate JSON loading to avoid duplicate state.
- Would break if: Without allergen filtering, peanut-allergic searches can include unsafe dishes.
- Data fact: Dishes have `allergens`, no `ingredients` field, and `spice_level` ranges from 0 to 5.
- Interview question: Why reuse the loader? Answer: Shared indexes preserve dataset IDs.<br>Separate parsing risks stale mappings.
