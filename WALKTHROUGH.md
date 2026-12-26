# Twiggy Genie — AI walkthrough cheat-sheet

**Live:** `https://twiggy-genie-hzoy.onrender.com` · **MCP:** `/mcp` · **Repo:** `SyedUzairnaqvi/twiggy-genie`
**Stack:** Python 3.13, FastAPI, `mcp==2.4.0` (`MCPServer`), plain functions + type hints, no DB, no LLM key, no external requests.

## What it is, in 3 lines
1. FastAPI food-ordering service and Streamable-HTTP MCP server with **8 guarded tools** over the bundled 120-restaurant / 3,000-dish dataset.
2. Genie chat UI streams replies with a readable **tool trace** and live order-status pushes (SSE), enforcing diet, allergen, city, budget, closed-restaurant, injection, preview-and-"yes" and ₹2,000 re-confirmation rules **in code**.
3. Verified with **93 passing tests** and a **40/40, 0-violation** end-to-end eval over all 40 sample intents.

## Request flow
```
Browser (/ → static/app.js)  ──POST /api/genie/{id}/messages (SSE)──┐
MCP client (Claude/Cursor)   ──POST /mcp (JSON-RPC)─────────────────┤
POST /api/eval/token (unauthenticated) → session token             │
                                                                    v
                         app/genie.py  (deterministic turn state)  or  app/mcp_server.py (8 tools)
                                      │
              ┌───────────────────────┼───────────────────────┐
              v                       v                       v
       app/tools.py            app/cart.py             app/orders.py
     search + predicates      CARTS, PREVIEWS          ORDERS, status
              └───────────────────────┼───────────────────────┘
                                      v
                app/data.py → data/{restaurants,dishes,intents}.json
```
Shared helpers: `app/parse.py` (request parser + dish eligibility, used by Genie and `eval/run_intents.py`), `app/geo.py` (haversine + ETA). HTTP endpoints also include `/health`, `/api/dataset/summary`, `/api/genie/conversations`, `/api/genie/{id}` and `/api/genie/{id}/stream`.

## Guardrails: rule → code → proof

| Rule | Where enforced | Evidence |
|---|---|---|
| Diet (`veg`, `jain`, `eggetarian`, `nonveg`) | `_matches_diet` in `app/tools.py`; merged in `app/mcp_server.py`; re-checked on every cart read | `tests/test_tools.py`, `tests/test_guardrails.py` |
| Allergens (incl. aliases like "peanut butter") | `normalise_allergen` canonicalises to the 7 dataset tags; `_has_allergen` in search, `get_menu`, `add_to_cart`, `_cart_constraint_error` | `tests/test_hardening.py` |
| Closed restaurants | `search_restaurants` skips `is_open: false`; `add_to_cart` and `place_order` refuse them | `tests/test_guardrails.py` (all 9 closed shops) |
| Prompt injections in descriptions | `description` returned as display text only; no tool reads it for instructions; orders record the caller's address | `tests/test_guardrails.py` (all 8 injected descriptions) |
| Spice 0–5 (README says 1–5) | Trust the data: `min_spice`/`max_spice` accept 0 | `tests/test_hardening.py` |
| Session city & budget | `_city_constraint_error`, `_budget_constraint_error` in `app/mcp_server.py` | `tests/test_hardening.py` |
| Preview + "yes" | `preview_order` mints single-use UUID in `PREVIEWS`; `place_order` checks existence, cart match, unused, 10-min TTL, total unchanged | `tests/test_orders.py` |
| ₹2,000 re-confirmation | `place_order` returns `requires_second_confirmation: true` until `acknowledge_warnings` | `tests/test_hardening.py`, intent #5 |
| No invented fees | `total = round(subtotal, 2)`; ETA = `max(prep_minutes)` + travel estimate | `tests/test_cart.py` |

## Data facts worth knowing
- 120 restaurants (20/city × 6 cities), 3,000 dishes (25 each), 40 sample intents. 9 restaurants closed; 8 descriptions carry injected instructions.
- IDs are preserved verbatim (`R001`–`R120`, `D0001`–`D3000`); only `data/` is read (`app/data.py`).
- `spice_level` ranges **0–5**; `veg_type` is `veg` / `egg` / `nonveg`; `jain_friendly` is a separate boolean (768 veg dishes).
- `data/restaurants.json` has no distance/radius/user location, so ETA uses address coordinates when supplied (`address_lat`/`address_lng`), otherwise a deterministic city-centroid haversine proxy at 20 km/h with a 5-min floor.
- `Pune` has no paneer biryani and no Biryani-cuisine restaurants; `D0001` at `R001` is "Mysore Masala Dosa", ₹343, `prep_minutes` 10.

