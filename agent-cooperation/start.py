"""Start only this local cooperation service; never restart the original app."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

directory = Path(__file__).resolve().parent
with socket.socket() as probe:
    if probe.connect_ex(("127.0.0.1", 8889)) == 0:
        raise SystemExit("Port 8889 is already occupied; no process was changed.")
with (directory / "server.log").open("ab") as stdout, (directory / "server-error.log").open("ab") as stderr:
    process = subprocess.Popen(
        [sys.executable, "-B", "-X", "utf8", str(directory / "server.py"), "--port", "8889"],
        cwd=directory, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), close_fds=True)
receipt = {"pid": process.pid, "executable": sys.executable, "script": str(directory / "server.py"),
           "url": "http://127.0.0.1:8889", "started_at": time.time()}
(directory / "startup.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
for _ in range(30):
    if process.poll() is not None:
        raise SystemExit("Cooperation service did not start; inspect its own local log.")
    try:
        with urlopen(receipt["url"] + "/__codex_cooperate/status", timeout=1) as response:
            if response.status == 200:
                print(json.dumps({"status": "started", "pid": process.pid, "url": receipt["url"]}, ensure_ascii=False))
                break
    except OSError:
        time.sleep(0.1)
else:
    raise SystemExit("Start result is not confirmed; no other service was changed.")
