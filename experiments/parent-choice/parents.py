"""Arm W: the released weighted parent rule of ShinkaEvolve (arXiv 2509.19349), as a select_parent hook.

weight = sigmoid(10 * (score - median) / MAD) / (1 + times chosen), among the valid programs of the island.
"""

import collections
import math
import random

import numpy as np

from openevolve.population import PopulationStrategy
from openevolve.utils.metrics_utils import is_failed_evaluation


def weighted_parents(seed: int) -> PopulationStrategy:
    rng = random.Random(seed)
    chosen = collections.Counter()

    def select(state, island: int) -> str:
        ids = sorted(state.islands[island] & state.programs.keys())
        ids = [i for i in ids if not is_failed_evaluation(state.programs[i].metrics)] or ids
        scores = np.array([state.programs[i].metrics.get("combined_score", 0.0) for i in ids])
        median = np.median(scores)
        spread = max(np.median(np.abs(scores - median)), 1e-6)
        z = np.clip(10 * (scores - median) / spread, -500, 500)
        weights = [1 / (1 + math.exp(-v)) / (1 + chosen[i]) + 1e-12 for v, i in zip(z, ids)]
        parent = rng.choices(ids, weights)[0]
        chosen[parent] += 1
        return parent

    return PopulationStrategy(select_parent=select)
