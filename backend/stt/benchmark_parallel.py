"""Offline Windows CPU benchmark. Does not import or alter the running STT service.

Run with the STT venv Python. Results are JSONL on stdout. Each configuration
runs in a fresh process with one shared model and two warm measured bursts.
"""
import argparse
import concurrent.futures
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parent
CASES = [(1, 6, 1), (1, 3, 1), (2, 3, 1), (2, 2, 2),
         (2, 3, 2), (2, 4, 2), (4, 1, 4), (4, 2, 4)]


class Memory(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
            "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
            "PrivateUsage")]


def rss_mb():
    memory = Memory()
    memory.cb = ctypes.sizeof(memory)
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    api = ctypes.windll.psapi.GetProcessMemoryInfo
    api.argtypes = [wintypes.HANDLE, ctypes.POINTER(Memory), wintypes.DWORD]
    if not api(kernel.GetCurrentProcess(), ctypes.byref(memory), memory.cb):
        raise ctypes.WinError()
    return memory.WorkingSetSize / 1024 ** 2


def worker(args):
    import ctranslate2
    import faster_whisper
    from faster_whisper.audio import decode_audio

    audio = decode_audio(str(args.wav), sampling_rate=16000)
    clips = [audio, audio[:11200], audio[11200:30400], audio[30400:]]
    references = ["Привет! Я Неро. Ну что, чем сегодня займёмся?",
                  "Привет", "Я Неро", "Ну что, чем сегодня займёмся"]
    jobs = list(range(4)) * 2
    load_start = time.perf_counter()
    model = faster_whisper.WhisperModel(
        str(ROOT / "models" / "faster-whisper-small"), device="cpu",
        compute_type="int8", cpu_threads=args.threads, num_workers=args.workers,
        local_files_only=True)
    load_s = time.perf_counter() - load_start

    def transcribe(index):
        segments, _ = model.transcribe(clips[index], language="ru", beam_size=3,
                                      condition_on_previous_text=False, vad_filter=False)
        return " ".join(segment.text.strip() for segment in segments).strip()

    # Identical sequential warm-up of all clips before measured concurrency.
    warm_text = [transcribe(index) for index in range(4)]
    results = []
    for repeat in range(2):
        stop = threading.Event()
        samples = []

        def monitor():
            while not stop.wait(0.05):
                samples.append(rss_mb())

        samples.append(rss_mb())
        thread = threading.Thread(target=monitor)
        thread.start()
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.clients) as pool:
            started = time.perf_counter()
            cpu_start = time.process_time()

            def execute(position, index):
                began = time.perf_counter()
                text = transcribe(index)
                return {"position": position, "clip": index,
                        "queue_s": began - started,
                        "inference_s": time.perf_counter() - began, "text": text}

            if args.ordered:
                # Four synthetic identities, two requests each. A lane owns one
                # identity and finishes its earlier request before the next.
                def lane(user):
                    return [execute(pos, index) for pos, index in enumerate(jobs) if pos % 4 == user]
                futures = [pool.submit(lane, user) for user in range(4)]
                entries = sorted([entry for future in futures for entry in future.result()],
                                 key=lambda entry: entry["position"])
            else:
                futures = [pool.submit(execute, pos, index) for pos, index in enumerate(jobs)]
                entries = [future.result() for future in futures]
            elapsed = time.perf_counter() - started
            cpu = time.process_time() - cpu_start
        stop.set()
        thread.join()
        results.append({"repeat": repeat, "wall_s": elapsed,
                        "segments_per_s": len(jobs) / elapsed,
                        "audio_seconds_per_s": sum(len(clips[i]) / 16000 for i in jobs) / elapsed,
                        "cpu_machine_pct": cpu / elapsed / os.cpu_count() * 100,
                        "cpu_core_equivalents": cpu / elapsed,
                        "rss_peak_mb": max(samples),
                        "queue_mean_s": statistics.mean(e["queue_s"] for e in entries),
                        "queue_max_s": max(e["queue_s"] for e in entries),
                        "inference_mean_s": statistics.mean(e["inference_s"] for e in entries),
                        "entries": entries})
    print(json.dumps({"clients": args.clients, "cpu_threads": args.threads, "ordered": args.ordered,
                      "num_workers": args.workers, "load_s": load_s,
                      "logical_cpus": os.cpu_count(), "faster_whisper": faster_whisper.__version__,
                      "ctranslate2": ctranslate2.__version__,
                      "fixture_sha256": hashlib.sha256(args.wav.read_bytes()).hexdigest(),
                      "clip_seconds": [len(c) / 16000 for c in clips],
                      "references": references, "warm_text": warm_text, "rounds": results},
                     ensure_ascii=True), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wav", type=Path, default=ROOT.parent / "tts/output/nero_first.wav")
    parser.add_argument("--clients", type=int)
    parser.add_argument("--threads", type=int)
    parser.add_argument("--workers", type=int)
    parser.add_argument("--ordered", action="store_true")
    args = parser.parse_args()
    if args.clients:
        worker(args)
        return
    for clients, threads, workers in CASES:
        subprocess.run([sys.executable, str(Path(__file__).resolve()), "--wav", str(args.wav),
                        "--clients", str(clients), "--threads", str(threads),
                        "--workers", str(workers)] + (["--ordered"] if args.ordered else []), check=True)


if __name__ == "__main__":
    main()
