import json
import math

import numpy as np
import pytest
from analyse import analyse, main, p_value, pairs, parent_rank, read_run, slope, why_invalid
from settings import KEPT_ASIDE, SCOUT, SPARE
from simulate import made_up, run


def flat(problem, arm, seed, value, **more):
    """A run whose best program scores `value`"""
    children = {i: (value * 0.5, value * (0.5 + i / 200)) for i in range(1, 101)}
    return made_up(problem, arm, seed, children, **more)


def grid(seeds, gain, arms="SW", problems=SCOUT, spread=0.1, **more):
    rng = np.random.default_rng(3)
    draw = lambda arm: 0.5 + spread * rng.normal() + (gain if arm != "S" else 0)
    return [flat(p, a, s, draw(a), **more) for p in problems for s in seeds for a in arms]


def verdict(runs):
    return analyse(runs).rsplit("**", 2)[1]


def test_p_value_equals_counting_all_orders():
    from itertools import combinations

    from scipy.stats import rankdata

    a, b = [0.1, 0.4, 0.4], [0.4, 0.5, 0.9]
    ranks = rankdata(a + b)
    sums = [sum(ranks[list(c)]) for c in combinations(range(6), 3)]
    assert p_value([(a, b)]) == pytest.approx(np.mean([s >= sum(ranks[3:]) for s in sums]))


def test_p_value_of_equal_samples_is_not_small():
    assert p_value([([0.5] * 5, [0.5] * 5)] * 3) == pytest.approx(1)


def test_clear_difference_wins_at_the_first_look():
    assert verdict(grid(range(1, 6), 0.4)).startswith("WIN")


def test_clear_loss_stops_at_the_first_look():
    assert verdict(grid(range(1, 6), -0.4)).startswith("NO GAIN")


def test_a_missed_gain_is_reported_with_its_interval():
    """The gain is real, but it is too small for this study"""
    text = analyse(grid(range(1, 11), 0.05))
    assert text.endswith("**NO GAIN SHOWN. A gain inside the intervals of the last look is not ruled out.**")
    rows = [
        line.split(" | ")
        for line in text.split("### Look 2")[1].splitlines()
        if line.startswith("| h") or line.startswith("| k")
    ]
    assert len(rows) == 3
    for row in rows:
        least, most = map(float, row[-1].strip(" |").split(" to "))
        assert least < 0.05 < most and least <= float(row[-2]) <= most


@pytest.mark.parametrize("n, critical", [(5, 2), (10, 23)])  # two-sided 5 % values of Mann and Whitney
def test_interval_follows_the_published_table(n, critical):
    from analyse import interval

    low, high = [i / 7 for i in range(n)], [i * i / 3 for i in range(n)]
    shifts = sorted(b - a for a in low for b in high)
    assert interval(low, high) == (shifts[critical], shifts[-critical - 1])


def test_interval_of_too_few_runs_is_open():
    from analyse import interval

    assert interval([1, 2, 3], [4, 5, 6]) == (-math.inf, math.inf)


def test_a_gain_below_a_hundredth_does_not_win():
    assert verdict(grid(range(1, 11), 0.005, spread=0.0001)).startswith("NO GAIN")


def test_scores_stay_hidden_before_a_look_is_complete():
    text = analyse(grid(range(1, 5), 0.4))
    assert "NOT COMPLETE" in text and "median" not in text and "0.9" not in text


def test_undecided_first_look_waits_for_the_second():
    runs = grid(range(1, 6), 0.05)
    assert verdict(runs).startswith("NOT COMPLETE. Look 2")


def test_seeds_after_a_decided_look_change_nothing():
    assert verdict(grid(range(1, 6), 0.4) + grid(range(6, 11), -0.4)).startswith("WIN")


@pytest.mark.parametrize("inheritance, expected", [(0.5, "WIN"), (0, "NO GAIN")])
def test_planted_inheritance_through_the_real_database(inheritance, expected):
    """Five studies, because one study finds this gain in about nine of ten cases, as the plan says"""
    right = 0
    for study in range(5):
        runs = [run(p, arm, seed + 100 * study, inheritance) for p in SCOUT for seed in range(1, 11) for arm in "SW"]
        for r in runs:
            r["seed"] -= 100 * study
        right += verdict(runs).startswith(expected)
    assert right >= 3


def test_broken_run_needs_a_repeat_and_the_repeat_counts():
    runs = grid(range(1, 11), 0.4)
    runs[0]["exit"] = 1
    assert verdict(runs).startswith("NOT COMPLETE")
    again = flat(runs[0]["problem"], "S", runs[0]["seed"], 0.5, started=1.0)
    text = analyse([*runs, again])
    assert "invalid: heilbronn_triangle seed 1 arm S: exit 1" in text and "WIN" in text


def test_block_leaves_after_two_broken_runs():
    runs = grid(range(1, 11), 0.4)
    runs[0]["lost"] = 4
    text = analyse([*runs, flat("heilbronn_triangle", "S", 1, 0.5, started=1.0, lost=4)])
    assert "| heilbronn_triangle | 4+4 |" in text and "WIN" in text


