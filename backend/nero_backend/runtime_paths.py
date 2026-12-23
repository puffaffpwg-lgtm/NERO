"""Installed paths are fixed relative to frozen binaries, never repository/cache."""
import os
from pathlib import Path
import sys


def whisper_directory():
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parents[1] / "stt/models/faster-whisper-small"
    root = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if not root:
        raise RuntimeError("local_data_unavailable")
    return Path(root) / "NERO" / "models" / "faster-whisper-small"


def stt_command(parallel=False):
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve().parent.parent / "stt" / "nero-stt.exe"
        if not executable.is_file():
            raise RuntimeError("stt_runtime_missing")
        return [str(executable)] + (["--discord-parallel"] if parallel else []), executable.parent
    root = Path(__file__).resolve().parents[1] / "stt"
    python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return [str(python), "-I", "nero_stt_service.py"] + (["--discord-parallel"] if parallel else []), root
