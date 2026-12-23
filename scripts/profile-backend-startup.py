"""Headless startup timing only. Isolated databases, no models, GUI or API calls.

Run with the existing backend Python. Optional --baseline REF copies only tracked
backend package Python sources into a fresh ignored test directory for comparison.
Does not clear OS caches: these are process-start measurements, not cold WebView.
"""
import argparse
import json
import os
from pathlib import Path
import queue
import statistics
import subprocess
import sys
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]


def measure(package_root, count):
    values = []
    for _ in range(count):
        env = dict(os.environ)
        env["LOCALAPPDATA"] = str(ROOT / ".test-localappdata" / ("startup-" + uuid.uuid4().hex))
        env["HF_HUB_OFFLINE"] = "1"
        code = "import sys,time,json; start=time.perf_counter(); sys.path.insert(0,sys.argv[1]); from nero_backend.desktop import main; print(json.dumps({'imports_ms':(time.perf_counter()-start)*1000}),file=sys.stderr,flush=True); raise SystemExit(main())"
        started = time.perf_counter()
        child = subprocess.Popen([sys.executable, "-I", "-c", code, str(package_root)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        lines = queue.Queue()
        threading.Thread(target=lambda: lines.put(child.stdout.readline()), daemon=True).start()
        try:
            bootstrap = json.loads(lines.get(timeout=20))
            assert bootstrap["port"] and len(bootstrap["token"]) == 64
            ready_ms = (time.perf_counter()-started)*1000
            _, stderr = child.communicate(input=b"stop\n", timeout=8)
            imports = next(json.loads(line)["imports_ms"] for line in stderr.splitlines() if line.startswith(b'{"imports_ms"'))
            assert child.returncode == 0
            values.append({"process_to_ready_ms": round(ready_ms, 2), "imports_ms": round(imports, 2)})
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=3)
    return {"runs": values, "ready_p50_ms": round(statistics.median(row["process_to_ready_ms"] for row in values), 2)}


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--baseline")
    args.add_argument("--runs", type=int, default=3, choices=range(1, 6))
    options = args.parse_args()
    if options.baseline:
        reference = subprocess.check_output(["git", "rev-parse", "--verify", options.baseline + "^{commit}"], cwd=ROOT).decode().strip()
        target = ROOT / ".test-localappdata" / ("source-" + uuid.uuid4().hex)
        files = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", reference, "backend/nero_backend"], cwd=ROOT).decode().splitlines()
        for name in files:
            relative = Path(name)
            assert relative.parts[:2] == ("backend", "nero_backend") and ".." not in relative.parts
            if relative.suffix != ".py":
                continue
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(subprocess.check_output(["git", "show", reference + ":" + name], cwd=ROOT))
        for name in ("backend/wake_words.json", "backend/voice_dialogue.json"):
            destination = target / name
            destination.write_bytes(subprocess.check_output(["git", "show", reference + ":" + name], cwd=ROOT))
        print(json.dumps({"baseline": reference[:7], **measure(target / "backend", options.runs)}))
    print(json.dumps({"current": True, **measure(ROOT / "backend", options.runs)}))