def test_three_lost_iterations_are_allowed():
    runs = grid(range(1, 6), 0.4)
    runs[0]["lost"] = 3
    assert "invalid" not in analyse(runs)


def test_a_valid_run_may_not_be_repeated():
    runs = grid(range(1, 6), 0.4)
    with pytest.raises(SystemExit, match="more often"):
        analyse([*runs, flat("heilbronn_triangle", "S", 1, 0.9, started=1.0)])


def test_too_many_broken_runs_stop_the_study():
    runs = grid(range(1, 6), 0.4)
    again = []
    for r in runs[:5]:
        r["exit"] = 1
        again.append(flat(r["problem"], r["arm"], r["seed"], 0.5, started=1.0))
    assert verdict(runs + again).startswith("STOP")


@pytest.mark.parametrize("inheritance, expected", [(0.6, "GO ON"), (0, "STOP")])
def test_scout_reads_the_inheritance(inheritance, expected):
    runs = [run(p, "S", 201, inheritance, stage="scout") for p in SCOUT]
    assert slope(runs) == pytest.approx(inheritance, abs=0.15)
    assert verdict(runs).startswith(expected)


def test_slope_finds_the_planted_inheritance():
    measured = [slope([run(p, "S", s, 0.5, stage="scout") for p in SCOUT]) for s in range(20)]
    assert np.mean(measured) == pytest.approx(0.5, abs=0.05)


def test_children_of_the_seed_and_of_its_copies_say_nothing_on_inheritance(tmp_path):
    def row(i, parent, code, score, child_score):
        more = dict(parent_id=parent, parent_metrics={"combined_score": score}, child_code=f"program {i}")
        return {**child(i, {"combined_score": child_score}), **more, **({"parent_code": code} if code else {})}

    folder = write_run(
        tmp_path / "S",
        [
            row(1, "seed", "the seed program", 0.4913, 0.7),
            row(2, "copy", "the seed program", 0.4913, 0.6),
            row(3, "copy", None, 0.4913, 0.5),  # the copy has left the archive
            row(4, "c1", "program 1", 0.7, 0.8),
            row(5, "c2", None, 0.6, 0.0),  # a parent that left, and a child that is valid with 0 points
            row(6, "c5", "program 5", 0.0, 0.3),
        ],
    )
    assert pairs(read_run(folder)) == [(0.7, 0.8), (0.6, 0.0), (0.0, 0.3)]


def test_scout_replaces_a_problem_that_is_solved_at_once():
    runs = [run(p, "S", 201, 0.6, stage="scout") for p in SCOUT]
    runs[0]["children"][10] = (0.5, 0.995)
    assert verdict(runs) == f"NOT COMPLETE. Run {SPARE} as well."
    runs.append(run(SPARE, "S", 201, 0.6, stage="scout"))
    assert verdict(runs).startswith("GO ON")
    runs[1]["children"] = dict(list(runs[1]["children"].items())[:20])
    assert verdict(runs).startswith("STOP. Fewer")


def test_confirm_tests_c_only_after_w():
    both = grid(range(101, 111), 0.4, "SWC", KEPT_ASIDE, stage="confirm")
    assert verdict(both) == "W AND C HOLD."
    none = grid(range(101, 111), 0, "SWC", KEPT_ASIDE, stage="confirm")
    assert verdict(none).startswith("NO GAIN") and "C against S" not in analyse(none)


def test_programs_above_the_best_known_value_are_listed():
    runs = grid(range(1, 3), 0.4)
    runs[0]["too_good"] = 2
    listed = [line for line in analyse(runs).splitlines() if "check by hand" in line]
    assert listed == ["- check by hand: heilbronn_triangle seed 1 arm S: 2 programs above the best known value"]


def test_runs_of_different_code_are_refused():
    runs = grid(range(1, 6), 0.4)
    for r in runs:
        r["code"] = "another parent rule" if r["seed"] > 2 else "same"
    with pytest.raises(SystemExit, match="different code"):
        analyse(runs)


def test_runs_must_have_the_frozen_code(tmp_path, monkeypatch):
    monkeypatch.setattr("analyse.FROZEN", tmp_path / "FROZEN.txt")
    (tmp_path / "FROZEN.txt").write_text("same\n")
    assert verdict(grid(range(1, 6), 0.4)).startswith("WIN")
    (tmp_path / "FROZEN.txt").write_text("what was agreed\n")
    with pytest.raises(SystemExit, match="FROZEN.txt"):
        analyse(grid(range(1, 6), 0.4))


def test_parent_rank_separates_the_arms():
    rank = {arm: np.mean([parent_rank(run("kissing_number", arm, s, 0.5)) for s in range(5)]) for arm in "SWC"}
    assert rank["S"] + 0.05 < min(rank["C"], rank["W"])


