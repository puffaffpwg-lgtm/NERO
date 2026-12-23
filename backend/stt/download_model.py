"""Download the single CPU INT8-friendly local STT model, never at runtime."""
from pathlib import Path
from huggingface_hub import snapshot_download

target = Path(__file__).resolve().parent / "models" / "faster-whisper-small"
snapshot_download("Systran/faster-whisper-small", local_dir=target)
print(f"Model ready: {target}")
