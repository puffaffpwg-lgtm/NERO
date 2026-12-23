"""One-off helper: download Qwen3-TTS VoiceDesign weights into backend/tts/models."""
from pathlib import Path

from huggingface_hub import snapshot_download

REPO = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"

target = Path(__file__).resolve().parent / "models" / REPO.split("/")[1]
path = snapshot_download(repo_id=REPO, local_dir=str(target), local_dir_use_symlinks=False)
print("DONE", path, flush=True)
