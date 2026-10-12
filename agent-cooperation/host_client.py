"""Local host queue helper. Reads private credentials; never prints them.

Claim tokens stay in a local private lease cache. Printed request text/history
is explicitly untrusted website data. No command executes business actions.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def load_json(path, maximum=131072):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > maximum:
        raise ValueError("Local file is unavailable or invalid")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save_private(path, value):
    fd, temporary = tempfile.mkstemp(prefix=".lease_", dir=path.parent)
    try:
        os.chmod(temporary, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(description="Manage current Codex cooperation without exposing private tokens.")
    parser.add_argument("--url", default="http://127.0.0.1:8889")
    parser.add_argument("--directory", type=Path, default=Path(__file__).resolve().parent)
    sub = parser.add_subparsers(dest="command", required=True)
    heartbeat = sub.add_parser("heartbeat")
    heartbeat.add_argument("--request-id")
    claim = sub.add_parser("claim")
    claim.add_argument("--wait", type=int, choices=range(26), default=0)
    for command in ("respond", "valid"):
        part = sub.add_parser(command)
        part.add_argument("--request-id", required=True)
        if command == "respond":
            part.add_argument("--response-file", type=Path, required=True,
                              help="Local JSON: answer, optional next_actions/next_question/read-only workspace_result; no execution.")
    sub.add_parser("status")
    sub.add_parser("list")
    report_command = sub.add_parser("report", help="Read bounded metadata and growth cards from the original local read-only report.")
    report_command.add_argument("--dimension", choices=["growth", "all", "sales", "price", "ip", "form", "style"], default="all")
    args = parser.parse_args()
    parsed = urlsplit(args.url)
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost") or not parsed.port or parsed.path not in ("", "/") or parsed.query or parsed.fragment or parsed.username:
        parser.error("Only a local HTTP sidecar origin is allowed")
    base = args.url.rstrip("/")
    try:
        private = load_json(args.directory / "private.json", 4096)
        token, host = private["token"], private["host_id"]
        leases_path = args.directory / "leases.private.json"
        leases = load_json(leases_path) if leases_path.exists() else {}
        # Local consultation/admin credentials must never follow environment or
        # system proxy settings to a different recipient.
        opener = build_opener(ProxyHandler({}), NoRedirect)

        def call(action, body=None):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
            request = Request(base + "/__codex_cooperate/admin/" + action, data=data,
                              headers={"Authorization": "Bearer " + token, "Content-Type": "application/json", "Origin": base},
                              method="POST" if body is not None else "GET")
            with opener.open(request, timeout=32) as response:
                # A claim may include one prior validated display table as well
                # as bounded dialogue; request/response submission stays 128 KiB.
                raw = response.read(262145)
                if len(raw) > 262144:
                    raise ValueError("Host response too large")
                return json.loads(raw)

        if args.command == "report":
            request = Request("http://127.0.0.1:8878/__pdd_agent_market_report", headers={"Accept": "application/json"})
            with opener.open(request, timeout=15) as response:
                raw = response.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise ValueError("Original report exceeds the bounded result size")
                value = json.loads(raw)
            report = value.get("report")
            if value.get("status") != "complete" or value.get("report_current") is not True or not isinstance(report, dict):
                result = {"status": value.get("status"), "message": value.get("message"), "report_current": False}
            else:
                from server import checked_market_report, market_display_context, market_report_fingerprint
                reference = {"sha256": report.get("snapshot", {}).get("sha256"), "report_sha256": market_report_fingerprint(report), "scope_label": report.get("scope_label")}
                reference["requested_dimension"] = args.dimension
                checked_market_report(report, reference)
                result = {"status": "complete", "market_report_ref": reference, "as_of": report.get("as_of"),
                          "coverage": {key: val for key, val in report.get("coverage", {}).items() if key not in ("shop_rows", "group_coverage")}, "summary": report.get("summary"),
                          "context": market_display_context(report)}
        elif args.command in ("status", "list"):
            result = call(args.command)
        else:
            payload = {"host_id": host}
            rid = getattr(args, "request_id", None)
            if rid:
                lease = leases.get(rid)
                if not lease:
                    raise ValueError("No locally stored claim for this request")
                payload.update(request_id=rid, lease_token=lease["lease_token"])
            if args.command == "claim":
                call("heartbeat", payload)
                result = call("claim", {**payload, "wait": args.wait})
                if result.get("status") == "claimed":
                    lease_token = result.pop("lease_token")
                    leases[result["request_id"]] = {"lease_token": lease_token, "lease_expires_at": result["lease_expires_at"]}
                    save_private(leases_path, leases)
            elif args.command == "respond":
                result = call("respond", {**payload, "response": load_json(args.response_file)})
            else:
                result = call(args.command, payload)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except HTTPError as error:
        # Print only the server's fixed error message, never request headers.
        try:
            data = json.loads(error.read(4096))
            message = data.get("message", "Host request failed")
        except Exception:
            message = "Host request failed"
        print(json.dumps({"status": "failed", "http_status": error.code, "message": message}, ensure_ascii=False))
        return 1
    except (OSError, ValueError, KeyError, TypeError, URLError):
        print(json.dumps({"status": "failed", "message": "本机协作连接或私有配置不可用；没有执行业务操作。"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
