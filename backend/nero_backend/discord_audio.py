"""Compatibility with the packaged audio-only FFmpeg and discord.py 2.7.1."""
import discord


class StdinOpusAudio(discord.FFmpegOpusAudio):
    def _spawn_process(self, args, **subprocess_kwargs):
        # Only rewrite an explicit stdin input; leave output/options untouched.
        args = list(args)
        for index in range(1, len(args)):
            if args[index - 1] == "-i" and args[index] == "-":
                args[index] = "pipe:0"
        return super()._spawn_process(args, **subprocess_kwargs)


def test_tone_wav():
    """One quiet synthetic second; no recordings or lavfi/device dependency."""
    import io
    import math
    import struct
    import wave
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        samples = [int(3000 * math.sin(2 * math.pi * 440 * i / 16000) * min(1, i / 320, (15999 - i) / 320)) for i in range(16000)]
        output.writeframes(struct.pack("<16000h", *samples))
    buffer.seek(0)
    return buffer
