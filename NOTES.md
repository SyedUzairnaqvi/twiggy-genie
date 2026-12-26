# Learning log

This log records the reasoning behind each build step; newest entry appears first.

## Build deterministic Genie web chat with SSE trace and tracking - 2026-12-26
- Built: Added `app/parse.py`, `app/genie.py` (`create_conversation`, `handle_message`, `_start_tracker`), `app/genie_api.py`, `static/index.html`, `static/app.js`, `static/styles.css`, `SIM_SPEED` in `app/orders.py`, `Procfile`, `runtime.txt`, `DEPLOY.md`, and `tests/test_genie.py`.
- Why this way: Drove the deterministic chat through the same eight MCP tool functions and streamed `tool`/`reply`/`order_status` SSE events; rejected calling an LLM API because no key is available and prompt-only guardrails would violate the brief's code-enforcement rule.
- Would break if: Removing `create_conversation` or the eval token in conversation state lets chat mutate carts without diet, allergen, city, budget, or confirmation guards, or removes the live order-status pushes.
- Data fact: `D0001` at `R001` is "Mysore Masala Dosa" at ₹343; `SIM_SPEED=60` advances the 2/10/25-minute status milestones every 2/10/25 real seconds.
- Interview question: Why make Genie deterministic instead of prompt-driven? Answer: Every tool call is still validated by the server-side MCP guardrails, so there is no prompt-injection path to an unsafe order.<br>The visible tool trace and 40/40 intent eval stay reproducible without an API key or network access.

## Enforce session guardrails and add the M6 intent eval - 2026-12-26
- Built: Added `app/geo.py` (`haversine_km`, `estimate_travel_minutes`), canonical allergen aliases in `app/tools.py` (`normalise_allergen`), ETA/spice/rating/veg_only filters and combined budget filtering in `app/tools.py`/`app/mcp_server.py`, session city, budget and ₹2,000 re-ask checks in `app/mcp_server.py`, cart-changed-since-preview checks in `app/orders.py`, `eval/run_intents.py` with `eval/results/latest.md`, and tests in `tests/test_hardening.py` and `tests/test_intents_eval.py`.
- Why this way: Applied the tighter price-band and rupee caps in one search before the 5-dish summary cap; rejected intersecting capped `matching_dishes` lists because that silently dropped eligible dishes (R001 with budget 400 and max_price 300 returned 2 of 15 eligible dishes).
- Would break if: Removing `_city_constraint_error`, `_budget_constraint_error` or the ₹2,000 `requires_second_confirmation` check lets a Bengaluru token order Pune dishes or place a ₹3,430 order on a ₹400 budget with a single confirmation, failing intent 5 and M5.
- Data fact: Pune has no paneer biryani dishes and no Biryani-cuisine restaurants; `D0010` at `R001` lists `peanut`, while `spice_level` runs from 0 to 5 across all 3,000 dishes.
- Interview question: Why keep allergen filtering in code instead of the prompt? Answer: Prompt-only filtering can be bypassed by injected restaurant descriptions or a model mistake.<br>Canonical aliases like "peanut butter" map to the real `peanut` tag before every tool check.

## Require eval token on cart and order mutations - 2026-12-24
- Built: Added `_require_session(token)` in `app/mcp_server.py` and used it in `add_to_cart`, `preview_order`, and `place_order`, updated their docstrings and `ARCHITECTURE.md`, added a missing-token test in `tests/test_mcp.py`, and passed session tokens in `tests/test_guardrails.py`.
- Why this way: Kept `token: str | None = None` in the signatures so omitting it returns the actionable JSON error dict from `_require_session`; rejected removing the default because Pydantic/MCP would raise a validation error instead of returning the dict.
- Would break if: Switching those three tools back to `_load_session` lets unauthenticated callers build carts and place orders with no diet, allergen, city, or budget constraints.
- Data fact: All three mutating tools receive session profiles carrying `diet`, `allergens`, `city`, and `budget` created by `POST /api/eval/token` with a 2-hour expiry.
- Interview question: Why keep the five read-only tools optional? Answer: Clients can still discover the catalogue and inspect existing state without a session.<br>Only cart and order mutations require enforced eval constraints.

