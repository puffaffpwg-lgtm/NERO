"""Freeze isolated release runtimes; never copy a venv, model cache or user DB.

Run with the CPython 3.12.16 build-tools environment described in packaging/README.
Dependencies come from separate clean release environments installed from the
exact-version locks; working environments and caches are never copied.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--kind", choices=("backend", "stt", "all"), default="all")
    args = parser.parse_args()
    assert sys.version_info[:3] == (3, 12, 16), "Use pinned release CPython"
    destination=(ROOT/"src-tauri/runtime").resolve()
    assert destination == ROOT.resolve()/"src-tauri/runtime", "Refuse external/junction output before PyInstaller cleanup"
    generated = ROOT / ".release-build/generated"
    generated.mkdir(parents=True, exist_ok=True)
    subprocess.run(["node", "--input-type=module", "-e", "import {activationWave} from './scripts/ensure-activation-sound.mjs';import{writeFileSync}from'node:fs';writeFileSync('.release-build/generated/nero-activation.wav',activationWave());"], cwd=ROOT, check=True)
    audio_pins = json.loads((ROOT / "packaging/audio-runtime.json").read_text())
    ffmpeg = ROOT / audio_pins["ffmpeg_root"]
    assert (ffmpeg / "bin/ffmpeg.exe").is_file()
    import hashlib
    for item in audio_pins["ffmpeg_files"]:
        assert hashlib.sha256((ffmpeg / item["path"]).read_bytes()).hexdigest() == item["sha256"], "Unverified audio runtime"
    # Refuse the upstream PyPI av wheel even if it has the same version number.
    site = ROOT / ".release-tools/runtime-stt-env/Lib/site-packages"
    assert (site / "av.libs/avcodec-62.dll").is_file() and not list((site / "av.libs").glob("*x26*")), "Install the pinned repaired audio-only wheel"
    for kind in (("backend", "stt") if args.kind == "all" else (args.kind,)):
        env = dict(os.environ, NERO_FREEZE_KIND=kind, NERO_FFMPEG_ROOT=str(ffmpeg),
            PYINSTALLER_CONFIG_DIR=str(ROOT / ".release-tools" / ("pyinstaller-cache-"+kind)),
            SOURCE_DATE_EPOCH=subprocess.check_output(["git", "show", "-s", "--format=%ct", "HEAD"], cwd=ROOT).decode().strip())
        python = ROOT / ".release-tools" / ("runtime-" + kind + "-env") / "Scripts/python.exe"
        assert python.is_file(), "Prepare the clean pinned runtime environments first"
        subprocess.run([str(python), "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(ROOT / "src-tauri/runtime"),
            "--workpath", str(ROOT / ".release-build" / kind), str(ROOT / "packaging/runtime.spec")], cwd=ROOT, env=env, check=True)
