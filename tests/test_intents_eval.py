from eval.run_intents import run_all


def test_all_forty_sample_intents_pass_end_to_end() -> None:
    summary = run_all()

    assert summary["conversations"] == 40
    assert summary["task_success"] == 40
    assert summary["constraint_violations"] == 0
    assert summary["orders_placed"] >= 25
    assert summary["tool_calls"] > summary["conversations"]
