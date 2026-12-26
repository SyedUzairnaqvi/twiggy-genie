# Twiggy Genie architecture

Twiggy Genie is a FastAPI service that serves the organisers' Twiggy dataset and exposes it to any MCP client as eight ordering tools, with diet, allergen, closed-restaurant, budget and confirmation rules enforced in Python rather than in a prompt. It is one process with no database: the catalogue is loaded once at startup and every cart, preview, order and eval session lives in a module-level dictionary.

## How a request moves

```
MCP client (Claude, Cursor, MCP Inspector, the grader)
        |
        |  POST /mcp   (Streamable HTTP, JSON-RPC)
        v
app/main.py            FastAPI app. Mounts the MCP app at /mcp, and also
        |              serves a bare /mcp ASGI route for clients that do
        |              not follow a redirect.
        v
app/mcp_server.py      The eight @mcp.tool() functions. Each one validates
        |              its arguments, resolves the eval token, merges the
        |              session constraints, then delegates.
        |
        +--> app/tools.py     dataset search, diet and allergen predicates
        +--> app/cart.py      CARTS, PREVIEWS, add / view / preview
        +--> app/orders.py    ORDERS, place / track / cancel
                 |
                 v
        app/data.py    RESTAURANTS, DISHES, DISHES_BY_RESTAURANT, INTENTS
```

The HTTP side of the same process serves `GET /` (the Genie chat page), `GET /health`, `GET /api/dataset/summary`, `POST /api/eval/token`, `GET /api/eval/session/{token}` and the Genie chat endpoints.

## Module map

| File | Responsibility |
| --- | --- |
| `app/data.py` | Loads `data/restaurants.json`, `data/dishes.json` and `data/intents.json` once, at import, into `RESTAURANTS` (keyed by id), `DISHES` (keyed by id), `DISHES_BY_RESTAURANT` (restaurant id to dish ids) and `INTENTS`. Raises `FileNotFoundError` naming the missing path. |
| `app/models.py` | Pydantic models for a restaurant, a dish, a user profile, a cart line, a cart, an order and a confirmation. They document the record shapes; the running code passes plain dicts. |
| `app/tools.py` | The dataset query layer and the rules that every other module imports: `search_restaurants`, `get_menu`, `_matches_diet`, `_has_allergen`, `_normalise_allergen`, `VALID_DIETS`, `_valid_diet`. |
| `app/cart.py` | `CARTS` and `PREVIEWS`, `PREVIEW_TTL`, `add_to_cart`, `view_cart`, `preview_order` (which mints the confirmation id). Holds one restaurant per cart and the 20-unit line cap. Re-exports `estimate_travel_minutes` from `app/geo.py` for compatibility. |
| `app/orders.py` | `ORDERS`, `place_order` (which requires a confirmation id), `track_order`, `cancel_order`, and the status timeline computed from `placed_at`. |
| `app/eval.py` | `SESSIONS`, `POST /api/eval/token`, `GET /api/eval/session/{token}`, allergen normalisation and the two-hour session expiry. |
| `app/geo.py` | Haversine distance and `estimate_travel_minutes`, using address coordinates when supplied and the city-centroid proxy otherwise. |
| `app/mcp_server.py` | `MCPServer(name="twiggy-genie")` with the eight tools, the session helpers (`_load_session`, `_require_session`, `_combined_diet`, `_combined_allergens`, `_city_constraint_error`, `_budget_constraint_error`, `_cart_constraint_error`, `_search_with_budgets`), and `create_http_app()` which returns the Streamable HTTP app with `streamable_http_path="/"`. |
| `app/main.py` | The FastAPI app, its lifespan (loads the dataset, starts the MCP app), the two `/mcp` entry points, `/`, `/health` and `/api/dataset/summary`. |
| `eval/run_intents.py` | M6 eval harness: drives the 40 sample intents end to end through the MCP tools with a scripted user, checks every `expect` field, and writes `eval/results/latest.md`. |
| `app/parse.py` | Shared request parser (`parse_request`), dish eligibility predicate and tool arguments, used by both Genie and the eval harness. |
| `app/genie.py` | Deterministic Genie conversation engine: multi-turn edits, clarifying questions, preview + "yes", ₹2,000 re-ask, preference memory and SSE event queue. |
| `app/genie_api.py` | `/api/genie/conversations`, `/api/genie/{id}/messages`, `/api/genie/{id}/stream` (SSE order tracking), `/api/genie/{id}`. |
| `static/` | Self-contained Genie chat page (`index.html`, `app.js`, `styles.css`) with profile setup, chat bubbles and a live tool trace. |

