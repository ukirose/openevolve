"""The one analysis of the plan. It has no options.

    analyse.py FOLDER      FOLDER holds the results of all workflow runs of one stage, at any depth

It always prints the table of runs, without scores. It prints scores and a verdict only when a look of the plan is
complete, so that nobody reads scores between the looks.
"""

import functools
import json
import math
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy.stats import rankdata

sys.path.insert(0, str(Path(__file__).resolve().parent))
from settings import HERE, KEPT_ASIDE, SCOUT, SPARE, STAGES, TOO_GOOD, call_limit

FROZEN = HERE / "FROZEN.txt"
MOST_LOST = 3
RUNNER_ERROR = "RUNNER ERROR"
NO_TEXT = (
    "LLM returned None response"  # exactly this. A reply that was cut off carries a remark behind it and is a result
)
LOOKS = ((range(1, 6), 0.005), (range(1, 11), 0.048))  # seeds of the look, p needed to win
STOP_ABOVE = 0.5
NEEDED_GAIN, NEEDED_PROBLEMS = 0.01, 2
SLOPE_TO_GO_ON = 0.3
TOO_EASY, TOO_EASY_BEFORE, FEWEST_VALID = 0.99, 50, 30


# Reading


def lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.exists() else []


def score(metrics: dict):
    """combined_score of a valid program, otherwise None"""
    value = metrics.get("combined_score")
    if metrics.get("error") or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def is_lost(failure: dict) -> bool:
    """Whether an iteration without a program tells nothing about the arm, because the API or the runner spoiled it"""
    # Timeouts, dead workers and errors of the worker are traced without a parent. A reply that was read has one.
    no_reply = failure.get("parent_id") is None or failure["error"].startswith("LLM generation failed")
    return no_reply or failure["error"] == NO_TEXT or is_refused(failure)


def is_refused(row: dict) -> bool:
    return (row.get("token_usage") or {}).get("finish_reason") == "content_filter"


def children_of_the_seed(trace: list[dict], seed_program: str) -> set:
    """Iterations whose parent is the seed program or a copy of it on another island"""
    code = {t["child_id"]: t.get("child_code") for t in trace}
    code.update({t["parent_id"]: t["parent_code"] for t in trace if t.get("parent_code")})
    # A copy has an id of its own. When it leaves the archive before its first child is traced, nothing says whose copy it was
    return {t["iteration"] for t in trace if code.get(t["parent_id"]) in (None, seed_program)}


def read_run(folder: Path) -> dict:
    run = json.loads((folder / "run.json").read_text())
    trace, failures = lines(folder / "trace.jsonl"), lines(folder / "trace_failures.jsonl")
    calls = lines(folder / "calls.jsonl")
    answers = [c for c in calls if c["event"] == "answer"]
    children = {t["iteration"]: (score(t["parent_metrics"]), score(t["child_metrics"])) for t in trace}
    lost = {f["iteration"] for f in failures if is_lost(f)}
    for t in trace:
        metrics = t["child_metrics"]
        # OpenEvolve's own time limit is far above ours, so only a runner that stands still reaches it
        runner = str(metrics.get("error", "")).startswith(RUNNER_ERROR) or metrics.get("timeout")
        if runner or is_refused(t.get("metadata") or {}):
            lost.add(t["iteration"])
    done = set(children) | {f["iteration"] for f in failures}
    good = [a for a in answers if a["status"] == 200]
    usage = [a.get("usage") or {} for a in good]
    filtered = sum(a.get("finish") == "content_filter" for a in good)
    # OpenEvolve calls an empty text a reply without a valid diff. One that was cut off stays a result, as the plan says
    empty = sum(a.get("text") is False and a.get("finish") not in ("content_filter", "length") for a in good)
    run.update(
        children=children,
        from_seed=children_of_the_seed(trace, (folder / "initial_program.py").read_text()),
        # A reply without usage leaves no finish_reason in the trace. Then the count of the client is the higher one
        lost=max(run["calls"] - len(done) + len(lost), filtered + empty),
        sent=sum(c["event"] == "sent" for c in calls),
        answered=len(good),
        refused=sum(a["status"] != 200 for a in answers) + filtered,
        cut_off=sum(a.get("finish") == "length" for a in good),
        bad_programs=sum(s is None for _, s in children.values()),
        too_good=sum(t["child_metrics"].get("error") == TOO_GOOD for t in trace),
        bad_replies=len(done - lost - set(children)),
        tokens_in=sum(u.get("prompt_tokens", 0) for u in usage),
        tokens_out=sum(u.get("completion_tokens", 0) for u in usage),
        folder=str(folder),
    )
    return run


