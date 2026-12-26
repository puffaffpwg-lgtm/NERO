# PyInstaller 6.22.3, CPython 3.12.16; build each runtime in a separate process.
import os
import json
import hashlib
from pathlib import Path
import sys

root = Path(SPECPATH).parent
kind = os.environ["NERO_FREEZE_KIND"]
assert kind in {"backend", "stt"}
site = root / ".release-tools" / ("runtime-" + kind + "-env") / "Lib/site-packages"
assert Path(sys.prefix).resolve() == site.parents[1].resolve(), "Run the matching clean release environment"
sys.path.insert(0, str(root / "backend"))
from PyInstaller.utils.hooks import collect_all, copy_metadata

data, binaries, hidden = [], [], []
packages = ["discord", "discord.ext.voice_recv", "voice_recv_dave", "davey", "nacl", "webrtcvad"] if kind == "backend" else ["ctranslate2", "av", "onnxruntime", "tokenizers", "faster_whisper"]
for package in packages:
    package_data, package_binaries, package_hidden = collect_all(package)
    data += package_data
    binaries += package_binaries
    hidden += package_hidden

if kind == "backend":
    opus_pin = json.loads((root / "packaging/audio-runtime.json").read_text())["discord_opus"]
    opus_source = root / opus_pin["path"]
    assert hashlib.sha256(opus_source.read_bytes()).hexdigest() == opus_pin["sha256"]
    data = [(src, dst) for src, dst in data if not Path(src).name.lower().startswith("libopus-")]
    binaries = [(src, dst) for src, dst in binaries if not Path(src).name.lower().startswith("libopus-")]
    binaries.append((str(opus_source), "discord/bin"))
    hidden += ["_cffi_backend"]
    data += [(str(root / "backend/wake_words.json"), "."), (str(root / "backend/voice_dialogue.json"), "."),
             (str(root / "backend/whisper_model.json"), "."),
             (str(root / "backend/personality.json"), "."),
             (str(root / "backend/context_policy.json"), "."),
             (str(root / ".release-build/generated/nero-activation.wav"), "assets")]
    audio = Path(os.environ["NERO_FFMPEG_ROOT"]) / "bin"
    binaries += [(str(path), "audio") for path in audio.iterdir() if path.suffix.lower() == ".dll" or path.name == "ffmpeg.exe"]
    entry = root / "packaging/backend_entry.py"
else:
    entry = root / "packaging/stt_entry.py"

analysis = Analysis([str(entry)], pathex=[str(root / "backend"), str(root / "backend/stt")],
    binaries=binaries, datas=data, hiddenimports=hidden,
    hookspath=[str(root / "packaging/hooks")],
    excludes=["pytest", "torch", "torchaudio", "transformers", "tkinter", "IPython", "matplotlib"],
    noarchive=False)
# License/data hooks may copy pip-generated AUTHORS.pyc. These caches are not
# runtime modules (the required Python bytecode lives in PYZ/base_library.zip).
analysis.datas = [item for item in analysis.datas if "__pycache__" not in Path(item[0]).parts and not item[0].endswith(".pyc")]
# Windows 10/11 supplies UCRT/API sets. App-local CRT comes only from the
# byte-verified official redist sources, including the unchanged NumPy DLL.
audio_pins = json.loads((root / "packaging/audio-runtime.json").read_text())
verified_binaries = []
for destination, source, typecode in analysis.binaries:
    name = Path(destination).name.lower()
    if name == "ucrtbase.dll" or name.startswith("api-ms-win-"):
        continue
    if name in audio_pins["microsoft"]:
        pin = audio_pins["microsoft"][name]
        source = str(root / pin["path"])
        assert hashlib.sha256(Path(source).read_bytes()).hexdigest() == pin["sha256"]
    elif name.startswith(("msvcp", "vcruntime")) and name.endswith(".dll"):
        raise RuntimeError("Unverified Microsoft runtime dependency: " + name)
    verified_binaries.append((destination, source, typecode))
analysis.binaries = verified_binaries
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name="nero-"+kind,
    debug=False, strip=False, upx=False, console=True, disable_windowed_traceback=True,
    contents_directory="_internal")
collection = COLLECT(exe, analysis.binaries, analysis.datas, strip=False, upx=False, name=kind)