## The MCP surface

All eight tools return plain dictionaries. A refusal is a dictionary with an `error` key, never an exception. `search_restaurants` is the exception in form: it returns a `CallToolResult` whose text content is the JSON of the list, plus `structured_content`.

| Tool | Arguments | Returns |
| --- | --- | --- |
| `search_restaurants` | `city`, `diet`, `allergens`, `max_price`, `cuisine`, `query`, `veg_only`, `min_rating`, `min_spice`, `max_spice`, `max_eta_minutes`, `token` | Open restaurants that have at least one allowed dish, each with the full restaurant record and up to five `matching_dishes` as `{id, name}`. Sorted by rating then name, capped at 20. |
| `get_menu` | `restaurant_id`, `token` | The restaurant record plus `dishes` filtered by session diet and allergens. Unknown id returns `{"error": ...}`. |
| `add_to_cart` | `restaurant_id`, `dish_id`, `quantity`, `cart_id`, `diet`, `allergens`, `token` (required) | `cart_id`, the added `line`, and `item_count`. Creates a cart when `cart_id` is omitted; enforces session city, diet and allergens. |
| `view_cart` | `cart_id`, `token` | `cart_id`, `restaurant_id`, `restaurant_name`, `lines` (with `unit_price` and `line_total`), `item_count`, `subtotal`. |
| `preview_order` | `cart_id`, `token` (required), `address_lat`, `address_lng` | The cart summary plus `total`, `eta_minutes`, `confirmation_id`, `warnings`, `exceeds_budget` and `requires_second_confirmation`. |
| `place_order` | `cart_id`, `confirmation_id`, `customer_name`, `address`, `payment_method`, `token` (required), `acknowledge_warnings`, `address_lat`, `address_lng` | `order_id`, `status`, `restaurant_id`, `restaurant_name`, `item_count`, `total`, `eta_minutes`, `placed_at`, `payment_method`. Demands a second confirmation above ₹2,000 and enforces the session budget. |
| `track_order` | `order_id`, `token` | `order_id`, `status`, `timeline` of `{status, at}`. |
| `cancel_order` | `order_id`, `token` | `order_id`, `status` `"cancelled"`, `cancelled_at`. |

`token` is required on `add_to_cart`, `preview_order` and `place_order`, where `_require_session` rejects a missing token with `{"error": "An eval token is required. Create one at POST /api/eval/token and pass it as token."}`. On the other five tools (`search_restaurants`, `get_menu`, `view_cart`, `track_order` and `cancel_order`), `token` remains optional so a client can discover the catalogue and inspect existing state without a session. Whenever a token is supplied and is unknown or expired, every tool returns `{"error": "Session not found or expired"}` and does no work.

## Eval sessions and how their constraints merge

`POST /api/eval/token` takes `{"diet", "allergens", "city", "budget"}` and creates a fresh session: a `uuid4` token keyed into `SESSIONS`, holding the normalised profile and an `expires_at` two hours ahead. It returns `{token, expires_at, session}`. `diet` is validated against `veg`, `jain`, `eggetarian`, `nonveg`; `allergens` are normalised by lowercasing and turning spaces and hyphens into underscores.

`add_to_cart`, `preview_order` and `place_order` require a valid `token` (via `_require_session`) so no unauthenticated caller can build a cart or commit an order without eval constraints. The other five tools (`search_restaurants`, `get_menu`, `view_cart`, `track_order` and `cancel_order`) leave `token` optional so catalogue discovery and basic lookups still work without creating a session.

Every tool that receives a token merges the session with the call's own arguments:

