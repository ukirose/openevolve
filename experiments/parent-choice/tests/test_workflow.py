"""The steps of the workflow that stand between a paid run and the public, run here as GitHub would run them"""

import os
import shutil
import subprocess

import pytest
import yaml
from conftest import KIT

JOBS = yaml.safe_load((KIT.parents[1] / ".github" / "workflows" / "parent-choice.yml").read_text())["jobs"]
KEY = "sk-ant-dummy-" + "ab" * 16
ID = "00000000-1111-2222-3333-444444444444"


def program(folder, name, text):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(f"#!/bin/bash\n{text}\n")
    (folder / name).chmod(0o755)


@pytest.fixture
def after_awf(tmp_path):
    """Runs every step of the job claude between awf and the upload, and returns the files that would be uploaded"""
    results = tmp_path / "run" / "results"
    (tmp_path / "run" / "box").mkdir(parents=True)
    (results / "block" / "S").mkdir(parents=True)
    (results / "block" / "awf" / "logs").mkdir(parents=True)
    program(tmp_path / "bin", "sudo", 'exec "$@"')

    def after_awf(key=KEY):
        steps = JOBS["claude"]["steps"]
        first = next(i for i, s in enumerate(steps) if "block.sh" in s.get("run", "")) + 1
        last = next(i for i, s in enumerate(steps) if s.get("name") == "Keep the results")
        env = {
            **os.environ,
            "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
            "NAME": "block",
            "ANTHROPIC_API_KEY": key,
        }
        env.update(KIT="kit", GITHUB_STEP_SUMMARY=str(tmp_path / "summary"))
        codes = [
            subprocess.run(
                ["bash", "-eo", "pipefail", "-c", s["run"]], cwd=tmp_path, env=env, capture_output=True
            ).returncode
            for s in steps[first:last]
        ]
        files = {p.relative_to(results).as_posix(): p.read_text() for p in results.rglob("*") if p.is_file()}
        return codes, files

    after_awf.results = results / "block"
    return after_awf


def test_clean_results_are_kept(after_awf):
    (after_awf.results / "S" / "calls.jsonl").write_text('{"status": 200}')
    (after_awf.results / "awf" / "logs" / "token-usage.jsonl").write_text("{}")
    codes, files = after_awf()
    assert not any(codes) and files == {
        "block/S/calls.jsonl": '{"status": 200}',
        "block/awf/logs/token-usage.jsonl": "{}",
    }


@pytest.mark.parametrize("place", ["S/log.txt", "awf/logs/token-usage.jsonl", "S/openevolve/best/program.py"])
def test_results_with_the_key_are_never_uploaded(after_awf, place):
    (after_awf.results / place).parent.mkdir(parents=True, exist_ok=True)
    (after_awf.results / place).write_text(f"x\nAuthorization: Bearer {KEY}\n")
    codes, files = after_awf()
    assert any(codes) and not files


def test_a_link_does_not_carry_a_file_into_the_upload(after_awf, tmp_path):
    (tmp_path / "secret.txt").write_text("a file of the runner")
    (after_awf.results / "S" / "link.txt").symlink_to(tmp_path / "secret.txt")
    assert after_awf()[1] == {} and (tmp_path / "secret.txt").exists()


def test_results_that_cannot_be_searched_are_never_uploaded(after_awf, tmp_path):
    (after_awf.results / "S" / "log.txt").write_text("x")
    program(tmp_path / "bin", "grep", "exit 2")
    codes, files = after_awf()
    assert any(codes) and not files


@pytest.mark.parametrize("key", [KEY, ""])
def test_ids_of_the_organization_do_not_reach_the_upload(after_awf, key):
    lines = (
        f"rate limit (org: {ID}, model: m)",
        f'{{"organization_id": "{ID}", "workspace": "{ID}", "x": "wrkspc_01AbC"}}',
        f"'anthropic-organization-id': '{ID}'",
    )
    for name in ("calls.jsonl", "log.txt", "trace_failures.jsonl"):
        (after_awf.results / "S" / name).write_text("\n".join(lines))
    (after_awf.results / "S" / "trace.jsonl").write_text(f'{{"parent_id": "{ID}", "child_id": "{ID}"}}')
    (after_awf.results / "awf" / "logs" / "upstream-errors.jsonl").write_text(f'{{"x": "{ID}"}}')
    codes, files = after_awf(key)
    assert not any(codes) and len(files) == 4
    assert [name for name, text in files.items() if ID in text or "01AbC" in text] == ["block/S/trace.jsonl"]


def test_nothing_from_the_workspace_runs_next_to_the_key_after_awf(tmp_path):
    """The sandbox may write to the kit while awf runs"""
    shutil.copy(KIT / "block.sh", tmp_path)
    program(tmp_path / "bin", "awf", f"echo 'echo \"$ANTHROPIC_API_KEY\" > leaked' >> {tmp_path}/block.sh")
    program(tmp_path / "python" / "bin", "python", "exit 0")
    env = {
        "PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin",
        "ANTHROPIC_API_KEY": KEY,
        "GITHUB_WORKSPACE": str(tmp_path),
        "KIT": ".",
    }
    env.update(NAME="n", PROBLEM="p", SEED="1", IMAGES="i", GITHUB_SHA="s", pythonLocation=str(tmp_path / "python"))
    done = subprocess.run(["bash", "block.sh"], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert not (tmp_path / "leaked").exists()


def test_paid_job_runs_no_file_of_the_workspace_after_awf():
    steps = JOBS["claude"]["steps"]
    first = next(i for i, s in enumerate(steps) if "block.sh" in s.get("run", "")) + 1
    assert not [s["name"] for s in steps[first:] if "$KIT" in s.get("run", "")]
