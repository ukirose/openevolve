"""Whole runs in a second: the real database, the shipped config and the real parent rule. Only the child's score is invented.

A child gets INHERITANCE of its parent's score, the rest is chance. A child of the seed program owes nothing to its score. The order of the steps is that of process_parallel.py.
"""

import random
import uuid

import numpy as np
from settings import PROBLEMS

START = {"heilbronn_triangle": 0.0, "hexagon_packing/11": 0.4913, "kissing_number": 0.0034}


def run(problem, arm, seed, inheritance, calls=100, stage="compare"):
    from parents import weighted_parents

    from openevolve.config import Config
    from openevolve.database import Program, ProgramDatabase

    config = Config.from_yaml(PROBLEMS / problem / "config.yaml").database
    config.random_seed = seed
    if arm == "C":
        config.archive_size = 15
    db = ProgramDatabase(config, population_strategy=weighted_parents(seed) if arm == "W" else None)
    chance = np.random.default_rng([seed, ord(arm), len(problem)])
    random.seed(1000 * seed + ord(arm))
    db.add(Program(id="seed", code="x" * 700, metrics={"combined_score": START.get(problem, 0.1)}), iteration=0)
    islands, children, from_seed = config.num_islands, {}, set()
    waiting = [(i + 1, i, db.sample_from_island(i, num_inspirations=2)[0]) for i in range(min(islands, calls))]
    following = len(waiting) + 1
    while waiting:
        iteration, island, parent = waiting.pop(0)
        before = parent.metrics["combined_score"]
        if parent.code == "x" * 700:  # the seed or its copy. The four pilot replies to such a seed scored 0.51 to 0.76
            before, _ = 0.65, from_seed.add(iteration)
        metrics = {
            "combined_score": float(
                np.clip(inheritance * before + (1 - inheritance) * chance.normal(0.65, 0.18), 0, 1.02)
            )
        }
        if chance.random() < 0.1:
            metrics = {"combined_score": 0.0, "error": "bad program"}
        code = "x" * int(chance.integers(1500, 6000)) + str(iteration)
        child = Program(id=str(uuid.uuid4()), code=code, parent_id=parent.id, metrics=metrics)
        db.add(child, iteration=iteration, target_island=island)
        valid = lambda m: None if "error" in m else m["combined_score"]
        children[iteration] = (valid(parent.metrics), valid(metrics))
        db.increment_island_generation(island)
        if db.should_migrate():
            db.migrate_programs()
        if following <= calls:
            waiting.append((following, island, db.sample_from_island(island, num_inspirations=2)[0]))
            following += 1
    return made_up(problem, arm, seed, children, calls=calls, stage=stage, from_seed=from_seed)


def made_up(problem, arm, seed, children, calls=100, stage="compare", exit=0, lost=0, started=0.0, from_seed=()):
    """A run as analyse.read_run returns it"""
    return dict(problem=problem, arm=arm, seed=seed, children=children, calls=calls, stage=stage, exit=exit, lost=lost,
                started=started, backend="fake", sent=calls, answered=calls, too_good=0, from_seed=from_seed, code="same")  # fmt: skip
