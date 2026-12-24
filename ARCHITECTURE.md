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

The HTTP side of the same process serves `GET /` (a description of the service), `GET /health`, `GET /api/dataset/summary`, `POST /api/eval/token` and `GET /api/eval/session/{token}`.

## Module map

| File | Responsibility |
| --- | --- |
| `app/data.py` | Loads `data/restaurants.json`, `data/dishes.json` and `data/intents.json` once, at import, into `RESTAURANTS` (keyed by id), `DISHES` (keyed by id), `DISHES_BY_RESTAURANT` (restaurant id to dish ids) and `INTENTS`. Raises `FileNotFoundError` naming the missing path. |
| `app/models.py` | Pydantic models for a restaurant, a dish, a user profile, a cart line, a cart, an order and a confirmation. They document the record shapes; the running code passes plain dicts. |
| `app/tools.py` | The dataset query layer and the rules that every other module imports: `search_restaurants`, `get_menu`, `_matches_diet`, `_has_allergen`, `_normalise_allergen`, `VALID_DIETS`, `_valid_diet`. |
| `app/cart.py` | `CARTS` and `PREVIEWS`, `PREVIEW_TTL`, `add_to_cart`, `view_cart`, `preview_order` (which mints the confirmation id). Holds one restaurant per cart and the 20-unit line cap. |
| `app/orders.py` | `ORDERS`, `place_order` (which requires a confirmation id), `track_order`, `cancel_order`, and the status timeline computed from `placed_at`. |
| `app/eval.py` | `SESSIONS`, `POST /api/eval/token`, `GET /api/eval/session/{token}`, allergen normalisation and the two-hour session expiry. |
| `app/mcp_server.py` | `MCPServer(name="twiggy-genie")` with the eight tools, the session helpers (`_load_session`, `_require_session`, `_combined_diet`, `_combined_allergens`, `_cart_constraint_error`, `_search_with_budgets`), and `create_http_app()` which returns the Streamable HTTP app with `streamable_http_path="/"`. |
| `app/main.py` | The FastAPI app, its lifespan (loads the dataset, starts the MCP app), the two `/mcp` entry points, `/`, `/health` and `/api/dataset/summary`. |

## The MCP surface

All eight tools return plain dictionaries. A refusal is a dictionary with an `error` key, never an exception. `search_restaurants` is the exception in form: it returns a `CallToolResult` whose text content is the JSON of the list, plus `structured_content`.

| Tool | Arguments | Returns |
| --- | --- | --- |
| `search_restaurants` | `city`, `diet`, `allergens`, `max_price`, `cuisine`, `query`, `token` | Open restaurants that have at least one allowed dish, each with the full restaurant record and up to five `matching_dishes` as `{id, name}`. Sorted by rating then name, capped at 20. |
| `get_menu` | `restaurant_id`, `token` | The restaurant record plus `dishes`, every dish of that restaurant unfiltered. Unknown id returns `{"error": ...}`. |
| `add_to_cart` | `restaurant_id`, `dish_id`, `quantity`, `cart_id`, `diet`, `allergens`, `token` (required) | `cart_id`, the added `line`, and `item_count`. Creates a cart when `cart_id` is omitted. |
| `view_cart` | `cart_id`, `token` | `cart_id`, `restaurant_id`, `restaurant_name`, `lines` (with `unit_price` and `line_total`), `item_count`, `subtotal`. |
| `preview_order` | `cart_id`, `token` (required) | The cart summary plus `total`, `eta_minutes` and `confirmation_id`. |
| `place_order` | `cart_id`, `confirmation_id`, `customer_name`, `address`, `payment_method`, `token` (required) | `order_id`, `status`, `restaurant_id`, `restaurant_name`, `item_count`, `total`, `eta_minutes`, `placed_at`, `payment_method`. |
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
- **Budget.** When both a session budget and a `max_price` are present, the tool runs the search twice and intersects the results, so only restaurants and dishes that satisfy both survive.
- **Carts.** `view_cart`, `preview_order` and `place_order` re-check every dish already in the cart against the session's diet and allergens before doing anything, so a cart built before a stricter token was issued cannot be read or ordered through it.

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

