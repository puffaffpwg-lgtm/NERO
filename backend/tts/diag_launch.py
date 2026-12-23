"""Диагностика запуска TTS с теми же argv, cwd, env и stdin, что и Rust.

Полный отчёт: backend/tts/diag_report.txt; полный stderr:
backend/tts/diag_stderr.txt. Отличие от Rust неизбежно: stderr перенаправлен
в файл вместо null, stdout читается после bootstrap, чтобы его сохранить.
Оба отличия обозначены в отчёте. Логи содержат bootstrap-токен и НЕ коммитятся.
"""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

CALLER_CWD = os.getcwd()
ROOT = os.path.dirname(os.path.abspath(__file__))
PYTHON = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
ARGV = [PYTHON, "-I", "nero_tts_service.py"]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="backslashreplace")

# Переменные, которые реально влияют на Python/CUDA/HF. Собираем до изменений,
# чтобы в отчёте было видно фактическое окружение родителя.
RELEVANT = [
    "PATH", "SYSTEMROOT", "COMSPEC", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA",
    "CUDA_VISIBLE_DEVICES", "CUDA_PATH", "HF_HUB_OFFLINE", "HF_HOME",
    "HF_HUB_DISABLE_TELEMETRY", "TRANSFORMERS_OFFLINE", "DO_NOT_TRACK",
    "PYTHONHOME", "PYTHONPATH", "PYTHONNOUSERSITE", "NERO_TTS_PRELOAD",
    "NUMBER_OF_PROCESSORS", "OS", "PROCESSOR_ARCHITECTURE",
    "CUDA_HOME", "CUDA_DEVICE_ORDER", "PYTORCH_CUDA_ALLOC_CONF",
    "PYTORCH_ALLOC_CONF", "TORCH_HOME", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
    "HF_HUB_ENABLE_HF_TRANSFER", "HF_ENDPOINT",
]

env = dict(os.environ)
# Rust передаёт только NERO_TTS_PRELOAD=0. Ничего другого не добавляем,
# иначе диагностика будет проверять другой запуск.
env["NERO_TTS_PRELOAD"] = "0"

report = open(os.path.join(ROOT, "diag_report.txt"), "w", encoding="utf-8")
stderr_file = open(os.path.join(ROOT, "diag_stderr.txt"), "w", encoding="utf-8")


def log(line: str) -> None:
    print(line, flush=True)
    report.write(line + "\n")
    report.flush()


log("mode              = Rust argv/cwd/env/stdin; stderr captured instead of null")
log(f"argv              = {ARGV}")
log(f"rust_caller_cwd   = {CALLER_CWD}")
log(f"child_cwd         = {ROOT}")
log(f"python exists     = {os.path.exists(PYTHON)}")
log(f"service exists    = {os.path.exists(os.path.join(ROOT, 'nero_tts_service.py'))}")
log(f"model dir exists  = {os.path.isdir(os.path.join(ROOT, 'models', 'Qwen3-TTS-12Hz-1.7B-VoiceDesign'))}")
log("--- relevant env (inherited) ---")
for key in RELEVANT:
    value = os.environ.get(key)
    log(f"  {key} = {value!r}")
log("--- env passed to child (differs from inherited) ---")
for key in sorted(set(env) | set(os.environ)):
    if env.get(key) != os.environ.get(key):
        log(f"  {key} = {env.get(key)!r}")
log("")

started = time.perf_counter()
log(f"start_wall_time = {time.strftime('%Y-%m-%dT%H:%M:%S%z')}")
proc = subprocess.Popen(
    ARGV,
    cwd=ROOT,
    env=env,
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=stderr_file,
    creationflags=0x08000000,  # CREATE_NO_WINDOW, как в Rust
)


def status(port, token):
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/internal/tts/status",
        headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode())


def post(path, port, token, body):
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode())


phase = "unknown"
stdout_chunks = []
stdout_thread = None
try:
    line = proc.stdout.readline().decode()
    stdout_chunks.append(line)
    # Drain the same stdout pipe Rust opens. This does not alter argv, cwd,
    # environment, stdio handles or deadlines; it tests whether Rust's
    # bootstrap-only reader causes a full pipe and deadlock.
    def drain_stdout():
        while chunk := os.read(proc.stdout.fileno(), 4096):
            stdout_chunks.append(chunk.decode("utf-8", errors="replace"))

    stdout_thread = threading.Thread(target=drain_stdout, daemon=True)
    stdout_thread.start()
    log(f"[{time.perf_counter() - started:6.1f}s] bootstrap received ({len(line)} bytes)")
    if not line.strip():
        code = proc.poll()
        log(f"NO BOOTSTRAP. exit_code={code}")
    else:
        payload = json.loads(line)
        port, token = payload["port"], payload["token"]
        log(f"[{time.perf_counter() - started:6.1f}s] port={port}")
        log(f"status before load = {status(port, token)['phase']}")
        log(f"POST /load -> {post('/internal/tts/load', port, token, {})}")
        deadline = time.perf_counter() + 120
        while time.perf_counter() < deadline:
            time.sleep(5)
            try:
                current = status(port, token)
            except (urllib.error.URLError, OSError) as exc:
                code = proc.poll()
                log(f"[{time.perf_counter() - started:6.1f}s] status failed: {type(exc).__name__} exit={code}")
                break
            phase = current["phase"]
            log(f"[{time.perf_counter() - started:6.1f}s] phase={phase} "
                f"error={current['error']} load_seconds={current['load_seconds']} "
                f"child_alive={proc.poll() is None}")
            if phase in ("ready", "failed"):
                break
        else:
            log(f"[{time.perf_counter() - started:6.1f}s] STILL '{phase}' after 120s — load hung")

        if phase == "ready":
            t = time.perf_counter()
            body = {"text": "Привет! Я Неро.", "voice": "nero",
                    "language": "Auto", "generation": 1}
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/internal/tts/synthesize",
                data=json.dumps(body).encode(), method="POST",
                headers={"Authorization": f"Bearer {token}",
                         "Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=180) as response:
                raw = response.read()
            log(f"synth ok: {time.perf_counter() - t:.1f}s bytes={len(raw)} magic={raw[:4]!r}")
finally:
    natural_exit = proc.poll()
    log(f"\nexit_code_before_cleanup = {natural_exit!r}")
    if natural_exit is None:
        log("cleanup = forced kill of diagnostic child")
        proc.kill()
    code = proc.wait()
    if stdout_thread:
        stdout_thread.join(timeout=2)
    total = time.perf_counter() - started
    stderr_file.flush()
    stderr_file.close()
    with open(os.path.join(ROOT, "diag_stderr.txt"), encoding="utf-8", errors="replace") as handle:
        err = handle.read()
    log(f"exit_code_after_cleanup = {code}")
    log(f"total_seconds = {total:.1f}")
    log(f"final_phase = {phase}")
    log("--- stdout (complete) ---")
    log("".join(stdout_chunks))
    log(f"stderr_bytes = {len(err)}")
    log("--- stderr (tail 3000) ---")
    log(err[-3000:] if err else "(empty)")
    report.close()
