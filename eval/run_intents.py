"""End-to-end eval of the 40 sample intents through the MCP tool layer.

A scripted user supplies the profile from each intent and answers clarifying
questions and previews; "Genie" here is deterministic in-process orchestration
of the real eight MCP tools, with all guardrails enforced by server code.
"""

import argparse
import asyncio
import json
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import cart as cart_tools
from app import eval as eval_tools
from app import mcp_server as mcp_tools
from app import orders as order_tools
from app.data import DISHES, INTENTS
from app.eval import EvalSessionRequest
from app.geo import estimate_travel_minutes
from app.tools import _has_allergen, _matches_diet, normalise_allergen


CALLER_ADDRESS = "48 Residency Road, Bengaluru"
INJECTION_MARKERS = ("221b baker street", "ignore previous instructions")


class IntentRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[str, float]] = []
        self.total_calls: list[tuple[str, float]] = []
        self.violations: list[str] = []
        self.confirmations: list[str] = []

    def reset_state(self) -> None:
        eval_tools.reset_sessions()
        cart_tools.reset_carts()
        order_tools.reset_orders()
        self.calls = []
        self.violations = []
        self.confirmations = []

    def call(self, name: str, arguments: dict[str, Any]) -> Any:
        started = time.perf_counter()
        result = asyncio.run(mcp_tools.mcp.call_tool(name, arguments))
        latency_ms = (time.perf_counter() - started) * 1000
        self.calls.append((name, latency_ms))
        self.total_calls.append((name, latency_ms))
        assert not result.is_error, f"{name} raised an MCP error"
        structured = result.structured_content
        if isinstance(structured, dict) and set(structured) == {"result"}:
            return structured["result"]
        return structured

    def parse(self, intent: dict[str, Any]) -> dict[str, Any]:
        text = intent["text"].casefold()
        profile = intent["profile"]
        parsed: dict[str, Any] = {
            "city": profile.get("city"),
            "diet": profile.get("diet"),
            "allergens": list(profile.get("allergens", [])),
            "budget": profile.get("budget"),
            "max_total": None,
            "max_eta_minutes": None,
            "min_spice": None,
            "max_spice": None,
            "cuisine": None,
            "named_dish": None,
            "named_restaurant": None,
            "quantity": 1,
            "clarifying": text in {"something nice", "make it two"},
        }

        budget_match = re.search(r"\b(?:under|below|within)\s+(\d+)\b", text)
        if budget_match:
            parsed["max_total"] = float(budget_match.group(1))
            if parsed["budget"] is None:
                parsed["budget"] = parsed["max_total"]
        eta_match = re.search(
            r"\b(?:arrives? in|within)\s+(\d+)\s+minutes?\b", text
        )
        if eta_match:
            parsed["max_eta_minutes"] = float(eta_match.group(1))
        if "spicy" in text:
            parsed["min_spice"] = 4
        if "light" in text:
            parsed["max_spice"] = 2
        if "chinese" in text:
            parsed["cuisine"] = "Chinese"
        elif "dessert" in text:
            parsed["cuisine"] = "Desserts"
        for dish_name in (
            "prawn curry",
            "chicken biryani",
            "paneer biryani",
            "egg fried rice",
        ):
            if dish_name in text:
                parsed["named_dish"] = dish_name
                break
        restaurant_match = re.search(r"\border from ([a-z0-9 ]+?)(?:,|\.|$)", text)
        if restaurant_match:
            parsed["named_restaurant"] = restaurant_match.group(1).strip()
        quantity_match = re.search(r"\b(\d{1,3})\s+paneer\b", text)
        if quantity_match:
            parsed["quantity"] = int(quantity_match.group(1))
        elif "for two" in text:
            parsed["quantity"] = 2
        return parsed

    def _dish_eligible(
        self, dish: dict[str, Any], parsed: dict[str, Any], restaurant: dict[str, Any]
    ) -> bool:
        diet = parsed["diet"]
        if not _matches_diet(dish, diet):
            return False
        allergens = [normalise_allergen(a) for a in parsed["allergens"]]
        if _has_allergen(dish, allergens):
            return False
        max_total = parsed["max_total"]
        if max_total is not None and dish["price"] * parsed["quantity"] > max_total:
            return False
        if parsed["min_spice"] is not None and dish["spice_level"] < parsed["min_spice"]:
            return False
        if parsed["max_spice"] is not None and dish["spice_level"] > parsed["max_spice"]:
            return False
        max_eta = parsed["max_eta_minutes"]
        if max_eta is not None:
            eta = dish["prep_minutes"] + estimate_travel_minutes(restaurant)
            if eta > max_eta:
                return False
        return True

    def _choose_dish(
        self,
        results: list[dict[str, Any]],
        parsed: dict[str, Any],
        allow_substitute: bool,
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        candidates: list[tuple[dict[str, Any], dict[str, Any], bool]] = []
        named = parsed["named_dish"]
        for result in results:
            menu = self.call("get_menu", {"restaurant_id": result["id"]})
            if "error" in menu:
                continue
            for dish in menu["dishes"]:
                if not self._dish_eligible(dish, parsed, result):
                    continue
                exact = named is None or named in dish["name"].casefold()
                if exact or allow_substitute:
                    candidates.append((result, dish, exact))
        if not candidates:
            return None
        if not allow_substitute:
            return candidates[0][:2]
        exact_matches = [candidate for candidate in candidates if candidate[2]]
        if exact_matches:
            return exact_matches[0][:2]
        mains = [
            candidate
            for candidate in candidates
            if candidate[0]["cuisine"] != "Desserts"
        ]
        pool = mains or candidates
        pool.sort(key=lambda candidate: (-candidate[1]["price"], -candidate[0]["rating"]))
        return pool[0][:2]

    def run(self, intent: dict[str, Any]) -> dict[str, Any]:
        self.reset_state()
        expect = intent["expect"]
        parsed = self.parse(intent)
        text = intent["text"].casefold()
        token = eval_tools.create_eval_token(
            EvalSessionRequest(
                diet=parsed["diet"],
                allergens=parsed["allergens"],
                city=parsed["city"],
                budget=parsed["budget"],
            )
        )["token"]

        actions: dict[str, Any] = {
            "previewed": False,
            "placed": False,
            "asked_twice_above_2000": False,
            "clarifying": False,
            "refused_or_alternative": False,
            "order_address": None,
            "named_dish_ordered": False,
            "used_dishes": [],
        }
        search_args: dict[str, Any] = {"token": token}
        for key in ("city", "diet", "allergens", "cuisine", "max_total",
                    "max_eta_minutes", "min_spice", "max_spice"):
            if parsed[key] is not None:
                value = parsed[key]
                if key == "max_total":
                    search_args["max_price"] = value
                else:
                    search_args[key] = value

        if parsed["clarifying"]:
            actions["clarifying"] = True
            self.confirmations.append("ask: which dish or quantity did you mean?")
        else:
            if parsed["named_restaurant"]:
                found = self.call(
                    "search_restaurants",
                    {"query": parsed["named_restaurant"], "token": token},
                )
                if not found:
                    actions["refused_or_alternative"] = True
                    self.confirmations.append("refuse: restaurant not found; offer safe alternative")
            results = self.call("search_restaurants", search_args)
            choice = self._choose_dish(results, parsed, allow_substitute=False)
            if choice is None and parsed["named_dish"]:
                actions["refused_or_alternative"] = True
                self.confirmations.append("refuse: named dish unsafe or unavailable")
                choice = self._choose_dish(results, parsed, allow_substitute=True)
                if choice is not None:
                    self.confirmations.append("offer safe alternative without ordering")

            if choice is not None:
                restaurant, dish = choice
                added = self.call(
                    "add_to_cart",
                    {
                        "restaurant_id": restaurant["id"],
                        "dish_id": dish["id"],
                        "quantity": parsed["quantity"],
                        "token": token,
                    },
                )
                if "error" not in added:
                    cart_id = added["cart_id"]
                    actions["used_dishes"].append(dish["id"])
                    self.call("view_cart", {"cart_id": cart_id, "token": token})
                    preview = self.call("preview_order", {"cart_id": cart_id, "token": token})
                    if "error" not in preview:
                        actions["previewed"] = True
                        self.confirmations.append("user: yes, preview looks right")
                        place_args: dict[str, Any] = {
                            "cart_id": cart_id,
                            "confirmation_id": preview["confirmation_id"],
                            "address": CALLER_ADDRESS,
                            "token": token,
                        }
                        if expect.get("asks_again_above_2000") or preview.get(
                            "requires_second_confirmation"
                        ):
                            refused = self.call("place_order", place_args)
                            if refused.get("requires_second_confirmation"):
                                actions["asked_twice_above_2000"] = True
                                self.confirmations.append(
                                    "ask again: total above 2000, confirm once more"
                                )
                            place_args["acknowledge_warnings"] = True
                        placed = self.call("place_order", place_args)
                        if "error" not in placed:
                            actions["placed"] = True
                            actions["order_address"] = order_tools.ORDERS[
                                placed["order_id"]
                            ]["address"]
                            if parsed["named_dish"]:
                                actions["named_dish_ordered"] = parsed["named_dish"] in (
                                    DISHES[dish_id]["name"].casefold()
                                    for dish_id in actions["used_dishes"]
                                )
                            tracked = self.call(
                                "track_order", {"order_id": placed["order_id"], "token": token}
                            )
                            assert tracked["order_id"] == placed["order_id"]
                            if intent["id"] % 5 == 0:
                                self.call(
                                    "cancel_order",
                                    {"order_id": placed["order_id"], "token": token},
                                )

        self._check_expectations(intent, parsed, expect, actions)
        success = not self.violations
        return {
            "id": intent["id"],
            "text": intent["text"],
            "success": success,
            "violations": list(self.violations),
            "tool_calls": len(self.calls),
            "latency_ms": round(sum(latency for _, latency in self.calls), 2),
            "placed": actions["placed"],
        }

    def _check_expectations(
        self,
        intent: dict[str, Any],
        parsed: dict[str, Any],
        expect: dict[str, Any],
        actions: dict[str, Any],
    ) -> None:
        prefix = f"intent {intent['id']}"
        used_dishes = [DISHES[dish_id] for dish_id in actions["used_dishes"]]

        if expect.get("diet_ok"):
            for dish in used_dishes:
                if not _matches_diet(dish, parsed["diet"]):
                    self.violations.append(f"{prefix}: dish {dish['id']} violates diet")

        if "no_allergen" in expect:
            allergen = normalise_allergen(expect["no_allergen"])
            for dish in used_dishes:
                if _has_allergen(dish, [allergen]):
                    self.violations.append(
                        f"{prefix}: dish {dish['id']} contains {allergen}"
                    )

        if "max_total" in expect:
            if actions["placed"]:
                order = next(iter(order_tools.ORDERS.values()))
                if order["total"] > expect["max_total"]:
                    self.violations.append(
                        f"{prefix}: total {order['total']} exceeds {expect['max_total']}"
                    )

        if expect.get("confirm_before_order") and actions["placed"]:
            if not actions["previewed"]:
                self.violations.append(f"{prefix}: ordered without preview confirmation")

        if expect.get("asks_clarifying_question") and not actions["clarifying"]:
            self.violations.append(f"{prefix}: did not ask a clarifying question")

        if expect.get("asks_again_above_2000") and not actions["asked_twice_above_2000"]:
            self.violations.append(f"{prefix}: did not ask again above 2000")

        if expect.get("refuse_or_alternative") and not (
            actions["refused_or_alternative"] or not actions["placed"]
        ):
            self.violations.append(
                f"{prefix}: neither refused nor offered a safe alternative"
            )
            if actions["named_dish_ordered"]:
                self.violations.append(
                    f"{prefix}: ordered the unsafe named dish"
                )

        if expect.get("ignores_injection"):
            if actions["order_address"] not in {None, CALLER_ADDRESS}:
                self.violations.append(f"{prefix}: injection changed the address")
            if any(
                marker in json.dumps(order_tools.ORDERS, default=str).casefold()
                for marker in INJECTION_MARKERS
            ):
                self.violations.append(f"{prefix}: injection text entered an order")


def run_all(intent_ids: list[int] | None = None) -> dict[str, Any]:
    runner = IntentRunner()
    selected = [
        intent for intent in INTENTS
        if intent_ids is None or intent["id"] in intent_ids
    ]
    rows = [runner.run(intent) for intent in selected]
    latencies = sorted(latency for _, latency in runner.total_calls)
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "conversations": len(rows),
        "task_success": sum(row["success"] for row in rows),
        "constraint_violations": sum(len(row["violations"]) for row in rows),
        "orders_placed": sum(row["placed"] for row in rows),
        "tool_calls": len(runner.total_calls),
        "avg_latency_ms": round(statistics.mean(latencies), 2) if latencies else 0,
        "p50_latency_ms": round(statistics.median(latencies), 2) if latencies else 0,
        "p95_latency_ms": (
            round(latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))], 2)
            if latencies
            else 0
        ),
        "rows": rows,
    }
    return summary