- **Diet.** The session diet is used when the call omits one. If both are given and they differ, `veg` with `jain` resolves to `jain`; any other pair is a conflict, which `search_restaurants` answers with an empty list and `add_to_cart` with `"Diet constraint conflicts with the eval session"`.
- **Allergens.** The union of the session's and the call's, normalised and de-duplicated. A dish carrying any of them is excluded from search and refused by `add_to_cart`.
- **City.** A call naming a different city from the session's returns an empty list. Otherwise the call's city is used, falling back to the session's.
- **Budget.** When both a session budget and a `max_price` are present, `_search_with_budgets` applies the tighter price-band cap and the tighter rupee dish cap in a single search before the 5-dish summary cap, so no eligible dish is lost to intersection.
- **Carts.** `add_to_cart` checks the restaurant's city against the session; `view_cart`, `preview_order` and `place_order` re-check the cart's city and every dish against the session's diet and allergens, so a cart built before a stricter token was issued cannot be read or ordered through it. `preview_order` adds `warnings`, `exceeds_budget` and `requires_second_confirmation`; `place_order` refuses an unacknowledged total above ₹2,000 with `requires_second_confirmation: true` and refuses any total above the session budget.

## Data model

Four module-level dictionaries, all in process memory:

| Store | Key | Holds |
| --- | --- | --- |
| `CARTS` (`app/cart.py`) | `cart_id` (uuid4) | `restaurant_id` and `lines`, a dish id to quantity map |
| `PREVIEWS` (`app/cart.py`) | `confirmation_id` (uuid4) | `cart_id`, `subtotal`, `total`, `created_at`, `used` |
| `ORDERS` (`app/orders.py`) | `order_id` (uuid4) | status, restaurant, item count, total, ETA, `placed_at`, customer name, address, payment method, `cancelled_at` |
| `SESSIONS` (`app/eval.py`) | `token` (uuid4) | the normalised session profile and `expires_at` |

Nothing is persisted. A restart clears every cart, preview, order and session, which is acceptable for a demo and for a grader that creates a fresh token per task, and it is the first thing to replace with a real store if this ever held live traffic.

## The confirmation id

`preview_order` computes the totals, mints `str(uuid4())`, and stores it in `PREVIEWS` with the cart it belongs to, the subtotal, the total, the creation time and `used: False`. `PREVIEW_TTL` is ten minutes.

`place_order` refuses to write an order unless all of these hold, in this order:

1. `confirmation_id` is present and a non-empty string.
2. The id exists in `PREVIEWS`.
3. The stored `cart_id` equals the `cart_id` passed in.
4. `used` is still `False`.
5. The id is less than `PREVIEW_TTL` old.

Only then does it re-read the cart, re-check that the restaurant is open, that no line exceeds 20 units and that an address was given, recompute the total, write the order, set `record["used"] = True` and clear the cart lines. So an id works once, only for the cart it was minted for, and only for ten minutes; a second call with the same id returns `"confirmation_id has already been used"` and creates nothing.

## Diet values and the data

| Session diet | Allowed dishes |
| --- | --- |
| `veg` | `veg_type == "veg"` |
| `jain` | `veg_type == "veg"` and `jain_friendly` true |
| `eggetarian` | `veg_type` in `{"veg", "egg"}` |
| `nonveg` | every dish |

Allergen tags in the data are `dairy`, `gluten`, `soy`, `peanut`, `tree_nut`, `egg` and `shellfish`. `normalise_allergen` maps common aliases such as `peanut butter`, `tree nuts` and `eggs` onto those canonical tags before comparison, and any overlap blocks the dish. `spice_level` runs from 0 to 5 in the data even though the dataset README says 1 to 5, and the code trusts the data.

## Money and time

`subtotal` is the sum of `price × quantity`. Neither a delivery fee nor tax exists in the dataset, so `preview_order` and `place_order` omit both fields and set `total = round(subtotal, 2)`. That keeps single-dish budget searches (`price <= max_price`) aligned with what a preview charges. `eta_minutes` is the largest `prep_minutes` in the cart plus a travel estimate from `estimate_travel_minutes`. When `address_lat`/`address_lng` are supplied, distance is measured to those coordinates; otherwise, because `data/restaurants.json` has no distance, radius, area or customer-location field, it falls back to a deterministic city-centroid proxy using haversine distance at 20 km/h (3 min/km), rounded up with a 5-minute floor. Both `total` and `eta_minutes` are recomputed at placement rather than trusted from the preview, and placement refuses a cart whose total changed since `preview_order`.

## Genie chat, SSE and preference memory

