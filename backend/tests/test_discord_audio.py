import io
import math
from pathlib import Path
import struct
import subprocess
import wave
import pytest
from nero_backend.discord_audio import StdinOpusAudio

FFMPEG = Path(__file__).resolve().parents[2] / '.release-build/hotfix-alpha-nsis/runtime/backend/_internal/audio/ffmpeg.exe'

@pytest.mark.parametrize('format', ['wav', 'mp3'])
def test_exact_release_stdin_opus_packets(format):
    if not FFMPEG.is_file():
        pytest.skip('Exact extracted Alpha FFmpeg is not present')
    wav = io.BytesIO()
    with wave.open(wav, 'wb') as output:
        output.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        output.writeframes(struct.pack('<16000h', *[int(3000 * math.sin(2 * math.pi * 220 * i / 16000)) for i in range(16000)]))
    audio = wav.getvalue()
    if format == 'mp3':
        # Reuse the already generated public synthetic MP3; no cloud/user audio.
        fixture = Path(__file__).resolve().parents[2] / '.release-build/pyav-lgpl-prototype/fixtures/speech.mp3'
        if not fixture.is_file():
            pytest.skip('Synthetic MP3 fixture absent')
        audio = fixture.read_bytes()
    source = StdinOpusAudio(io.BytesIO(audio), executable=str(FFMPEG), pipe=True, stderr=subprocess.DEVNULL)
    try:
        packets = []
        while packet := source.read():
            packets.append(packet)
        assert source.is_opus() and len(packets) > 10
        assert sum(map(len, packets)) > 100
        assert source._process.wait(timeout=10) == 0
    finally:
        source.cleanup()


def test_only_stdin_input_is_rewritten(monkeypatch):
    import discord
    captured = []
    monkeypatch.setattr(StdinOpusAudio, "cleanup", lambda self: None)
    monkeypatch.setattr(discord.FFmpegOpusAudio, '_spawn_process', lambda self, args, **kwargs: captured.append((args, kwargs)))
    args = ['ffmpeg', '-i', '-', '-f', 'opus', '-']
    StdinOpusAudio.__new__(StdinOpusAudio)._spawn_process(args, stdin=123)
    assert args == ['ffmpeg', '-i', '-', '-f', 'opus', '-']
    assert captured == [(['ffmpeg', '-i', 'pipe:0', '-f', 'opus', '-'], {'stdin': 123})]


def test_actual_testtone_packets():
    from nero_backend.discord_audio import test_tone_wav
    if not FFMPEG.is_file():
        pytest.skip("Exact release FFmpeg absent")
    source = StdinOpusAudio(test_tone_wav(), executable=str(FFMPEG), pipe=True, stderr=subprocess.DEVNULL)
    try:
        count = 0
        while source.read():
            count += 1
        assert count > 10
        assert source._process.wait(timeout=10) == 0
    finally:
        source.cleanup()
