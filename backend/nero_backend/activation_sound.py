"""Local acknowledgement audio shared with the Desktop webview."""

import io
import wave
from functools import lru_cache
from pathlib import Path

import discord

DEFAULT_VOLUME = 35
_ASSET = Path(__file__).resolve().parents[1] / "assets" / "nero-activation.wav"


def parse_volume(value: str) -> int | None:
    value = value.strip()
    if len(value) <= 3 and value.isascii() and value.isdecimal() and int(value) <= 100:
        return int(value)
    return None


@lru_cache(maxsize=1)
def activation_pcm() -> bytes:
    with wave.open(str(_ASSET), "rb") as sound:
        if (sound.getframerate(), sound.getnchannels(), sound.getsampwidth()) != (48000, 2, 2):
            raise ValueError("unexpected activation sound format")
        return sound.readframes(sound.getnframes())


def activation_source(volume: int) -> discord.PCMVolumeTransformer:
    return discord.PCMVolumeTransformer(discord.PCMAudio(io.BytesIO(activation_pcm())), volume=volume / 100)