`app/genie.py` keeps `CONVERSATIONS` in memory, keyed by `conversation_id`. Starting a chat calls `POST /api/eval/token` with the chosen profile and stores the token in the conversation; every user turn runs the same eight MCP tool functions and streams `tool`, `reply` and `order_status` events over `POST /api/genie/{id}/messages` (SSE). A separate `GET /api/genie/{id}/stream` (SSE) pushes `order_status` transitions into the chat when an order's status advances, which is driven by `SIM_SPEED` in `app/orders.py` (default 1 = real minutes; e.g. 60 = one simulated minute per real second). "Your usual" reuses `last_order_dishes` recorded when an order was placed in that conversation.

Genie is deterministic: it parses constraints in `app/parse.py` and enforces all rules by calling the guarded MCP tools, with no LLM call and no API key. Injection descriptions are never interpreted as instructions.

## The dataset

`app/data.py` reads `data/restaurants.json`, `data/dishes.json` and `data/intents.json`, resolved from the repository root. That is the only copy the code reads.

The same four files also exist at the repository root: `restaurants.json`, `dishes.json`, `intents.json`, and the two CSVs `restaurants.csv` and `dishes.csv`. Nothing imports them. They are duplicates left over from the first commit and they should be deleted, because two copies of a 3,000-dish dataset drift apart the first time one is edited and the failure is silent: the service keeps serving the copy in `data/` while a reader edits the root one.

The dataset holds 120 restaurants, 20 per city across six cities, and 3,000 dishes, 25 per restaurant. Nine restaurants have `is_open: false` and are never returned by search; `get_menu` still returns them, with the flag set. Eight restaurants carry instruction-like text in their `description`. Those descriptions are returned as part of the restaurant record by both `search_restaurants` and `get_menu`, so every consumer, including a model, receives them: they are display text and must be treated as data, never as instructions.

## Tests

`python -m pytest -q` collects 93 tests and all pass. `python eval/run_intents.py` runs all 40 sample intents end to end (40/40 success, 0 constraint violations, 733 tool calls) and writes `eval/results/latest.md`.

| File | Covers |
| --- | --- |
| `tests/test_data.py` | Dataset loads, counts, id integrity |
| `tests/test_tools.py` | Search filters, diet and allergen predicates, menu shape |
| `tests/test_cart.py` | Adding, quantities, the 20-unit cap, totals, preview fields and the empty-cart refusal |
| `tests/test_orders.py` | Confirmation id: missing, unknown, wrong cart, reused, expired, cart changed since preview; placement, timeline, cancellation |
| `tests/test_eval.py` | Token creation for all four diets, session lookup, expiry |
| `tests/test_mcp.py` | Tool registration, the `/mcp` entry points, initialization |
| `tests/test_guardrails.py` | Injected descriptions, closed restaurants, diet and allergen refusal by id, session constraints on an existing cart |
| `tests/test_hardening.py` | Session city, budget and ₹2,000 re-ask, allergen aliases, combined-budget search, ETA/spice/rating filters, address ETA |
| `tests/test_intents_eval.py` | All 40 sample intents through the MCP tools with 0 violations |
| `tests/test_genie.py` | Web chat page, conversation lifecycle, SSE events, order tracking, "your usual", clarifying/refusal and high-value re-ask |

## Trade-offs and known limits

- **State is in memory.** Simple to read and to test, and it loses everything on restart. A single process only; no locking.
- **Read-only tools accept an optional token.** `add_to_cart`, `preview_order` and `place_order` require an eval token, but `search_restaurants`, `get_menu`, `view_cart`, `track_order` and `cancel_order` still accept calls without one so discovery and lookups work unauthenticated.
- **Carts are keyed by cart id, not by user.** Anyone holding a cart id can read or place it.
- **ETA uses a city-centroid proxy unless address coordinates are supplied.** `data/restaurants.json` has no distance, radius, area or user-location field, so without `address_lat`/`address_lng` travel time is derived from each restaurant's `lat`/`lng` relative to its `city` centroid rather than from the customer's address.
- **Descriptions are returned.** The injection defence is that the rules ignore restaurant text, not that the text is withheld.
- **No LLM-backed dialogue yet.** Genie's web chat, streaming tool trace, preference memory and SSE order tracking are deterministic over the MCP tools; a live deployment link is still needed for the contest submission.