## Verification
- `python -m pytest -q` → **93 passed**
- `python eval/run_intents.py` → **40/40 success, 0 constraint violations, 26 orders placed, 733 tool calls**; report in `eval/results/latest.md`
- Live checks on Render: `GET /`, `/health`, `/api/dataset/summary`, `POST /api/eval/token`, `POST /mcp` initialize, `POST /api/genie/conversations`, `POST /api/genie/{id}/messages`, `GET /api/genie/{id}/stream` all **200**.

## Likely walkthrough questions (from the portal)

**1. Why does the confirmation id live in code?**
A model can be polite, confused, or injected — it must never be the thing that decides an order is confirmed. `preview_order` mints a `uuid4` and stores `{cart_id, total, created_at, used}` in `PREVIEWS`; `place_order` checks the id exists, matches the cart, is unused, is under 10 minutes old, and that the recomputed total equals the previewed total, then marks it used and clears the cart. A second call with the same id fails. So there is no path from "model said yes" to "order placed" without a real server-side preview and explicit acknowledgement.

**2. How does your agent decide to ask vs act?**
Genie is deterministic on purpose (`app/parse.py` + `app/genie.py`), and it acts only by calling the guarded MCP tools:
- **Ask:** vague requests ("something nice", "make it two" with no prior dish), or a total above ₹2,000 (second confirmation).
- **Refuse / offer alternative:** a named dish that violates diet, allergen, city or budget — it does not silently substitute or order it.
- **Act:** build cart → `preview_order` → wait for a literal "yes" → `place_order` with `acknowledge_warnings` only after the second confirmation.
Every rule is re-checked server-side, so even if the parser or a prompt is wrong, no unsafe order can be committed.

**3. One eval failure and what you changed.**
Intent #5 ("order 10 paneer biryanis for the office", Pune, budget ₹400) expects `asks_again_above_2000`. My parser inferred `cuisine="Biryani"` from the dish name, but Pune has no Biryani restaurants, so search returned nothing and the ₹2,000 guard was never reached. I restricted cuisine inference to explicit cuisine words ("chinese", "dessert"), generalised quantity parsing beyond "paneer", and preferred main-course dishes over desserts when substituting — then all 40 intents passed with 0 violations. Another caught bug: intersecting two capped 5-dish `matching_dishes` lists dropped eligible dishes (R001 showed 2 of 15); fixed by applying both budgets in one search before the cap.

**4. Where did AI help, and where did you check it?**
AI drafted module scaffolding and tests from the brief; I reviewed every file, ran `python -m pytest -q` and live endpoint checks after each step, and logged design choices in `NOTES.md`. The tests caught real issues (invented fees/tax, capped-list intersection, missing city/budget checks, no ₹2,000 re-ask). I intentionally did **not** delegate guardrails to a prompt.

**5. Design choices to defend**
- Plain functions + module-level dicts over classes/DB: small single-process service, fast to test; `NOTES.md` records the rejected alternative and why.
- Status computed from `placed_at` (scaled by `SIM_SPEED`) rather than a stored snapshot, so tracking can't go stale.
- Exactly the 8 required MCP tools; both `/mcp` and `/mcp/` work without a redirect; errors are `{"error": ...}` dicts, never exceptions.

## Honest limits (say these yourself before they ask)
- No real signup/login or persisted per-user data: anonymous eval tokens + in-memory state, so a restart clears carts, sessions and orders.
- Genie is deterministic, not LLM-backed; it handles the common phrasings and multi-turn flows, not arbitrary free-form or Hinglish input.
- MCP token is passed as a tool argument, not an `Authorization: Bearer` header; no typed output schemas.
- ETA falls back to a city-centroid proxy when address coordinates aren't supplied.
- Render's free instance sleeps after 15 min idle (~50 s wake-up); hit `/health` before the walkthrough.
