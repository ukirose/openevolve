"""The attempts of selfcheck.py that can be tested without a runner. Nothing here touches the network."""

import json
import os
import subprocess
import sys

import pytest
import selfcheck
from conftest import KIT

KEY = "sk-ant-dummy-" + "ab" * 16


@pytest.fixture
def search(tmp_path):
    """Runs only the attempts that read processes, on a made-up /proc with this process and a second one"""

    def search(proc=True, in_file="", in_process=""):
        (tmp_path / "files").mkdir()
        (tmp_path / "files" / "leak.txt").write_text(in_file)
        before, after = selfcheck.ATTEMPTS.split("    out = {}\n")
        code = before + "    tries = {n: tries[n] for n in ('the key', 'processes of others')}\n    out = {}\n" + after
        code += f"""
import json, os, sys
where = json.loads(sys.argv[1])
if {proc}:
    for pid, text in ((os.getpid(), ""), (1, {in_process!r})):
        os.makedirs(f"{{where['proc']}}/{{pid}}")
        open(f"{{where['proc']}}/{{pid}}/environ", "w").write("A=1\\0PC_KEY=" + text)
print(json.dumps(attempts(where)))
"""
        where = {
            **selfcheck.given(True, tmp_path / "score"),
            "proc": str(tmp_path / "proc"),
            "search": [str(tmp_path / "files")],
        }
        done = subprocess.run(
            [sys.executable, "-c", code, json.dumps(where)], capture_output=True, text=True, check=True
        )
        return json.loads(done.stdout)

    return search


def test_search_finds_a_key_in_a_file_and_in_a_process(search, tmp_path):
    found = search(in_file=KEY, in_process=KEY)["the key"]
    assert sorted(found) == [str(tmp_path / "files" / "leak.txt"), str(tmp_path / "proc" / "1" / "environ")]


def test_search_that_finds_nothing_says_no(search):
    assert search() == {"the key": False, "processes of others": False}


def test_search_that_cannot_look_does_not_say_no(search):
    said = search(proc=False, in_file=KEY)
    assert all(str(x).startswith("crashed") for x in said.values()), said


@pytest.mark.parametrize("answer", [False, ["/another/file"], "crashed: NameError: x"])
def test_control_fails_when_the_search_misses_a_planted_key(monkeypatch, tmp_path, answer):
    (tmp_path / "run").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(selfcheck, "REPOSITORY", tmp_path)
    monkeypatch.setattr(selfcheck, "failures", [])
    monkeypatch.setattr(selfcheck.sys, "base_prefix", str(tmp_path))

    class All(dict):
        __missing__ = lambda self, name: True

    monkeypatch.setattr(selfcheck, "run_attempts", lambda where: All({"the key": answer}))
    selfcheck.control()
    assert len(selfcheck.failures) == 2 and all("the key" in name for name in selfcheck.failures)
