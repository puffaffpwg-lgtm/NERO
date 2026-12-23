"""Headless release smoke in a relocated directory and fresh fake user profile."""
import json
import argparse
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time
import uuid

import httpx

ROOT = Path(__file__).resolve().parents[1]


def start(executable, args, environment, cwd):
    child = subprocess.Popen([str(executable), *args], cwd=cwd, env=environment,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    lines = queue.Queue()
    threading.Thread(target=lambda: lines.put(child.stdout.readline()), daemon=True).start()
    try:
        raw = lines.get(timeout=25)
        if not raw:
            raise RuntimeError("packaged_process_exited_before_bootstrap")
        bootstrap = json.loads(raw)
        assert 0 < bootstrap["port"] < 65536 and len(bootstrap["token"]) == 64
        return child, bootstrap
    except Exception:
        child.kill()
        _, error = child.communicate(timeout=5)
        # This is an empty isolated profile, never a provider request or real key.
        print("Packaged bootstrap failure:", error.decode("utf-8", errors="replace")[-1800:])
        raise


def stop(child):
    try:
        child.communicate(input=b"stop\n", timeout=8)
        assert child.returncode == 0
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", type=Path, default=ROOT / "src-tauri/runtime")
    parser.add_argument("--in-place", action="store_true", help="Use an already extracted .release-build runtime without another large copy")
    args = parser.parse_args()
    runtime = args.runtime.resolve()
    assert runtime == (ROOT / "src-tauri/runtime").resolve() or runtime.is_relative_to((ROOT / ".release-build").resolve())
    isolated = ROOT / ".test-localappdata" / ("packaged-" + uuid.uuid4().hex)
    isolated.mkdir(parents=True)
    if args.in_place:
        assert runtime.is_relative_to((ROOT / ".release-build").resolve())
        target_runtime = runtime
    else:
        shutil.copytree(runtime, isolated / "runtime")
        target_runtime = isolated / "runtime"
    env = {name: value for name, value in os.environ.items() if not name.startswith(("PYTHON", "NERO_", "HF_")) and name != "VIRTUAL_ENV"}
    env.update(LOCALAPPDATA=str(isolated / "profile"), APPDATA=str(isolated / "roaming"),
        PATH=str(Path(os.environ["SystemRoot"]) / "System32"), HF_HUB_OFFLINE="1", PYINSTALLER_RESET_ENVIRONMENT="1")
    started = time.perf_counter()
    result = subprocess.run([str(target_runtime / "backend/nero-backend.exe"), "--self-test-runtime"],
        cwd=isolated,env=env,capture_output=True,text=True,timeout=40,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    assert result.returncode == 0, "Frozen audio + Discord/STT self-test failed: " + result.stderr[-1500:]
    print(result.stdout.strip())
    child, bootstrap = start(target_runtime / "backend/nero-backend.exe", ["--backend"], env, isolated)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{bootstrap['port']}", timeout=10, trust_env=False) as client:
            headers = {"Authorization": "Bearer " + bootstrap["token"]}
            assert client.get("/ready").status_code == 401
            assert client.get("/ready", headers={**headers, "Origin":"tauri://localhost"}).status_code == 403
            assert client.get("/ready", headers=headers).json()["status"] == "ready"
            fresh = client.post("/internal/ai/action", headers=headers, json={"op":"migrate","legacy":{}}).json()["state"]
            assert all(not row["model_id"] and not row["voice_id"] for row in fresh["providers"])
            assert all(not row["enabled"] for row in fresh["routes"])
            assert client.get("/internal/history", headers=headers).json()["messages"] == []
            assert client.get("/internal/memory", headers=headers).json() == []
            assert client.get("/internal/stt/model", headers=headers).json()["ready"] is False
            assert client.post("/internal/stt/model", headers=headers, json={"confirmed":False}).json()["status"] == "consent_required"
        print(f"Packaged backend relocated readiness + clean defaults passed in {(time.perf_counter()-started)*1000:.1f} ms.")
    finally:
        stop(child)
    for parallel in (False, True):
        child, bootstrap = start(target_runtime / "stt/nero-stt.exe", ["--discord-parallel"] if parallel else [], env, isolated)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{bootstrap['port']}", timeout=10, trust_env=False) as client:
                headers = {"Authorization":"Bearer "+bootstrap["token"]}
                # STT publishes before Uvicorn enters its loop; bounded readiness wait.
                for retry in range(40):
                    try:
                        if client.get("/status", headers=headers).status_code == 200: break
                    except httpx.HTTPError: pass
                    time.sleep(0.05)
                status = client.get("/status", headers=headers).json()
                assert status["local_only"] and not status["model_loaded"]
                assert client.post("/preload", headers=headers).json()["status"] == "model_missing"
            print(f"Packaged STT relocated bootstrap passed: parallel={parallel}, no model/cache/cloud.")
        finally:
            stop(child)
