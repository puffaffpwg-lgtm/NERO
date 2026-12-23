"""Прямая проверка: загрузка модели, синтез фразы Неро, замеры VRAM/RAM/времени."""
import os
import sys
import time
import warnings

warnings.filterwarnings("ignore")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

import psutil
import torch

MODEL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models",
                         "Qwen3-TTS-12Hz-1.7B-VoiceDesign")
PHRASE = "Привет! Я Неро. Ну что, чем сегодня займёмся?"
INSTRUCT = (
    "Молодой женский голос, 18-20 лет, тёплый и приятный тембр. "
    "Естественная живая разговорная речь, как в голосовом чате: мягкие интонации "
    "с заметными подъёмами на вопросах, короткие естественные паузы между мыслями. "
    "Не читает как диктор новостей и не звучит как робот-синтезатор."
)

proc = psutil.Process(os.getpid())


def ram():
    vm = psutil.virtual_memory()
    return (proc.memory_info().rss / 1024**3, vm.available / 1024**3)


def vram():
    if not torch.cuda.is_available():
        return (0.0, 0.0)
    free, total = torch.cuda.mem_get_info()
    return (torch.cuda.memory_allocated() / 1024**3, (total - free) / 1024**3)


print("cuda_available", torch.cuda.is_available(), flush=True)
print("device", torch.cuda.get_device_name(0), flush=True)
r, a = ram(); v, vu = vram()
print(f"before_load rss={r:.2f}GB avail={a:.2f}GB vram_used={vu:.2f}GB", flush=True)

from qwen_tts import Qwen3TTSModel

t0 = time.perf_counter()
try:
    model = Qwen3TTSModel.from_pretrained(MODEL_DIR, device_map="cuda:0",
                                          dtype=torch.bfloat16,
                                          attn_implementation="sdpa")
except Exception as exc:
    print("sdpa_failed", type(exc).__name__, str(exc)[:200], flush=True)
    model = Qwen3TTSModel.from_pretrained(MODEL_DIR, device_map="cuda:0",
                                          dtype=torch.bfloat16)
load_s = time.perf_counter() - t0
r, a = ram(); v, vu = vram()
print(f"load_seconds={load_s:.1f} rss={r:.2f}GB avail={a:.2f}GB vram_used={vu:.2f}GB", flush=True)
print("sample_rate_attr", getattr(model, "sample_rate", None), flush=True)

t1 = time.perf_counter()
wavs, sr = model.generate_voice_design(text=PHRASE, language="Russian", instruct=INSTRUCT)
first_s = time.perf_counter() - t1
import numpy as np
audio = np.asarray(wavs[0], dtype="float32").reshape(-1)
print(f"first_gen_seconds={first_s:.2f} sr={sr} samples={audio.size} "
      f"duration={audio.size/sr:.2f}s peak={float(np.max(np.abs(audio))):.3f}", flush=True)

import soundfile as sf
os.makedirs("output", exist_ok=True)
sf.write("output/nero_first.wav", audio, sr, format="WAV", subtype="PCM_16")
print("wrote output/nero_first.wav", flush=True)

t2 = time.perf_counter()
wavs2, _ = model.generate_voice_design(text=PHRASE, language="Russian", instruct=INSTRUCT)
print(f"second_gen_seconds={time.perf_counter()-t2:.2f}", flush=True)

r, a = ram(); v, vu = vram()
print(f"peak rss={r:.2f}GB avail={a:.2f}GB vram_used={vu:.2f}GB vram_alloc={v:.2f}GB", flush=True)
print("OK", flush=True)
