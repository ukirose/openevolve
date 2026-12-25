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
OURS, FORK = (dict(repository_id=1, head_repository_id=i) for i in (1, 2))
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

    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    shutil.copy(KIT.parents[1] / ".github" / "workflows" / "parent-choice.yml", tmp_path / ".github" / "workflows")
    for file in ("block.sh", "requirements.txt"):
        shutil.copy(KIT / file, kit)
    code = subprocess.run([sys.executable, str(kit / "plan.py"), "code"], capture_output=True, text=True).stdout.strip()
    green = [dict(expired=False, workflow_run=OURS)]

    def plan(*args, run=PAID, environment=APPROVED, attempt="1", marks=green, marked=code):
        answers = {
            "repos/o/r/environments/anthropic": environment,
            f"repos/o/r/actions/artifacts?per_page=100&name=selfcheck-green-{marked}": {"artifacts": marks},
        }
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


@pytest.mark.parametrize(
    "marks",
    [
        dict(marks=[]),
        dict(marked="0" * 64),
        dict(marks=[dict(expired=True, workflow_run=OURS)]),
        dict(marks=[dict(expired=False, workflow_run=FORK)]),
    ],
)
def test_real_model_is_refused_until_a_selfcheck_of_this_code_was_green(plan, marks):
    done = plan("matrix", **marks)
    assert done.returncode and "selfcheck" in done.stderr and not done.stdout


def test_fake_run_needs_no_environment_and_no_mark(plan):
    done = plan("matrix", run={**PAID, "backend": "fake"}, environment=None, attempt="2", marks=[])
    assert done.returncode == 0


def test_selfcheck_never_calls_the_real_model(plan, tmp_path):
    """Also not the selfcheck that runs before the paid jobs"""
    hosts = {}
    for name, turns in (("block", []), ("selfcheck", ["6"])):
        assert plan("awf", str(tmp_path / name), *turns).returncode == 0
        hosts[name] = json.loads((tmp_path / name / "awf.json").read_text())["network"]["allowDomains"]
    assert hosts == {"block": ["api.anthropic.com"], "selfcheck": ["host.docker.internal"]}
