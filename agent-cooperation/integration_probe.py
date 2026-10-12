"""Isolated read-only website-message test, not a business operation runner."""
import argparse
import json
from pathlib import Path
import re
import uuid
from urllib.request import Request, urlopen

directory = Path(__file__).resolve().parent
context_path = directory / "integration-context.json"
base = "http://127.0.0.1:8889"
parser = argparse.ArgumentParser()
parser.add_argument("action", choices=["html", "submit", "poll", "reset", "batch"])
parser.add_argument("--message", default="帮我查看当前店铺补采的进度，先不要启动新的采集。")
args = parser.parse_args()
context = json.loads(context_path.read_text(encoding="utf-8")) if context_path.exists() else {"tab": str(uuid.uuid4())}

def call(path, body=None):
    headers = {"Origin": base, "Content-Type": "application/json", "X-Codex-Cooperate-Tab": context["tab"]}
    if body is not None:
        headers["X-Codex-Cooperate-Request"] = str(uuid.uuid4())
    request = Request(base + path, data=json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None,
                      headers=headers, method="POST" if body is not None else "GET")
    with urlopen(request, timeout=30) as response:
        raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("Cooperation result exceeds its bounded size")
        return json.loads(raw)

if args.action == "html":
    with urlopen(base + "/?pdd_view=warehouse&view=1&tab=dashboard", timeout=30) as response:
        html = response.read(32 * 1024 * 1024).decode("utf-8")
    injection = '<script src="/__codex_cooperate/client.js"></script>'
    assert html.count(injection) == 1
    scripts = list(re.finditer(r"<script\b[^>]*>", html))
    assert len(scripts) >= 2 and scripts[0].start() == html.index(injection)
    assert any('src="data:text/javascript' in item.group(0) for item in scripts[1:])
    with urlopen(base + "/__codex_cooperate/client.js", timeout=5) as response:
        client = response.read(256 * 1024).decode("utf-8")
    assert "当前 Codex · 协作联调" in client
    print(json.dumps({"status": "passed", "html_bytes": len(html.encode("utf-8")), "injection_before_app": True}, ensure_ascii=False))
elif args.action == "submit":
    body = {"workspace": True, "message": args.message, "history": [], "last_observation_ids": []}
    if context.get("conversation_id"):
        body["conversation_id"] = context["conversation_id"]
    value = call("/__pdd_agent_query", body)
    context.update({key: value[key] for key in ("request_id", "conversation_id") if key in value})
    context_path.write_text(json.dumps(context, indent=2), encoding="utf-8")
    print(json.dumps(value, ensure_ascii=False, indent=2))
elif args.action == "poll":
    print(json.dumps(call("/__pdd_agent_result?id=" + context["request_id"]), ensure_ascii=False, indent=2))
elif args.action == "reset":
    value = call("/__codex_cooperate/reset", {"conversation_id": context["conversation_id"]} if context.get("conversation_id") else {})
    context_path.write_text(json.dumps({"tab": context["tab"]}), encoding="utf-8")
    print(json.dumps(value, ensure_ascii=False))
elif args.action == "batch":
    value = call("/__pdd_collection_batch")
    latest = value.get("latest", value.get("data", {}).get("latest", {}))
    print(json.dumps(latest, ensure_ascii=False, indent=2))
