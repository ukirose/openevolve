"""cost.py: time of one evaluation with and without a process of its own, 5 rounds in turns, 200 calls each."""
import asyncio, logging, os, statistics, time

from openevolve.config import EvaluatorConfig
from openevolve.evaluator import Evaluator

logging.disable(logging.CRITICAL)
FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "evaluator.py")


def main():
    options = {"none": {}, "process": {"isolation": "process"},
               "process + limit": {"isolation": "process", "memory_limit_mb": 4096}}
    evaluators = {name: Evaluator(EvaluatorConfig(cascade_evaluation=False, **more), FILE) for name, more in options.items()}

    async def one(evaluator):
        begin = time.perf_counter()
        metrics = await evaluator.evaluate_program("def go(): return dict(combined_score=1.0)", "p")
        assert metrics["combined_score"] == 1.0, metrics
        return (time.perf_counter() - begin) * 1000

    async def rounds():
        for evaluator in evaluators.values():
            await one(evaluator)
        times = {name: [] for name in evaluators}
        for _ in range(5):
            for name, evaluator in evaluators.items():
                times[name].append(statistics.median([await one(evaluator) for _ in range(200)]))
        return times

    for name, medians in asyncio.run(rounds()).items():
        print(f"{name:16} median of a call {statistics.median(medians):.2f} ms, rounds {min(medians):.2f} to {max(medians):.2f} ms")


if __name__ == "__main__":
    main()
