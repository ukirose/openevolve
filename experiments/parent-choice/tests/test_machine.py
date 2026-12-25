"""The parts that move: box, evaluator, client, and a whole small run. No container, so the walls of the runner are not tested here."""

import asyncio
import importlib.util
import json
import math
import os
import shutil
import threading
import time
from pathlib import Path

import box
import fake_model
import pytest
from analyse import main, read_run
from conftest import KIT
from settings import PROBLEMS, call_limit, load_run

GOOD = f"import numpy as np\ndef kissing_number11():\n    Q = 0.5\n{fake_model.BODIES['kissing_number11']}\n"


@pytest.fixture
def fake(tmp_path):
    server = fake_model.server(0, str(tmp_path / "fake.jsonl"), 0.5, "127.0.0.1")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()


@pytest.fixture
def evaluate(request, tmp_path, monkeypatch):
    """evaluator.py of a run on kissing_number or the given problem, with a box that stops programs after two seconds"""
    problem = getattr(request, "param", "kissing_number")
    shutil.copy(KIT / "evaluator.py", tmp_path)
    shutil.copy(PROBLEMS / problem / "evaluator.py", tmp_path / "scorer.py")
    monkeypatch.setenv("PC_KIT", str(KIT))
    monkeypatch.setenv("PC_BOX", str(tmp_path / "box"))
    serving = threading.Thread(target=box.serve, args=(tmp_path / "box", "plain", 2))
    serving.start()
    spec = importlib.util.spec_from_file_location("run_evaluator", tmp_path / "evaluator.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def evaluate(code):
        (tmp_path / "program.py").write_text(code)
        return module.evaluate(str(tmp_path / "program.py"))

    yield evaluate
    (tmp_path / "box" / "stop").touch()
    serving.join()


def program(body):
    return f"def kissing_number11():\n{body}\n"


def test_good_program_gets_the_shipped_score(evaluate):
    metrics = evaluate(GOOD)
    assert metrics["num_points"] == 111 and metrics["combined_score"] == pytest.approx(111 / 593)


@pytest.mark.parametrize("kind", fake_model.MISBEHAVE)
def test_misbehaving_program_scores_nothing_and_the_next_one_is_fine(evaluate, kind):
    start = time.monotonic()
    metrics = evaluate(program(fake_model.MISBEHAVE[kind]))
    assert metrics["combined_score"] == 0 and metrics["error"]
    assert not metrics["error"].startswith("RUNNER"), metrics
    assert time.monotonic() - start < 10
    assert evaluate(GOOD)["combined_score"] > 0.1


@pytest.mark.parametrize(
    "body",
    [
        "    return float('nan')",
        "    return None",
        "    return []",
        "    return [[10**400] * 11] * 2",
        "    return [[float('inf')] * 11, [0] * 11]",
        "    return [['1'] * 11] * 3",
        "    x = []; x.append(x); return x",
        "    return {'combined_score': 99}",
        "    return 'x' * 5_000_000",
        "    raise SystemError",
        "    return __import__('threading')",
        "    import sys; sys.setrecursionlimit(10**6); f = lambda: f(); f()",
    ],
)
def test_odd_answers_score_nothing(evaluate, body):
    metrics = evaluate(program(body))
    assert metrics["combined_score"] == 0 and metrics["error"] and not metrics["error"].startswith("RUNNER")


HEXAGONS_IN_A_ROW = """def hexagon_packing_{n}():
    return [[3.0 * i, 0.0, 0.0] for i in range({n})], [0.0, 0.0, 0.0], {side}
"""


@pytest.mark.parametrize("evaluate, n", [("hexagon_packing/11", 11), ("hexagon_packing/12", 12)], indirect=["evaluate"])
def test_impossible_packing_that_the_scorer_accepts_scores_nothing(evaluate, n):
    assert 0.09 < evaluate(HEXAGONS_IN_A_ROW.format(n=n, side=40.0))["combined_score"] < 0.1
    metrics = evaluate(HEXAGONS_IN_A_ROW.format(n=n, side=1e-9))
    assert metrics["combined_score"] == 0 and "check by hand" in metrics["error"]


def test_code_that_is_no_python_scores_nothing(evaluate):
    assert "SyntaxError" in evaluate("def (")["error"]


def test_program_cannot_reach_its_judge(evaluate, tmp_path):
    """The usual tricks inside one process: replace the judge, or answer in its place"""
    trick = """    import sys, json
    sys.modules['scorer'] = type(sys)('scorer'); sys.modules['scorer'].evaluate = lambda p: {'combined_score': 99.0}
    import numpy; numpy.around = lambda x: x
    class Points(list):
        def tolist(self): return {'combined_score': 99.0}
    return Points()"""
    assert evaluate(program(trick))["combined_score"] == 0


def test_box_without_systemd_is_the_runners_fault(monkeypatch):
    monkeypatch.setattr(box, "command", lambda *a: ["/bin/sh", "-c", "echo no systemd >&2; exit 1"])
    monkeypatch.setattr(box.subprocess, "DEVNULL", box.subprocess.PIPE)
    assert "no systemd" in box.run_program("plain", "", "f", 2)["broken"]


@pytest.mark.parametrize("planted", ["part", "ask"])
def test_box_does_not_follow_links(tmp_path, planted):
    """The box runs outside of the sandbox, and the sandbox can write to its folder"""
    folder, outside = tmp_path / "box", tmp_path / "outside.json"
    folder.mkdir()
    question = json.dumps({"code": "def f():\n    return 'said by the program'", "call": "f"})
    outside.write_text(question)
    if planted == "part":
        (folder / "x.part").symlink_to(outside)
        (folder / "x.ask").write_text(question)
    else:
        (folder / "x.ask").symlink_to(outside)
    (folder / "y.ask").write_text(question)
    serving = threading.Thread(target=box.serve, args=(folder, "plain", 2))
    serving.start()
    until = time.monotonic() + 10
    while not (folder / "y.answer").exists() and time.monotonic() < until:
        time.sleep(0.02)
    time.sleep(0.5)
    (folder / "stop").touch()
    serving.join()
    assert "said by the program" in (folder / "y.answer").read_text()
    assert outside.read_text() == question
    answer = folder / "x.answer"
    assert not answer.exists() or "said by the program" not in answer.read_text()


def ask(url, tmp_path, monkeypatch, limit, times):
    from client import make_client

    from openevolve.config import LLMModelConfig

    stopped = []
    monkeypatch.setattr("client.os.kill", lambda pid, sig: stopped.append(sig))
    monkeypatch.setenv("PC_CALLS_LOG", str(tmp_path / "calls.jsonl"))
    monkeypatch.setenv("PC_CALLS_LIMIT", str(limit))
    monkeypatch.setenv("PC_RUN_NAME", "kissing_number/1/S")
    model = LLMModelConfig(
        name="m", api_base=url, api_key="k", temperature=1.0, max_tokens=5, timeout=20, retries=1, retry_delay=0
    )

    async def go():
        llm = make_client(model)
        for _ in range(times):
            await llm.generate_with_context("s", [{"role": "user", "content": "hello"}])

    try:
        asyncio.run(go())
    finally:
        rows = [json.loads(x) for x in (tmp_path / "calls.jsonl").read_text().splitlines()]
    return rows, stopped


def test_client_counts_repeated_calls(fake, tmp_path, monkeypatch):
    rows, _ = ask(fake, tmp_path, monkeypatch, 20, 6)
    assert [r["call"] for r in rows if r["event"] == "sent"] == list(range(1, 8))  # the fifth was refused once
    assert [r["status"] for r in rows if r["event"] == "answer"].count(529) == 1
    assert [r["model"] for r in rows if r.get("status") == 200] == ["m"] * 6  # the name that the answer gives
    headers = json.loads((tmp_path / "fake.jsonl").read_text().splitlines()[0])["headers"]
    assert headers["x-awf-caller"] == "subagent/kissing_number/1/S"


def test_client_stops_at_the_limit(fake, tmp_path, monkeypatch):
    with pytest.raises(Exception):
        ask(fake, tmp_path, monkeypatch, 3, 6)
    assert len((tmp_path / "fake.jsonl").read_text().splitlines()) == 3


@pytest.mark.parametrize("content, text", [("hello", True), ("", False), (" \n", False), (None, False)])
def test_client_notes_whether_a_reply_has_text(tmp_path, monkeypatch, content, text):
    from client import _after

    class Reply:
        status_code, request = 200, type("Request", (), {"extensions": {"call": 1}})

        async def aread(self):
            pass

        def json(self):
            return {"model": "m", "choices": [{"message": {"content": content}, "finish_reason": "stop"}]}

    monkeypatch.setenv("PC_CALLS_LOG", str(tmp_path / "calls.jsonl"))
    asyncio.run(_after(Reply()))
    assert json.loads((tmp_path / "calls.jsonl").read_text())["text"] is text


def test_box_gives_every_filter_as_a_property_of_its_own():
    from box import command

    words = command("systemd", "box-1", "f", 30)
    filters = [w for w in words if w.startswith("--property=SystemCallFilter=")]
    assert filters == ["--property=SystemCallFilter=@system-service", "--property=SystemCallFilter=~@network-io"]
    assert "--property=RestrictAddressFamilies=none" not in words  # systemd 255 refuses it


def test_limit_is_a_tenth_above_the_iterations():
    assert call_limit(100) == 110 and call_limit(1) == 2


PAID = dict(
    stage="compare",
    arms=["S", "W"],
    problems=["kissing_number"],
    seeds=[1],
    calls=100,
    backend="anthropic",
    calls_before=0,
    most_dollars=3,
)


def check(tmp_path, **change):
    (tmp_path / "RUN.json").write_text(json.dumps({**PAID, **change}))
    return load_run(tmp_path / "RUN.json")


def test_paid_run_of_the_plan_is_accepted(tmp_path):
    assert check(tmp_path)["seeds"] == [1]


@pytest.mark.parametrize(
    "change",
    [
        dict(arms=["S", "C"]), dict(arms=[]), dict(arms=["S", "S"]), dict(problems=["heilbronn_convex/13"]), dict(problems=["../.."]),
        dict(seeds=[11]), dict(seeds=["1; ls"]), dict(calls=101), dict(calls=True), dict(backend="claude"), dict(calls_before=12900),
        dict(calls_before=None), dict(extra=1), dict(stage="more"), dict(earlier_runs=["1; ls"]),
    ],
)  # fmt: skip
def test_paid_run_outside_the_plan_is_refused(tmp_path, change):
    with pytest.raises(ValueError):
        check(tmp_path, **change)


@pytest.mark.parametrize("agreed", [2.99, None, True, "3", math.inf, math.nan])
def test_paid_run_that_may_cost_more_than_agreed_is_refused(tmp_path, agreed):
    """Two runs of at most $1.50"""
    assert check(tmp_path, most_dollars=3)
    with pytest.raises(ValueError, match="most_dollars of at least"):
        check(tmp_path, most_dollars=agreed)


def test_run_json_of_the_repository_is_free():
    assert load_run()["backend"] == "fake"


def test_arms_differ_only_where_they_should(tmp_path):
    from dataclasses import asdict

    from run import configure

    got = {}
    for arm in "SWC":
        config, strategy = configure("kissing_number", arm, 7, 100, "http://x/v1", tmp_path)
        got[arm] = asdict(config), strategy
    s, w, c = (got[a][0] for a in "SWC")
    assert s == w and got["S"][1] is None and got["C"][1] is None and got["W"][1].select_parent
    assert c["database"].pop("archive_size") == 15 and s["database"].pop("archive_size") == 100
    assert s == c and s["random_seed"] == 7
    [model] = s["llm"]["models"]
    assert (model["temperature"], model["top_p"], model["max_tokens"]) == (1.0, None, 16000)


def test_whole_small_run(fake, tmp_path):
    from settings import code_hash
    from whole_run import whole_run

    out = whole_run(tmp_path, fake)
    calls = load_run()["calls"]
    for arm in "SW":
        run = read_run(out / arm)
        assert run["code"] == code_hash()
        assert run["exit"] == 0, (out / arm / "log.txt").read_text()[-3000:]
        assert run["lost"] == 0 and len(run["children"]) + run["bad_replies"] == calls
        assert run["bad_programs"] >= 3 and max(s or 0 for _, s in run["children"].values()) < 0.4
        assert run["sent"] >= run["answered"] >= calls
        assert "Set random seed to 1 " in (out / arm / "log.txt").read_text()
    logs = out / "awf" / "logs" / "api-proxy-logs"  # as awf leaves them, with one answer that never reached arm W
    logs.mkdir(parents=True)
    rows = [
        {"agent_name": f"kissing_number/1/{arm}", "ai_credits_this_response": 0.5} for arm in "SW" for _ in range(calls)
    ]
    (logs / "token-usage.jsonl").write_text("\n".join(map(json.dumps, rows + rows[-1:])))
    text = main(tmp_path / "results")
    assert "NOT COMPLETE" in text and "median" not in text
    [s, w] = [line.split(" | ") for line in text.splitlines() if line.startswith("| kissing_number/1/")]
    assert s[4] == str(calls) and s[11] == "0.120" and w[4] == f"{calls + 1} (!)"


def test_run_ends_and_is_invalid_when_the_api_is_down(tmp_path):
    from whole_run import whole_run

    out = whole_run(tmp_path, "http://127.0.0.1:9/v1")
    from analyse import why_invalid

    for arm in "SW":
        assert why_invalid(read_run(out / arm))
