"""plan.py as the workflow calls it, with a made-up `gh` in place of the API of GitHub"""

import json
import os
import shutil
import subprocess
import sys

import pytest
from conftest import KIT
from test_machine import PAID

REVIEWER = {"type": "required_reviewers", "reviewers": [{"type": "User", "reviewer": {"login": "somebody"}}]}
BRANCH = {"type": "branch_policy"}
CHOSEN = {"protected_branches": False, "custom_branch_policies": True}
APPROVED = dict(protection_rules=[REVIEWER, BRANCH], deployment_branch_policy=CHOSEN)


@pytest.fixture
def plan(tmp_path):
    kit = tmp_path / "experiments" / "parent-choice"
    kit.mkdir(parents=True)
    for file in KIT.glob("*.py"):
        shutil.copy(file, kit)
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(f"""#!{sys.executable}
import json, sys
answers = json.load(open({str(tmp_path / "github.json")!r}))
found = answers.get(sys.argv[2])
print(json.dumps(found or {{"message": "Not Found", "status": "404"}}))
sys.exit(found is None)
""")
    gh.chmod(0o755)

    def plan(*args, run=PAID, environment=APPROVED, attempt="1"):
        answers = {"repos/o/r/environments/anthropic": environment}
        (tmp_path / "github.json").write_text(json.dumps(answers))
        (kit / "RUN.json").write_text(json.dumps(run))
        env = {
            **os.environ,
            "PATH": f"{gh.parent}:/usr/bin:/bin",
            "GITHUB_REPOSITORY": "o/r",
            "GITHUB_RUN_ATTEMPT": attempt,
        }
        return subprocess.run([sys.executable, str(kit / "plan.py"), *args], capture_output=True, text=True, env=env)

    return plan


def test_hash_changes_with_the_code_and_not_with_the_stage(tmp_path):
    root = KIT.parents[1]
    for part in ("experiments/parent-choice", "openevolve", "examples/alphaevolve_math_problems"):
        shutil.copytree(root / part, tmp_path / part)
    flow = tmp_path / ".github" / "workflows" / "parent-choice.yml"
    flow.parent.mkdir(parents=True)
    shutil.copy(root / ".github" / "workflows" / "parent-choice.yml", flow)
    kit = tmp_path / "experiments" / "parent-choice"
    code = lambda: subprocess.run(
        [sys.executable, str(kit / "plan.py"), "code"], capture_output=True, text=True, check=True
    ).stdout

    first = code()
    assert len(first.strip()) == 64
    for name in ("RUN.json", "README.md", "FROZEN.txt", "tests/test_plan.py", "__pycache__/plan.pyc"):
        (kit / name).parent.mkdir(exist_ok=True)
        (kit / name).write_text("{}")
        assert code() == first, name
    seen = {first}
    for path in (kit / "parents.py", kit / "requirements.txt", flow, tmp_path / "openevolve" / "database.py",
                 tmp_path / "examples/alphaevolve_math_problems/kissing_number/config.yaml"):  # fmt: skip
        path.write_text(path.read_text() + "\n# changed\n")
        seen.add(code())
    assert len(seen) == 6


def test_paid_run_starts_with_a_reviewer_and_a_branch_rule(plan):
    done = plan("matrix")
    assert done.returncode == 0 and "backend=anthropic" in done.stdout, done.stderr


@pytest.mark.parametrize(
    "environment",
    [
        None,
        dict(protection_rules=[], deployment_branch_policy=None),
        dict(protection_rules=[BRANCH], deployment_branch_policy=CHOSEN),
        dict(protection_rules=[{**REVIEWER, "reviewers": []}, BRANCH], deployment_branch_policy=CHOSEN),
        dict(protection_rules=[REVIEWER], deployment_branch_policy=None),
        dict(protection_rules=[REVIEWER, BRANCH], deployment_branch_policy=dict(protected_branches=True, custom_branch_policies=False)),
    ],
)  # fmt: skip
def test_paid_run_without_approval_starts_nothing(plan, environment):
    done = plan("matrix", environment=environment)
    assert done.returncode and "environment anthropic" in done.stderr and not done.stdout


@pytest.mark.parametrize("attempt", ["2", ""])
def test_paid_run_is_never_rerun(plan, tmp_path, attempt):
    for command in (["matrix"], ["awf", str(tmp_path / "awf")]):  # a rerun of failed jobs reaches only the second
        done = plan(*command, attempt=attempt)
        assert done.returncode and "never rerun" in done.stderr and not done.stdout
    assert not (tmp_path / "awf").exists()


def test_fake_run_needs_no_environment(plan):
    assert plan("matrix", run={**PAID, "backend": "fake"}, environment=None, attempt="2").returncode == 0