def read_awf(root: Path) -> dict:
    """What awf counted for each run: (folder of the block, name) -> [answers, credits]"""
    seen = defaultdict(lambda: [0, 0.0])
    for path in sorted(root.rglob("token-usage.jsonl")):
        block = str(path).split("/awf/")[0]
        for row in lines(path):
            entry = seen[block, row.get("agent_name", "?")]
            entry[0] += 1
            entry[1] += row.get("ai_credits_this_response") or 0
    return seen


# Validity


def why_invalid(run: dict) -> str:
    if run["exit"] is None:
        return "did not finish"
    if run["exit"] != 0:
        return f"exit {run['exit']}"
    if run["lost"] > MOST_LOST:
        return f"{run['lost']} iterations lost to the API or the runner"
    if run["sent"] > call_limit(run["calls"]):
        return "too many calls"
    return ""


def settle(runs: list[dict]) -> tuple[dict, list[dict]]:
    """(problem, seed) -> {arm: run} of the settled blocks. None for a block that left. Also all invalid attempts."""
    attempts = defaultdict(list)
    for run in sorted(runs, key=lambda r: r["started"]):
        attempts[run["problem"], run["seed"], run["arm"]].append(run)
    invalid = [r for r in runs if why_invalid(r)]
    blocks = defaultdict(dict)
    for (problem, seed, arm), tries in attempts.items():
        if len(tries) > 2 or (len(tries) == 2 and not why_invalid(tries[0])):
            raise SystemExit(f"{problem} seed {seed} arm {arm} was run more often than the plan allows")
        blocks[problem, seed][arm] = next((t for t in tries if not why_invalid(t)), "gone" if len(tries) == 2 else None)
    settled = {}
    for key, arms in blocks.items():
        if "gone" in arms.values():
            settled[key] = None
        elif None not in arms.values():
            settled[key] = arms
    return settled, invalid


# Measures


def history(run: dict) -> list[tuple[int, float]]:
    return sorted((i, s) for i, (_, s) in run["children"].items() if s is not None)


def best(run: dict, until: int = 10**9) -> float:
    return max((s for i, s in history(run) if i <= until), default=0.0)


def pairs(run: dict) -> list[tuple[float, float]]:
    """Valid parent and child, without the children of the seed program.

    The seed is a placeholder with almost no points. Its children are answers of their own, and one such parent far from
    all others would pull the slope down.
    """
    valid = ((i, p, c) for i, (p, c) in run["children"].items() if p is not None and c is not None)
    return [(p, c) for i, p, c in valid if i not in run["from_seed"]]


def slope(runs: list[dict]) -> float:
    """Slope of child score on parent score inside each run, averaged by the number of pairs"""
    total = count = 0
    for run in runs:
        q = np.array(pairs(run))
        if len(q) > 5 and np.ptp(q[:, 0]) > 0:
            total += np.polyfit(*q.T, 1)[0] * len(q)
            count += len(q)
    return total / count if count else 0.0


def parent_rank(run: dict) -> float:
    """Share of the valid programs made before that score less than the parent.

    A coin toss gives a little more than 0.5, because poor programs leave the population.
    """
    ranks, before = [], []
    for _, (parent, child) in sorted(run["children"].items()):
        if parent is not None and len(before) >= 5:
            ranks.append((sum(b < parent for b in before) + 0.5 * sum(b == parent for b in before)) / len(before))
        if child is not None:
            before.append(child)
    return st.mean(ranks) if ranks else 0.5


# Test


@functools.lru_cache(None)
def _rank_sums(ranks: tuple, n: int) -> np.ndarray:
    """Exact distribution of the sum of n of the (doubled) ranks"""
    d = np.zeros((n + 1, sum(ranks) + 1))
    d[0, 0] = 1
    for r in ranks:
        for k in range(n, 0, -1):
            d[k, r:] += d[k - 1, : d.shape[1] - r]
    return d[n] / d[n].sum()


def p_value(samples: list[tuple[list, list]]) -> float:
    """One-sided exact permutation test of the rank sums inside the problems: is the second sample higher?"""
    distribution, seen = np.ones(1), 0
    for low, high in samples:
        ranks = np.rint(2 * rankdata([*low, *high])).astype(int)
        seen += ranks[len(low) :].sum()
        distribution = np.convolve(distribution, _rank_sums(tuple(sorted(ranks.tolist())), len(high)))
    return min(1.0, float(distribution[seen:].sum()))


