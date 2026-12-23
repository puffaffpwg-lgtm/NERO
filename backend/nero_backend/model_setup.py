"""Explicit, pinned public model download. Never receives audio or API keys."""
import hashlib
import json
from pathlib import Path
import shutil
import threading
import time
from urllib.parse import urljoin, urlsplit
import uuid

import httpx
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict
from nero_backend.ai_registry import require_owner
from nero_backend.runtime_paths import whisper_directory

router = APIRouter(prefix="/internal/stt/model")
MANIFEST = json.loads((Path(__file__).resolve().parents[1] / "whisper_model.json").read_text(encoding="utf-8"))


def allowed_download(url):
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    return parsed.scheme == "https" and not parsed.username and not parsed.password and parsed.port in (None, 443) and (
        host == "huggingface.co" or host == "cdn-lfs.huggingface.co" or host.endswith(".hf.co"))


class ModelInstaller:
    def __init__(self, directory=None, client_factory=None):
        self.directory = Path(directory) if directory is not None else whisper_directory()
        self.client_factory = client_factory or (lambda: httpx.Client(timeout=httpx.Timeout(30, connect=10), trust_env=False, follow_redirects=False))
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.thread = None
        self.phase, self.completed = "idle", 0

    def status(self):
        try:
            ready = all((self.directory / name).is_file() and (self.directory / name).stat().st_size == info["size"] for name, info in MANIFEST["files"].items())
        except OSError:
            ready = False
        with self.lock:
            return {"ready": ready, "phase": self.phase, "downloaded_bytes": self.completed,
                "total_bytes": sum(info["size"] for info in MANIFEST["files"].values()), "license": "MIT", "model": "Whisper Small CPU INT8"}

    def start(self):
        with self.lock:
            if self.thread is not None and self.thread.is_alive():
                return "already_running"
            if self.cancel.is_set():
                return "stopping"
            self.phase, self.completed = "downloading", 0
            self.thread = threading.Thread(target=self._run, daemon=True, name="nero-model-download")
            self.thread.start()
        return "started"

    def _fetch(self, client, name, info, target):
        url = f"https://huggingface.co/{MANIFEST['repository']}/resolve/{MANIFEST['revision']}/{name}"
        deadline = time.monotonic() + 900
        for _ in range(6):
            if not allowed_download(url) or self.cancel.is_set():
                raise ValueError("download_denied")
            with client.stream("GET", url, follow_redirects=False) as response:
                if 300 <= response.status_code < 400:
                    url = urljoin(url, response.headers.get("location", ""))
                    continue
                response.raise_for_status()
                digest, count = hashlib.sha256(), 0
                with target.open("xb") as output:
                    for chunk in response.iter_bytes(1024 * 1024):
                        if self.cancel.is_set() or time.monotonic() > deadline:
                            raise ValueError("cancelled")
                        count += len(chunk)
                        if count > info["size"]:
                            raise ValueError("invalid_size")
                        digest.update(chunk)
                        output.write(chunk)
                        with self.lock:
                            self.completed += len(chunk)
                if count != info["size"] or digest.hexdigest() != info["sha256"]:
                    raise ValueError("integrity_failed")
                return
        raise ValueError("redirect_limit")

    def _run(self):
        parent = self.directory.parent
        staging = parent / (".nero-download-" + uuid.uuid4().hex)
        try:
            parent.mkdir(parents=True, exist_ok=True)
            if self.directory.exists():
                # Never replace/delete an existing user's model folder.
                for name, info in MANIFEST["files"].items():
                    with (self.directory / name).open("rb") as source:
                        digest = hashlib.file_digest(source, "sha256").hexdigest()
                    if digest != info["sha256"]:
                        raise ValueError("existing_model_conflict")
                phase = "ready"
            else:
                staging.mkdir()
                with self.client_factory() as client:
                    for name, info in MANIFEST["files"].items():
                        self._fetch(client, name, info, staging / name)
                if self.cancel.is_set():
                    raise ValueError("cancelled")
                staging.rename(self.directory)
                phase = "ready"
        except (ValueError, OSError, httpx.HTTPError):
            phase = "cancelled" if self.cancel.is_set() else "failed_existing_preserved" if self.directory.exists() else "download_failed"
        finally:
            # Only the unique staging directory created by this invocation.
            if staging.exists() and staging.resolve().parent == parent.resolve() and staging.name.startswith(".nero-download-"):
                try:
                    shutil.rmtree(staging)
                except OSError:
                    # Locked partial public model files must not leave the UI in
                    # a perpetual downloading state or trigger unsafe cleanup.
                    pass
        with self.lock:
            self.phase = phase

    def close(self):
        self.cancel.set()


class DownloadConsent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirmed: bool = False


@router.get("")
def status(request: Request):
    require_owner(request)
    return request.app.state.model_installer.status()


@router.post("")
def install(payload: DownloadConsent, request: Request):
    require_owner(request)
    if not payload.confirmed:
        return {"status": "consent_required"}
    return {"status": request.app.state.model_installer.start()}
