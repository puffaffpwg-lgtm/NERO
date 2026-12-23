"""The only backend/Discord entry point in the packaged runtime."""
import multiprocessing
import os
from pathlib import Path
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    if getattr(sys, "frozen", False):
        ffmpeg = Path(sys._MEIPASS) / "audio" / "ffmpeg.exe"
        if not ffmpeg.is_file():
            raise SystemExit(2)
        os.environ["IMAGEIO_FFMPEG_EXE"] = str(ffmpeg)
        os.environ["HF_HUB_OFFLINE"] = "1"
    if sys.argv[1:] in (["--self-test-audio"], ["--self-test-runtime"]):
        import json
        import subprocess
        import discord
        import voice_recv_dave
        import davey
        import webrtcvad
        opus = Path(discord.__file__).parent / "bin/libopus-0.x64.dll"
        # Exercise discord.py's actual default loader, not a bypass path.
        import math
        import struct
        encoder = discord.opus.Encoder()
        assert encoder.get_opus_version() == "libopus 1.5.2"
        assert Path(discord.opus._lib._name).resolve() == opus.resolve()
        decoder = discord.opus.Decoder()
        pcm = struct.pack("<1920h", *[int(4000 * math.sin(2 * math.pi * (220 if i % 2 == 0 else 440) * (i // 2) / 48000)) for i in range(1920)])
        for _ in range(20):
            packet = encoder.encode(pcm, 960)
            restored = decoder.decode(packet, fec=False)
            assert len(restored) == 3840 and any(restored)
        assert len(decoder.decode(None, fec=False)) == 3840
        signal = (Path(sys._MEIPASS) / "assets/nero-activation.wav").read_bytes()
        decoded = subprocess.run([str(ffmpeg), "-v", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "2", "-ar", "48000", "pipe:1"],
            input=signal, capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        assert decoded.returncode == 0 and len(decoded.stdout) == 46080 and discord.opus.is_loaded()
        print(json.dumps({"audio_helpers":"ok","system_cue_pcm_bytes":len(decoded.stdout),"dave_import":"ok","opus_version":"1.5.2","opus_stereo_roundtrips":20}))
        if sys.argv[1:] == ["--self-test-runtime"]:
            import asyncio
            from nero_backend.discord_bot import LocalSTT
            async def check_child():
                recognizer = LocalSTT()
                try:
                    await recognizer.start()
                    await recognizer.preload_task
                    assert recognizer.worker_count == 2 and recognizer.preload_status == "model_missing"
                finally:
                    recognizer.stop()
            asyncio.run(check_child())
            print(json.dumps({"frozen_discord_to_stt":"ok","workers":2,"model":"not_installed"}))
        raise SystemExit(0)
    if sys.argv[1:] == ["--discord-bot"]:
        from nero_backend.discord_bot import main
    elif not sys.argv[1:] or sys.argv[1:] == ["--backend"]:
        from nero_backend.desktop import main
    else:
        raise SystemExit(2)
    raise SystemExit(main())
