"""Stand-in for the codex binary used by tests.

Writes a rollout file like Codex does. Users listed in FAKE_CODEX_EXHAUSTED hit the limit.
Every invocation's argv and user is appended to $CODEX_HOME/calls.jsonl.
"""

import base64
import json
import os
import sys
import uuid
from pathlib import Path

home = Path(os.environ["CODEX_HOME"])
auth = json.loads((home / "auth.json").read_text())
payload = auth["tokens"]["id_token"].split(".")[1]
claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
user = claims["email"].split("@")[0]
exhausted = os.environ.get("FAKE_CODEX_EXHAUSTED", "").split(",")

with open(home / "calls.jsonl", "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "user": user}) + "\n")

args = sys.argv[1:]
sid = args[args.index("resume") + 1] if "resume" in args else str(uuid.uuid4())
day = home / "sessions" / "2026" / "01" / "01"
day.mkdir(parents=True, exist_ok=True)
rollout = day / f"rollout-2026-01-01T00-00-00-{sid}.jsonl"


def emit(kind, payload, line_type="event_msg"):
    with open(rollout, "a") as f:
        body = {"type": kind, **payload} if line_type == "event_msg" else payload
        f.write(json.dumps({"type": line_type, "payload": body}) + "\n")


if "resume" not in args:
    emit(None, {"id": sid, "cwd": os.getcwd(), "originator": "codex_exec"}, "session_meta")
emit("task_started", {})
hit = user in exhausted
emit(
    "token_count",
    {
        "rate_limits": {
            "limit_id": "codex",
            "primary": {
                "used_percent": 100.0 if hit else 20.0,
                "window_minutes": 300,
                "resets_at": 4102444800,
            },
            "secondary": {"used_percent": 10.0, "window_minutes": 10080, "resets_at": 4102444800},
            "rate_limit_reached_type": "primary" if hit else None,
        }
    },
)
if hit:
    print("■ You've hit your usage limit. Try again later.", file=sys.stderr)
    sys.exit(1)
emit("task_complete", {})
print(f"done as {user}")