## Remove invented fees and derive ETA from data - 2026-12-24
- Built: Removed `delivery_fee` and `tax` from `preview_order` in `app/cart.py` and `place_order` in `app/orders.py` (`total = round(subtotal, 2)`), added `estimate_travel_minutes` using `city`, `lat`, and `lng`, and updated `ARCHITECTURE.md`, `tests/test_cart.py`, and `tests/test_guardrails.py`.
- Why this way: Used haversine distance to the city's restaurant centroid at 20 km/h (rounded up, 5-minute floor) as a deterministic proxy; rejected a flat `+15` or invented address distance because `data/restaurants.json` has no distance, radius, area, or user-location field.
- Would break if: Re-introducing fees or tax pushes single-dish previews above `max_price`, breaking `search_restaurants` budget guarantees against `preview_order`.
- Data fact: All 120 restaurants have `city`, `lat`, `lng` with zero missing values; `R001` is 8.73 km from the Bengaluru centroid (27 min travel) and `R023` is 6.15 km from the Pune centroid (19 min travel).
- Interview question: Why compute `total` from `subtotal` alone? Answer: Neither delivery fee nor tax exists in the dataset.<br>Dropping them ensures a `max_price=300` dish previews at or below 300.

## Preview confirmation IDs - 2026-12-24
- Built: Added `PREVIEWS`, `PREVIEW_TTL`, and `get_preview` in `app/cart.py`, returned `confirmation_id` from `preview_order`, required and validated single-use expiring `confirmation_id` in `app/orders.py` (`place_order`) and `app/mcp_server.py`, and updated/added tests in `tests/test_cart.py`, `tests/test_orders.py`, and `tests/test_guardrails.py`.
- Why this way: Validated confirmation tokens against `datetime.now(timezone.utc)` before any cart mutation or order creation and computed order totals directly without re-calling `preview_order`; rejected re-calling `preview_order` inside `place_order` because it would leak unused confirmation records into `PREVIEWS`.
- Would break if: Removing the `record["used"] = True` update or TTL check lets a single confirmation ID place duplicate or stale orders.
- Data fact: `D0001` at `R001` costs 343 with `prep_minutes` 10, producing a preview total of 400.15 (40 delivery fee, 17.15 tax) and `eta_minutes` 25.
- Interview question: Why compare `created_at` to `datetime.now(timezone.utc)` instead of `order_tools.now()`? Answer: `app/cart.py` timestamps previews with real UTC time.<br>Tests that patch `order_tools.now` to a fixed past date would otherwise never expire stale previews.

## Diet enum update - 2026-12-24
- Built: Updated `EvalSessionRequest.diet` in `app/eval.py`, `VALID_DIETS`/`_valid_diet`/`_matches_diet` in `app/tools.py`, `_combined_diet` and docstring in `app/mcp_server.py`, and diet tests in `tests/test_eval.py`, `tests/test_tools.py`, `tests/test_cart.py`, and `tests/test_guardrails.py`.
- Why this way: Shared `VALID_DIETS` and `_valid_diet` from `app/tools.py` and matched `jain` via the real `jain_friendly` field; rejected treating `jain` as `veg` or keeping `vegan`/`non_veg` because the dataset explicitly records `jain_friendly` and `egg`.
- Would break if: Leaving old `vegan` or `non_veg` strings in `_combined_diet` or validators would accept removed diets or reject `jain` and `eggetarian`.
- Data fact: `data/dishes.json` has 3000 dishes tagged `veg` (2032), `nonveg` (775), and `egg` (193), with 768 `veg` dishes marked `jain_friendly: true` and 62 `nonveg` dishes carrying `egg` as an allergen.
- Interview question: Why match `eggetarian` on `veg_type` instead of `allergens`? Answer: 62 `nonveg` dishes contain `egg` as an allergen.<br>Filtering on `veg_type in {"veg", "egg"}` excludes non-veg items like Chicken Kathi Roll.

## Cart quantity and dependency pins - 2026-12-23
- Built: Capped accumulated dish lines in `app/cart.py`, added boundary coverage in `tests/test_cart.py` and `tests/test_orders.py`, and pinned runtime packages in `requirements.txt`.
- Why this way: Reject over-limit additions before cart mutation; omitted pytest because it is installed locally and is not a runtime dependency.
- Would break if: Removing the accumulated check lets individually valid additions store more than 20 of one dish.
- Data fact: `D0001` belongs to `R001` and costs 343.
- Interview question: Why check the accumulated count? Answer: Each addition may be valid while the combined line is not.<br>Rejecting before mutation preserves the cart invariant.