def interval(low: list, high: list) -> tuple[float, float]:
    """95 % interval for the shift from the first sample to the second: the shifts that the rank test does not refute"""
    shifts = sorted(b - a for a in low for b in high)
    n = len(high)
    sums = _rank_sums(tuple(range(2, 2 * (len(low) + n) + 1, 2)), n)
    cut = int((np.cumsum(sums[n * (n + 1) :: 2]) <= 0.025).sum())
    return (shifts[cut - 1], shifts[-cut]) if cut else (-math.inf, math.inf)


def samples(settled: dict, problems, seeds, arm: str) -> dict:
    out = {}
    for problem in problems:
        blocks = [settled[problem, s] for s in seeds if settled[problem, s]]
        out[problem] = ([best(b["S"]) for b in blocks], [best(b[arm]) for b in blocks])
    return out


def gains(data: dict) -> dict:
    return {p: st.median(b) - st.median(a) if a and b else -math.inf for p, (a, b) in data.items()}


def is_complete(settled: dict, problems, seeds, arms) -> bool:
    ready = lambda b: b is None or set(arms) <= set(b)
    return all((p, s) in settled and ready(settled[p, s]) for p in problems for s in seeds)


# Verdicts


def show(data: dict, arm: str, settled: dict, seeds, out: list) -> None:
    out += [f"| Problem | runs | S median (range) | {arm} median (range) | gain | 95 % interval |", "|-|-|-|-|-|-|"]
    for problem, (a, b) in data.items():
        if not a:
            out.append(f"| {problem} | 0 | | | | |")
            continue
        text = [f"{st.median(x):.4f} ({min(x):.4f} to {max(x):.4f})" for x in (a, b)]
        least, most = interval(a, b)
        text += [f"{st.median(b) - st.median(a):+.4f}", f"{least:+.4f} to {most:+.4f}"]
        out.append(f"| {problem} | {len(a)}+{len(b)} | " + " | ".join(text) + " |")
    out += ["", "Reported only:", "", "| Arm | five best | best at 25 | at 50 | at 75 | parent rank |", "|-|-|-|-|-|-|"]
    for name in ("S", arm):
        runs = [settled[p, s][name] for p in data for s in seeds if settled[p, s]]
        if runs:
            five = st.mean(st.mean(sorted(s for _, s in history(r))[-5:] or [0]) for r in runs)
            at = [st.mean(best(r, n) for r in runs) for n in (25, 50, 75)]
            row = [five, *at, st.mean(map(parent_rank, runs))]
            out.append(f"| {name} | " + " | ".join(f"{x:.3f}" for x in row) + " |")
    out.append("")


def scout(settled: dict, out: list) -> str:
    problems = sorted({p for p, _ in settled}, key=(SCOUT + (SPARE,)).index)
    if not is_complete(settled, SCOUT, STAGES["scout"][2], "S"):
        return "NOT COMPLETE. No scores are shown."
    kept = []
    for problem in problems:
        [run] = [b["S"] for (p, _), b in settled.items() if p == problem and b] or [None]
        if run is None:
            out.append(f"- {problem} leaves: no valid run")
        elif best(run, TOO_EASY_BEFORE - 1) >= TOO_EASY:
            out.append(f"- {problem} leaves: solved before call {TOO_EASY_BEFORE}")
        elif len(history(run)) < FEWEST_VALID:
            out.append(f"- {problem} leaves: only {len(history(run))} valid programs")
        else:
            out.append(f"- {problem} stays: {len(history(run))} valid programs, {len(pairs(run))} pairs")
            kept.append(run)
    if len(kept) < 3:
        return "STOP. Fewer than three problems." if SPARE in problems else f"NOT COMPLETE. Run {SPARE} as well."
    value = slope(kept)
    out += ["", f"Slope of child score on parent score: {value:.3f}. The plan needs {SLOPE_TO_GO_ON}."]
    return "GO ON to stage compare." if value >= SLOPE_TO_GO_ON else "STOP. Children do not take after their parents."


def compare(settled: dict, out: list) -> str:
    problems = sorted({p for p, _ in settled}, key=(SCOUT + (SPARE,)).index)
    if len(problems) != 3:
        return "NOT COMPLETE. No scores are shown."
    for number, (seeds, needed) in enumerate(LOOKS, 1):
        if not is_complete(settled, problems, seeds, "SW"):
            return f"NOT COMPLETE. Look {number} needs seeds {seeds[0]} to {seeds[-1]}. No new scores are shown."
        data = samples(settled, problems, seeds, "W")
        p, better = p_value(list(data.values())), sum(g >= NEEDED_GAIN for g in gains(data).values())
        out += ["", f"### Look {number}, seeds {seeds[0]} to {seeds[-1]}", ""]
        show(data, "W", settled, seeds, out)
        out += [f"p = {p:.4f} (a win needs less than {needed}), {better} problems with a gain of {NEEDED_GAIN}", ""]
        if p < needed and better >= NEEDED_PROBLEMS:
            return "WIN. W finds better programs than S. Go on to stage confirm."
        if number < len(LOOKS) and p > STOP_ABOVE:
            break
    return "NO GAIN SHOWN. A gain inside the intervals of the last look is not ruled out."


