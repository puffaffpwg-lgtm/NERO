"""Synthetic local format/concurrency smoke for an explicit frozen runtime."""
import argparse
import base64
import concurrent.futures
import importlib.util
import io
import json
import os
from pathlib import Path
import time
import wave

import httpx

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("smoke", ROOT / "scripts/smoke-packaged-runtime.py")
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=ROOT / "src-tauri/runtime")
    parser.add_argument("--profile", type=Path, required=True)
    args = parser.parse_args()
    runtime, profile = args.runtime.resolve(), args.profile.resolve()
    assert runtime == (ROOT / "src-tauri/runtime").resolve() or runtime.is_relative_to((ROOT / ".release-build").resolve())
    assert profile.is_relative_to((ROOT / ".test-localappdata").resolve()) and profile.name.startswith("release-model-")
    wav = ROOT / ".release-build/fixtures/russian-synthetic.wav"
    fixtures = ROOT / ".release-build/pyav-lgpl-prototype/fixtures"
    paths = [wav, fixtures / "speech.webm", fixtures / "speech.m4a", fixtures / "speech.mp3"]
    assert all(path.is_file() for path in paths), "Prepare only local synthetic fixtures; never substitute personal audio"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "NERO_", "HF_")) and k != "VIRTUAL_ENV"}
    env.update(LOCALAPPDATA=str(profile), APPDATA=str(profile / "roaming"),
        PATH=str(Path(os.environ["SystemRoot"]) / "System32"), PYINSTALLER_RESET_ENVIRONMENT="1", HF_HUB_OFFLINE="1")
    child, bootstrap = smoke.start(runtime / "stt/nero-stt.exe", ["--discord-parallel"], env, profile)
    url = f"http://127.0.0.1:{bootstrap['port']}"
    headers = {"Authorization": "Bearer " + bootstrap["token"]}
    try:
        with httpx.Client(base_url=url, timeout=90, trust_env=False) as client:
            for _ in range(40):
                try:
                    if client.get("/status", headers=headers).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(.05)
            results = []
            for path in paths:
                result = client.post("/transcribe", headers=headers, json={"audio": base64.b64encode(path.read_bytes()).decode(), "language": "ru"}).json()
                assert result["status"] == "ok" and result["text"].strip(), path.suffix
                results.append({"format": path.suffix, "text": result["text"], "decode_ms": result.get("decode_ms")})
        with wave.open(str(wav), "rb") as source:
            params, pcm = source.getparams(), source.readframes(source.getnframes())
        width = params.nchannels * params.sampwidth
        middle = len(pcm) // 2 // width * width
        pieces = {}
        for speaker, raw in (("synthetic-A", pcm[:middle]), ("synthetic-B", pcm[middle:])):
            data = io.BytesIO()
            with wave.open(data, "wb") as output:
                output.setparams(params)
                output.writeframes(raw)
            pieces[speaker] = data.getvalue()

        def send(audio):
            with httpx.Client(base_url=url, timeout=90, trust_env=False) as client:
                return client.post("/transcribe", headers=headers, json={"audio": base64.b64encode(audio).decode(), "language": "ru"}).json()

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            pending = {key: pool.submit(send, value) for key, value in pieces.items()}
            streams = {key: task.result() for key, task in pending.items()}
        assert all(result["status"] == "ok" and result["text"].strip() for result in streams.values())
        assert streams["synthetic-A"]["text"] != streams["synthetic-B"]["text"]
        print(json.dumps({"formats": results, "two_streams": streams, "fixture": "synthetic SAPI only", "live_discord": False}, ensure_ascii=True))
    finally:
        smoke.stop(child)


if __name__ == "__main__":
    main()