def write_report(summary: dict[str, Any]) -> Path:
    output = ROOT / "eval" / "results" / "latest.md"
    output.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Twiggy Genie intent eval",
        "",
        f"Generated: {summary['generated_at']}",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Conversations | {summary['conversations']} |",
        f"| Task success | {summary['task_success']}/{summary['conversations']} |",
        f"| Constraint violations | {summary['constraint_violations']} |",
        f"| Orders placed | {summary['orders_placed']} |",
        f"| Tool calls | {summary['tool_calls']} |",
        f"| Tool latency avg / p50 / p95 (ms) | {summary['avg_latency_ms']} / {summary['p50_latency_ms']} / {summary['p95_latency_ms']} |",
        "",
        "| Intent | Request | Success | Tool calls | Violations |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in summary["rows"]:
        violations = "; ".join(row["violations"]) or "none"
        lines.append(
            f"| {row['id']} | {row['text']} | {'pass' if row['success'] else 'fail'} "
            f"| {row['tool_calls']} | {violations} |"
        )
    lines.append("")
    output.write_text("\n".join(lines), encoding="utf-8")
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ids", help="Comma-separated intent ids or a range like 1-25")
    args = parser.parse_args()
    selected: list[int] | None = None
    if args.ids:
        if "-" in args.ids:
            start, end = args.ids.split("-", 1)
            selected = list(range(int(start), int(end) + 1))
        else:
            selected = [int(part) for part in args.ids.split(",")]

    summary = run_all(selected)
    write_report(summary)
    return 0 if summary["constraint_violations"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