def confirm(settled: dict, out: list) -> str:
    seeds = STAGES["confirm"][2]
    if not is_complete(settled, KEPT_ASIDE, seeds, "SWC"):
        return "NOT COMPLETE. No scores are shown."
    for arm, fails in (
        ("W", "NO GAIN SHOWN. W does not hold. A gain inside the intervals is not ruled out."),
        ("C", "W HOLDS. NO GAIN SHOWN for C."),
    ):
        data = samples(settled, KEPT_ASIDE, seeds, arm)
        p = p_value(list(data.values()))
        out += ["", f"### {arm} against S", ""]
        show(data, arm, settled, seeds, out)
        out += [f"p = {p:.4f} (needs less than 0.05)", ""]
        if p >= 0.05 or min(gains(data).values()) < 0:
            return fails
    return "W AND C HOLD."


def analyse(runs: list[dict]) -> str:
    [stage] = {r["stage"] for r in runs} or {None}
    if len({r["backend"] for r in runs}) != 1 or len({r["calls"] for r in runs}) != 1:
        raise SystemExit("runs with different models or lengths do not belong together")
    code = {r["code"] for r in runs}
    if len(code) != 1:
        raise SystemExit("runs of different code do not belong together")
    if FROZEN.exists() and code != {FROZEN.read_text().strip()}:
        raise SystemExit("the code of these runs is not the code of FROZEN.txt")
    out = [f"## Stage {stage}, backend {runs[0]['backend']}", ""]
    if runs[0]["backend"] == "fake":
        out += ["**Fake model. This tests the machine and says nothing about OpenEvolve.**", ""]
    settled, invalid = settle(runs)
    out += [f"- invalid: {r['problem']} seed {r['seed']} arm {r['arm']}: {why_invalid(r)}" for r in invalid]
    out += [
        f"- check by hand: {r['problem']} seed {r['seed']} arm {r['arm']}: {r['too_good']} programs above the best known value"
        for r in runs
        if r["too_good"]
    ]
    if runs[0]["calls"] != 100:
        verdict = "NOT COMPLETE. Runs of the plan have 100 iterations. No scores are shown."
    else:
        verdict = {"scout": scout, "compare": compare, "confirm": confirm}[stage](settled, out)
        if not verdict.startswith("NOT") and len(invalid) > 0.1 * len(runs):
            verdict = f"STOP. {len(invalid)} of {len(runs)} runs are invalid, more than 10 %."
    return "\n".join([*out, "", f"**{verdict}**"])


def table(runs: list[dict], awf: dict) -> str:
    out = [
        "| Run | valid | sent | answered | awf saw | refused | cut off | bad replies | bad programs | tokens in | out | $ | min |",
        "|-" * 13 + "|",
    ]
    sent = price = 0
    for r in sorted(runs, key=lambda r: (r["started"], r["problem"], r["seed"], r["arm"])):
        name = f"{r['problem']}/{r['seed']}/{r['arm']}"
        seen, credits = awf.get((r.get("block"), name), (0, 0.0))
        warning = "" if seen == r["answered"] else " (!)"
        sent, price = sent + r["sent"], price + credits / 100
        cells = [name, why_invalid(r) or "yes", r["sent"], r["answered"], f"{seen}{warning}", r["refused"], r["cut_off"],
                 r["bad_replies"], r["bad_programs"], r["tokens_in"], r["tokens_out"], f"{credits / 100:.3f}", r["seconds"] // 60]  # fmt: skip
        out.append("| " + " | ".join(map(str, cells)) + " |")
    return "\n".join([*out, "", f"Calls sent: {sent}. Price by the list of awf: ${price:.2f}."])


def main(root: Path) -> str:
    runs = []
    for path in sorted(root.rglob("run.json")):
        run = read_run(path.parent)
        run["block"] = str(path.parent.parent)
        runs.append(run)
    if not runs:
        raise SystemExit(f"no run.json under {root}")
    return table(runs, read_awf(root)) + "\n\n" + analyse(runs)


if __name__ == "__main__":
    print(main(Path(sys.argv[1])))
