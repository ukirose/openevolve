"""watch.py: share of a core that a waiting worker uses, with and without memory_limit_mb, five rounds of 10 s in turns."""
import asyncio, logging, os, resource, statistics, sys, time

from openevolve.config import EvaluatorConfig
from openevolve.evaluator import Evaluator

logging.disable(logging.CRITICAL)
FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "evaluator.py")
SLEEP = "import time\ndef go():\n    time.sleep(10)\n    return dict(combined_score=1.0)"


def used():
    """CPU time of this process and of the helpers it waited for, without the evaluation process."""
    return sum(getattr(resource.getrusage(who), field) for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN) for field in ("ru_utime", "ru_stime"))


async def share(evaluator):
    await evaluator.evaluate_program("def go(): return dict(combined_score=1.0)", "warm")
    before, begin = used(), time.perf_counter()
    metrics = await evaluator.evaluate_program(SLEEP, "p")
    assert metrics["combined_score"] == 1.0, metrics
    return 100 * (used() - before) / (time.perf_counter() - begin)


async def main():
    options = {"no limit": {}, "limit 4096": {"memory_limit_mb": 4096}}
    evaluators = {n: Evaluator(EvaluatorConfig(cascade_evaluation=False, isolation="process", **o), FILE) for n, o in options.items()}
    shares = {n: [] for n in options}
    for _ in range(5):
        for n, e in evaluators.items():
            shares[n].append(await share(e))
    processes = len([d for d in os.listdir("/proc") if d.isdigit()]) if os.path.isdir("/proc") else "?"
    for n, s in shares.items():
        print(f"{sys.version.split()[0]} {n:11} {statistics.median(s):.2f} % of a core, rounds {min(s):.2f} to {max(s):.2f} %, processes on the machine {processes}")


if __name__ == "__main__":
    asyncio.run(main())
