"""Use only the existing pinned public model and a generated synthetic test WAV."""
import base64
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
import uuid

import httpx
from importlib.util import module_from_spec, spec_from_file_location

ROOT=Path(__file__).resolve().parents[1]
spec=spec_from_file_location("smoke",ROOT/"scripts/smoke-packaged-runtime.py")
smoke=module_from_spec(spec)
spec.loader.exec_module(smoke)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--runtime",type=Path,default=ROOT/"src-tauri/runtime")
    parser.add_argument("--profile",type=Path,help="Reuse only an isolated release-model-* fixture profile to avoid copying public weights again")
    args=parser.parse_args()
    runtime=args.runtime.resolve()
    assert runtime==(ROOT/"src-tauri/runtime").resolve() or runtime.is_relative_to((ROOT/".release-build").resolve())
    manifest=json.loads((ROOT/"backend/whisper_model.json").read_text())
    profile=args.profile.resolve() if args.profile else ROOT/".test-localappdata"/("release-model-"+uuid.uuid4().hex)
    assert profile.is_relative_to((ROOT/".test-localappdata").resolve()) and profile.name.startswith("release-model-")
    model=profile/"NERO/models/faster-whisper-small"
    model.mkdir(parents=True,exist_ok=True)
    for name, info in manifest["files"].items():
        source=ROOT/"backend/stt/models/faster-whisper-small"/name
        with source.open("rb") as stream:
            assert hashlib.file_digest(stream,"sha256").hexdigest()==info["sha256"],"Existing public model differs from pinned manifest"
        target=model/name
        if target.exists():
            with target.open("rb") as stream:assert hashlib.file_digest(stream,"sha256").hexdigest()==info["sha256"],"Preserve differing fixture files"
        else:shutil.copyfile(source,target)
    env={name:value for name,value in os.environ.items() if not name.startswith(("PYTHON","HF_","NERO_")) and name!="VIRTUAL_ENV"}
    env.update(LOCALAPPDATA=str(profile),APPDATA=str(profile/"roaming"),HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",PYINSTALLER_RESET_ENVIRONMENT="1",PATH=str(Path(os.environ["SystemRoot"])/"System32"))
    audio=base64.b64encode((ROOT/".release-build/fixtures/russian-synthetic.wav").read_bytes()).decode()
    for parallel in (False,True):
        child,bootstrap=smoke.start(runtime/"stt/nero-stt.exe",["--discord-parallel"] if parallel else [],env,profile)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{bootstrap['port']}",timeout=90,trust_env=False) as client:
                headers={"Authorization":"Bearer "+bootstrap["token"]}
                for retry in range(40):
                    try:
                        if client.get("/status",headers=headers).status_code==200:break
                    except httpx.HTTPError:pass
                    time.sleep(.05)
                started=time.perf_counter()
                reply=client.post("/transcribe",headers=headers,json={"audio":audio,"language":"ru"}).json()
                assert reply["status"]=="ok" and reply["text"].strip(),"Packaged inference must return nonempty text"
                print(json.dumps({"packaged_parallel":parallel,"elapsed_ms":round((time.perf_counter()-started)*1000,1),"text":reply["text"]},ensure_ascii=True))
        finally:smoke.stop(child)