## MCP search response shape - 2026-12-23
- Built: Added single-block JSON list serialization in `app/mcp_server.py`, ID-bearing unique dish summaries in `app/tools.py`, and MCP/search regression tests.
- Why this way: Returned a complete `CallToolResult`; rejected the default list conversion because it flattens each restaurant into separate content blocks.
- Would break if: Returning the list directly again lets content-only clients mistake the first restaurant block for the full result.
- Data fact: Hyderabad vegetarian search yields 19 restaurants, and `R058` has distinct dish IDs sharing dish names.
- Interview question: Why include dish IDs in matching summaries? Answer: IDs distinguish dishes that share display names.<br>They allow stable deduplication and budget intersections.

## MCP bare path - 2026-12-22
- Built: Added a slashless `/mcp` ASGI route in `app/main.py` and initialization coverage for both endpoint paths in `tests/test_mcp.py`.
- Why this way: Reused the existing MCP application and mount; rejected global slash-redirect changes to avoid affecting unrelated routes.
- Would break if: Removing the explicit bare route makes POST clients that do not follow redirects fail initialization.
- Data fact: The MCP server negotiates protocol version `2025-03-26` during initialization.
- Interview question: Why adapt the ASGI scope? Answer: The bare alias needs to appear as the mounted app root.<br>This avoids redirecting while preserving the original trailing-slash mount.

## Adversarial guardrails - 2026-12-22
- Built: Added `tests/test_guardrails.py` and enforced session filters in `app/mcp_server.py` (`get_menu`, cart reads, and order placement).
- Why this way: Reused the existing diet/allergen predicates; rejected prompt-based filtering because tool results must enforce constraints.
- Would break if: Removing cart validation lets pre-existing unsafe dishes bypass an eval session during preview or ordering.
- Data fact: Eight restaurant descriptions contain instruction-like text, nine restaurants are closed, and `D0558` costs 100.
- Interview question: How are eval constraints applied to existing carts? Answer: Validate each stored dish before returning or ordering.<br>Reject the operation if any dish violates the session.

## MCP server wrappers - 2026-12-22
- Built: Added eight named wrappers in `app/mcp_server.py`, the `/mcp` mount in `app/main.py`, and `tests/test_mcp.py`.
- Why this way: Used `MCPServer` because installed MCP 2.4 lacks FastMCP; rejected separate transports to prevent tool drift.
- Would break if: Divergent tool registries could make stdio and HTTP calls behave differently.
- Data fact: `R001` is in Bengaluru; `D0010` has the `peanut` allergen.
- Interview question: Why share one registry? Answer: Both transports use the same functions.<br>Shared definitions keep names and behavior aligned.

## Eval token endpoint - 2026-12-22
- Built: Added `app/eval.py` (`create_eval_token`, `get_eval_session`, `reset_sessions`, `now`), registered its router, and added `tests/test_eval.py`.
- Why this way: Used a diet `Literal` but accepted any city; rejected dataset-city validation because grader cities may be absent.
- Would break if: Removing expiry checks lets stale tokens retrieve sessions past their lifetime.
- Data fact: `R001` is in Bengaluru; budget 400 can filter its real dish prices.
- Interview question: Why accept unknown cities? Answer: Grader constraints may name cities absent from this dataset.<br>Diet values still need strict validation.

## Order tools - 2026-12-22
- Built: Added `app/orders.py` (`place_order`, `track_order`, `cancel_order`, `now`, `reset_orders`) and `tests/test_orders.py`.
- Why this way: Reused cart functions and a patchable clock; rejected stored status snapshots because elapsed time changes.
- Would break if: Removing clock-based transitions prevents tracking and cancellation rules from advancing.
- Data fact: `D0001` has `prep_minutes` 10; `D0002` has `prep_minutes` 18.
- Interview question: Why calculate status on read? Answer: Elapsed time determines current state.<br>A stored snapshot would become stale.

## Cart tools - 2026-12-22
- Built: Added `app/cart.py` (`add_to_cart`, `view_cart`, `preview_order`, `reset_carts`) and `tests/test_cart.py`.
- Why this way: Reused search filters and a UUID-keyed dict; rejected a class to keep cart operations plain functions.
- Would break if: Removing cart state prevents repeated additions, cart inspection, and order previews.
- Data fact: `D0001` costs 343; `D0002` costs 286; `R023`'s `D0558` costs 100; `D0010` lists `peanut`.
- Interview question: Why keep one restaurant per cart? Answer: It preserves restaurant identity.<br>It prevents mixed-restaurant orders.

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
