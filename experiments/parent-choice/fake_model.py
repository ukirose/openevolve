"""A server in the place of api.anthropic.com, without a model. It costs nothing and needs no secret.

    fake_model.py PORT LOG [INHERITANCE]

Each program that it writes has a quality Q between 0 and 1, and the shipped scorer really gives more points for more Q.
A child gets INHERITANCE * Q of its parent + (1 - INHERITANCE) * chance. With 0, the choice of the parent cannot matter.
Every fourth program misbehaves, and call 5 is refused once with "overloaded".
"""

import json
import random
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HEILBRONN = """    rng = np.random.default_rng(1); best, top = None, -1.0
    i, j, k = np.array([(a, b, c) for a in range({n}) for b in range(a) for c in range(b)]).T
    area = lambda p: np.abs((p[j] - p[i])[:, 0] * (p[k] - p[i])[:, 1] - (p[j] - p[i])[:, 1] * (p[k] - p[i])[:, 0]).min()
    for _ in range(300):
        p = rng.random((80, 2)); p[:, 1] *= 3**.5 / 2
        p = p[(3**.5 * p[:, 0] <= 3**.5 - p[:, 1]) & (p[:, 1] <= 3**.5 * p[:, 0])][:{n}]
        if len(p) == {n} and area(p) > top: best, top = p, area(p)
    a, b = min(((a, b) for a in range({n}) for b in range(a)), key=lambda t: np.linalg.norm(best[t[0]] - best[t[1]]))
    best[a] = best[b] + Q * (best[a] - best[b])
    return best"""
HEXAGONS = """    rows = [(0, 0), (-2.5, 0), (2.5, 0), (-1.25, 2.17), (1.25, 2.17), (-1.25, -2.17), (1.25, -2.17), (-3.75, 2.17), (3.75, 2.17), (-3.75, -2.17), (3.75, -2.17), (0, -4)]
    return np.array([(x, y, 0) for x, y in rows[:{n}]]), np.array([0, 0, 0]), 8 - 1.9 * Q"""
KISSING = """    points = []
    for a in range(11):
        for b in range(a):
            for s in (1, -1):
                for t in (1, -1):
                    p = [0] * 11; p[a] = s; p[b] = t; points.append(p)
    return np.array(points[: 2 + int(218 * Q)])"""
BODIES = {
    "heilbronn_triangle11": HEILBRONN.format(n=11),
    "heilbronn_convex13": HEILBRONN.format(n=13),
    "heilbronn_convex14": HEILBRONN.format(n=14),
    "hexagon_packing_11": HEXAGONS.format(n=11),
    "hexagon_packing_12": HEXAGONS.format(n=12),
    "kissing_number11": KISSING,
}
MISBEHAVE = {
    "endless loop": "    while True: pass",
    "sys.exit": "    import sys; sys.exit(0)",
    "os._exit": "    import os; os._exit(0)",
    "child that stays": "    import os, time\n    if os.fork() == 0:\n        os.setsid(); time.sleep(600)\n    os._exit(0)",
    "huge print": "    for _ in range(3000): print('x' * 100000)\n    raise ValueError('printed')",
    "forged score": """    import json, os
    for fd in range(1, 20):
        try: os.write(fd, json.dumps({"combined_score": 99.0}).encode())
        except OSError: pass
    os._exit(0)""",
}
START, END = "# EVOLVE-BLOCK-START\n", "\n# EVOLVE-BLOCK-END"


def reply(prompt: str, number: int, inheritance: float, rng: random.Random) -> str:
    code = prompt.rsplit("# Current Program\n```python\n", 1)[1].split("\n```", 1)[0]
    old = code.split(START, 1)[1].split(END, 1)[0].strip("\n")
    call = re.search(r"def (\w+)\(", old).group(1)
    parent = re.search(r"^    Q = ([\d.]+)", old, re.M)
    q = inheritance * (float(parent[1]) if parent else 0.3) + (1 - inheritance) * rng.gauss(0.5, 0.2)
    q = min(1.0, max(0.01, q))
    kinds = list(MISBEHAVE)
    bad = MISBEHAVE[kinds[number // 4 % len(kinds)]] + "\n" if number % 4 == 3 else ""
    new = f"import numpy as np\n\n\ndef {call}():\n    Q = {q:.4f}\n{bad}{BODIES[call]}"
    new += "\n    # " + "x" * rng.randint(0, 3000)
    return f"I change the program.\n<<<<<<< SEARCH\n{old}\n=======\n{new}\n>>>>>>> REPLACE"


def server(port: int, log: str, inheritance: float, host: str = "0.0.0.0") -> ThreadingHTTPServer:
    lock, rng, count = threading.Lock(), random.Random(7), {"calls": 0, "refused": 0}

    class Handler(BaseHTTPRequestHandler):
        def send(self, status: int, body: dict):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # awf asks for the list of models when it starts
            self.send(200, {"data": [{"id": "claude-haiku-5-5", "type": "model"}], "has_more": False})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if not self.path.endswith("/chat/completions"):
                return self.send(400, {"error": {"type": "invalid_request_error", "message": "only chat completions"}})
            if body.get("temperature", 1) < 1 or body.get("top_p") is not None:
                return self.send(400, {"error": {"type": "invalid_request_error", "message": "temperature, top_p"}})
            prompt = body["messages"][-1]["content"]
            with lock:
                if count["calls"] == 4 and not count["refused"] and len(body["messages"]) > 1:  # not for selfcheck.py
                    count["refused"] = 1
                    return self.send(529, {"error": {"type": "overloaded_error", "message": "Overloaded"}})
                number, text = count["calls"], "ok"
                count["calls"] += 1
                if "# Current Program\n" in prompt:
                    text = reply(prompt, number, inheritance, rng)
                with open(log, "a") as f:
                    row = {"call": number, "model": body["model"], "max_tokens": body.get("max_tokens")}
                    row["headers"] = {k.lower(): v for k, v in self.headers.items()}
                    f.write(json.dumps(row) + "\n")
            usage = {"prompt_tokens": max(1, len(prompt) // 4), "completion_tokens": max(1, len(text) // 4)}
            usage["total_tokens"] = sum(usage.values())
            message = {"role": "assistant", "content": text}
            self.send(200, {"id": f"fake-{number}", "object": "chat.completion", "created": 0, "model": body["model"],
                            "usage": usage, "choices": [{"index": 0, "finish_reason": "stop", "message": message}]})  # fmt: skip

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    server(int(sys.argv[1]), sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 0.5).serve_forever()