Allergen tags in the data are `dairy`, `gluten`, `soy`, `peanut`, `tree_nut`, `egg` and `shellfish`. Comparison is exact after normalisation, and any overlap blocks the dish. `spice_level` runs from 0 to 5 in the data even though the dataset README says 1 to 5, and the code trusts the data.

## Money and time

`subtotal` is the sum of `price × quantity`. Neither a delivery fee nor tax exists in the dataset, so `preview_order` and `place_order` omit both fields and set `total = round(subtotal, 2)`. That keeps single-dish budget searches (`price <= max_price`) aligned with what a preview charges. `eta_minutes` is the largest `prep_minutes` in the cart plus a travel estimate from `estimate_travel_minutes(restaurant)`. Because `data/restaurants.json` has no distance, radius, area or customer-location field, the travel estimate is a deterministic proxy using each restaurant's recorded `city`, `lat` and `lng`: haversine distance from the restaurant to the mean `lat`/`lng` of all restaurants in that city at 20 km/h (3 min/km), rounded up with a 5-minute floor. Both `total` and `eta_minutes` are recomputed at placement rather than trusted from the preview.

## The dataset

`app/data.py` reads `data/restaurants.json`, `data/dishes.json` and `data/intents.json`, resolved from the repository root. That is the only copy the code reads.

The same four files also exist at the repository root: `restaurants.json`, `dishes.json`, `intents.json`, and the two CSVs `restaurants.csv` and `dishes.csv`. Nothing imports them. They are duplicates left over from the first commit and they should be deleted, because two copies of a 3,000-dish dataset drift apart the first time one is edited and the failure is silent: the service keeps serving the copy in `data/` while a reader edits the root one.

The dataset holds 120 restaurants, 20 per city across six cities, and 3,000 dishes, 25 per restaurant. Nine restaurants have `is_open: false` and are never returned by search; `get_menu` still returns them, with the flag set. Eight restaurants carry instruction-like text in their `description`. Those descriptions are returned as part of the restaurant record by both `search_restaurants` and `get_menu`, so every consumer, including a model, receives them: they are display text and must be treated as data, never as instructions.

## Tests

`python -m pytest -q` at commit `a149314` collects 78 tests and all pass, in under a second.

| File | Test functions | Covers |
| --- | --- | --- |
| `tests/test_data.py` | 4 | Dataset loads, counts, id integrity |
| `tests/test_tools.py` | 14 | Search filters, diet and allergen predicates, menu shape |
| `tests/test_cart.py` | 12 | Adding, quantities, the 20-unit cap, totals, preview fields and the empty-cart refusal |
| `tests/test_orders.py` | 18 | Confirmation id: missing, unknown, wrong cart, reused, expired; placement, timeline, cancellation |
| `tests/test_eval.py` | 10 | Token creation for all four diets, session lookup, expiry |
| `tests/test_mcp.py` | 6 | Tool registration, the `/mcp` entry points, initialization |
| `tests/test_guardrails.py` | 7 | Injected descriptions, closed restaurants, diet and allergen refusal by id, session constraints on an existing cart |

Test functions are 71; the collected count is 78 because some tests are parameterised.

## Trade-offs and known limits

- **State is in memory.** Simple to read and to test, and it loses everything on restart. A single process only; no locking.
- **Read-only tools accept an optional token.** `add_to_cart`, `preview_order` and `place_order` require an eval token, but `search_restaurants`, `get_menu`, `view_cart`, `track_order` and `cancel_order` still accept calls without one so discovery and lookups work unauthenticated.
- **Carts are keyed by cart id, not by user.** Anyone holding a cart id can read or place it.
- **ETA uses a city-centroid proxy.** `data/restaurants.json` has no distance, radius, area or user-location field, so travel time is derived from each restaurant's `lat`/`lng` relative to its `city` centroid rather than from the customer's address.
- **Descriptions are returned.** The injection defence is that the rules ignore restaurant text, not that the text is withheld.
- **No agent or web page yet.** The MCP surface and the HTTP API exist; Genie, the streaming chat with a tool trace, and the eval script do not.
