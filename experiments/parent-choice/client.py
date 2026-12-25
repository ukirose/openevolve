"""OpenEvolve's own OpenAI client, with a count of every HTTP request of the run.

OpenEvolve and the SDK both repeat failed requests. The hooks sit below both, so nothing is missed:
one line per request and one per answer in calls.jsonl. After the limit no request leaves, and the run ends.
"""

import json
import os
import signal
import time

import openai

from openevolve.llm.openai import OpenAILLM

LOG, LIMIT, NAME = "PC_CALLS_LOG", "PC_CALLS_LIMIT", "PC_RUN_NAME"


class CallLimit(Exception):
    pass


def _write(row: dict) -> None:
    with open(os.environ[LOG], "a") as f:
        f.write(json.dumps({"time": round(time.time(), 2), **row}) + "\n")


def _sent() -> int:
    if not os.path.exists(os.environ[LOG]):
        return 0
    with open(os.environ[LOG]) as f:
        return sum('"event": "sent"' in line for line in f)


async def _before(request) -> None:
    number = _sent() + 1
    if number > int(os.environ[LIMIT]):
        _write({"event": "limit"})
        os.kill(os.getppid(), signal.SIGTERM)  # OpenEvolve's controller ends the run in good order
        raise CallLimit(f"the limit of {os.environ[LIMIT]} calls is used up")
    request.extensions["call"] = number
    _write({"event": "sent", "call": number})


async def _after(response) -> None:
    await response.aread()
    row = {"event": "answer", "call": response.request.extensions["call"], "status": response.status_code}
    try:
        body = response.json()
        if response.status_code == 200:
            choice = body["choices"][0]
            row.update(model=body.get("model"), usage=body.get("usage"), finish=choice.get("finish_reason"))
            row["text"] = bool((choice["message"].get("content") or "").strip())
        else:
            row["error"] = str(body.get("error"))[:300]
    except Exception as e:
        row["error"] = f"unreadable answer: {type(e).__name__}"
    _write(row)


def make_client(model_cfg) -> OpenAILLM:
    llm = OpenAILLM(model_cfg)
    # awf writes the name into its own usage log, so its count can be compared with ours
    llm.client = llm.client.with_options(
        http_client=openai.DefaultAsyncHttpxClient(
            trust_env=False, event_hooks={"request": [_before], "response": [_after]}
        ),
        default_headers={"x-awf-caller": f"subagent/{os.environ[NAME]}"},
    )
    return llm
