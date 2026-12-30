"""A stand-in for ComfyUI, for the throwaway instance (scripts/dev_instance.sh).

It answers the handful of requests Video Studio makes, so the queue, the Stop
button and the clean-up of uploaded files can be tried end to end with no GPU:

    POST /api/upload/image   writes the file into the input folder, as ComfyUI does
    POST /api/prompt         starts a "render" that takes RENDER_SECONDS
    GET  /api/history/<id>   empty while it renders, then a finished or interrupted entry
    GET  /api/queue          the render in progress
    POST /api/queue          {"delete": [...]} drops a render that has not finished
    POST /api/interrupt      ends the render in progress as interrupted
    GET  /api/view           the "clip": a few bytes, not a playable video
    POST /api/free           accepted

The same routes without /api get a 404.

Usage: python mock_comfyui.py PORT INPUT_DIR [RENDER_SECONDS]

This proves wiring, not what a real render does.
"""

import json
import sys
import threading
import time
import uuid
from email.parser import BytesParser
from email.policy import default as email_policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = int(sys.argv[1])
INPUT_DIR = Path(sys.argv[2])
RENDER_SECONDS = float(sys.argv[3]) if len(sys.argv) > 3 else 20.0

LOCK = threading.Lock()
# prompt id -> {"started": seconds, "interrupted": bool}
PROMPTS: dict = {}


def state_of(prompt: dict) -> str:
    if prompt["interrupted"]:
        return "interrupted"
    return "done" if time.time() - prompt["started"] >= RENDER_SECONDS else "running"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, payload, status=200, content_type="application/json"):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def _route(self):
        """The route without its /api prefix, or None for a request that has none.

        The real ComfyUI still answers both forms and logs the bare one as
        deprecated. This stand-in refuses it, so a request that lost the prefix
        fails here first.
        """
        path = self.path.split("?", 1)[0]
        return path[len("/api") :] if path.startswith("/api/") else None

    def do_GET(self):
        path = self._route()
        if path is None:
            return self._send({"error": "use the /api prefix"}, status=404)
        with LOCK:
            if path.startswith("/history/"):
                prompt_id = path.rsplit("/", 1)[1]
                prompt = PROMPTS.get(prompt_id)
                state = state_of(prompt) if prompt else "unknown"
                if state == "done":
                    entry = {
                        "outputs": {
                            "92": {
                                "images": [
                                    {"filename": "mock.mp4", "subfolder": "video", "type": "output"}
                                ]
                            }
                        },
                        "status": {"completed": True, "status_str": "success", "messages": []},
                    }
                    return self._send({prompt_id: entry})
                if state == "interrupted":
                    entry = {
                        "outputs": {},
                        "status": {
                            "completed": False,
                            "status_str": "error",
                            "messages": [["execution_interrupted", {"prompt_id": prompt_id}]],
                        },
                    }
                    return self._send({prompt_id: entry})
                return self._send({})
            if path == "/queue":
                running = [
                    [0, prompt_id, {}, {}, []]
                    for prompt_id, prompt in PROMPTS.items()
                    if state_of(prompt) == "running"
                ]
                return self._send({"queue_running": running, "queue_pending": []})
        if path == "/view":
            return self._send(b"not a real video", content_type="video/mp4")
        self._send({"error": "not found"}, status=404)

    def do_POST(self):
        path = self._route()
        body = self._body()
        if path is None:
            return self._send({"error": "use the /api prefix"}, status=404)
        if path == "/upload/image":
            message = BytesParser(policy=email_policy).parsebytes(
                b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + body
            )
            for part in message.iter_parts():
                name = part.get_filename()
                if name:
                    INPUT_DIR.mkdir(parents=True, exist_ok=True)
                    (INPUT_DIR / Path(name).name).write_bytes(part.get_payload(decode=True))
                    return self._send({"name": Path(name).name, "subfolder": "", "type": "input"})
            return self._send({"error": "no file"}, status=400)
        data = json.loads(body or b"{}")
        with LOCK:
            if path == "/prompt":
                prompt_id = str(uuid.uuid4())
                PROMPTS[prompt_id] = {"started": time.time(), "interrupted": False}
                return self._send({"prompt_id": prompt_id})
            if path == "/interrupt":
                wanted = data.get("prompt_id")
                for prompt_id, prompt in PROMPTS.items():
                    if state_of(prompt) == "running" and wanted in (None, prompt_id):
                        prompt["interrupted"] = True
                return self._send({})
            if path == "/queue":
                # Nothing ever waits here: a prompt starts at once.
                return self._send({})
            if path == "/free":
                return self._send({})
        self._send({"error": "not found"}, status=404)


if __name__ == "__main__":
    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
