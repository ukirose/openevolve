"""fake_server.py PORT BAD_PROGRAM WHICH: a server with fixed replies. The replies in WHICH are the bad program."""
import json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer

port, bad, which = int(sys.argv[1]), open(sys.argv[2]).read(), set(json.loads(sys.argv[3]))
good = os.environ.get("GOOD", "def go(): return dict(combined_score=1.0)")
delay, lock, n = float(os.environ.get("REPLY_DELAY", "0")), threading.Lock(), 0


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        global n
        body = self.rfile.read(int(self.headers["Content-Length"]))
        with lock:
            n += 1
            i = n
            with open(os.path.join(os.path.dirname(sys.argv[2]), "prompts"), "ab") as f:
                f.write(body + b"\n")
        time.sleep(delay)
        text = f"```python\n{bad if i in which else good}\n# variant {i}\n```\n"
        message = {"role": "assistant", "content": text}
        reply = {
            "id": f"c{i}", "object": "chat.completion", "created": 1, "model": "fake",
            "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
        data = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Server(ThreadingHTTPServer):
    def server_bind(self):
        TCPServer.server_bind(self)  # without the search for a host name, which takes 40 s on some Macs
        self.server_name, self.server_port = "127.0.0.1", port


Server(("127.0.0.1", port), Handler).serve_forever()