def write_run(folder, trace=(), failures=(), answers=(), calls=100):
    """The files of one run in the format of OpenEvolve's tracer and of client.py"""
    folder.mkdir(parents=True)
    about = dict(stage="compare", backend="fake", problem="kissing_number", seed=1, arm="S", calls=calls, exit=0, started=1.0, seconds=60, code="same")  # fmt: skip
    (folder / "run.json").write_text(json.dumps(about))
    (folder / "initial_program.py").write_text("the seed program")
    for name, rows in (("trace", trace), ("trace_failures", failures), ("calls", answers)):
        (folder / f"{name}.jsonl").write_text("\n".join(map(json.dumps, rows)))
    return folder


def child(iteration, metrics, finish="stop"):
    usage = {"token_usage": {"finish_reason": finish}}
    return dict(iteration=iteration, parent_id="p", child_id=f"c{iteration}", parent_metrics={"combined_score": 0.1}, child_metrics=metrics, metadata=usage)  # fmt: skip


def failure(iteration, error, parent_id="p", finish="stop"):
    return dict(iteration=iteration, error=error, parent_id=parent_id, token_usage=finish and {"finish_reason": finish})


def answer(number, finish="stop", text=True):
    return dict(event="answer", call=number, status=200, finish=finish, text=text)


def test_files_with_odd_values_are_read(tmp_path):
    metrics = [
        {"combined_score": 0.4},
        {"combined_score": math.nan},
        {"combined_score": True},
        {"combined_score": 0.0, "error": "RUNNER ERROR: x"},
    ]
    failures = [failure(5, "No valid diffs found in response"), failure(6, "LLM generation failed: x", finish=None)]
    trace = [child(i, m) for i, m in enumerate(metrics, 1)]
    folder = write_run(tmp_path / "block" / "S", trace, failures, calls=6)
    assert "NOT COMPLETE" in main(tmp_path)
    r = read_run(folder)
    assert (r["lost"], r["bad_programs"], r["bad_replies"]) == (2, 3, 1)


@pytest.mark.parametrize(
    "bad",
    [
        lambda i: (failure(i, "LLM returned None response", finish="content_filter"), "content_filter"),
        lambda i: (failure(i, "LLM returned None response"), "stop"),
        lambda i: (failure(i, "No valid diffs found in response", finish="content_filter"), "content_filter"),
        lambda i: (failure(i, "No valid diffs found in response", finish=None), "content_filter"),
        lambda i: (failure(i, "Iteration timed out after 1980s", None, None), "stop"),
        lambda i: (failure(i, "[Errno 28] No space left on device", None, None), "stop"),
        lambda i: (failure(i, "A process in the process pool was terminated abruptly", None, None), "stop"),
        lambda i: (failure(i, "LLM generation failed: Error code: 529", finish=None), "stop"),
        lambda i: (child(i, {"combined_score": 0.5}, "content_filter"), "content_filter"),
        lambda i: (child(i, {"error": 0.0, "timeout": True}), "stop"),
        lambda i: (child(i, {"combined_score": 0.0, "error": "RUNNER ERROR: x"}), "stop"),
    ],
)
@pytest.mark.parametrize("times", [3, 4])
def test_more_than_three_iterations_lost_to_api_or_runner_are_invalid(tmp_path, bad, times):
    good = [child(i, {"combined_score": 0.5}) for i in range(times + 1, 101)]
    rows, finish = zip(*map(bad, range(1, times + 1)))
    answers = [answer(i, f) for i, f in enumerate([*finish, *["stop"] * len(good)], 1)]
    programs = [r for r in rows if "child_id" in r]
    failures = [r for r in rows if "child_id" not in r]
    run = read_run(write_run(tmp_path / "S", programs + good, failures, answers))
    assert run["lost"] == times and bool(why_invalid(run)) == (times > 3)


@pytest.mark.parametrize(
    "error, finish",
    [
        ("LLM returned None response (response was cut off at llm.max_tokens)", "length"),
        ("No valid diffs found in response (response was cut off at llm.max_tokens)", "length"),
        ("None of the 1 SEARCH block(s) matched the parent program", "stop"),
    ],
)
def test_poor_replies_are_results(tmp_path, error, finish):
    failures = [failure(i, error, finish=finish) for i in range(1, 101)]
    run = read_run(write_run(tmp_path / "S", (), failures, [answer(i, finish) for i in range(1, 101)]))
    assert run["lost"] == 0 and run["bad_replies"] == 100 and not why_invalid(run)


@pytest.mark.parametrize("finish, times, valid", [("stop", 3, True), ("stop", 4, False), ("length", 4, True)])
def test_empty_replies_are_lost_unless_they_were_cut_off(tmp_path, finish, times, valid):
    failures = [failure(i, "No valid diffs found in response") for i in range(1, times + 1)]
    programs = [child(i, {"combined_score": 0.5}) for i in range(times + 1, 101)]
    answers = [answer(i, finish, text=False) for i in range(1, times + 1)] + [answer(i) for i in range(times + 1, 101)]
    run = read_run(write_run(tmp_path / "S", programs, failures, answers))
    assert bool(why_invalid(run)) != valid
