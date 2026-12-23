import hashlib
from pathlib import Path
import sys

import httpx
import pytest
from fastapi.testclient import TestClient

from nero_backend import model_setup
from nero_backend.app import create_app
from nero_backend.config import Settings
from nero_backend.runtime_paths import stt_command


@pytest.fixture
def tiny_manifest(monkeypatch):
    data = b"public synthetic model fixture"
    manifest = {"repository":"Systran/faster-whisper-small", "revision":"a"*40,
        "files":{"model.bin":{"size":len(data),"sha256":hashlib.sha256(data).hexdigest()}}}
    monkeypatch.setattr(model_setup,"MANIFEST",manifest)
    return data


def installer(tmp_path, handler):
    return model_setup.ModelInstaller(tmp_path/"models/small",client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler)))


def test_pinned_download_integrity_and_offline_existing_model(tmp_path,tiny_manifest):
    calls=[]
    def endpoint(request):
        calls.append(request)
        assert "authorization" not in request.headers and "xi-api-key" not in request.headers
        assert request.url.host == "huggingface.co"
        return httpx.Response(200,content=tiny_manifest)
    service=installer(tmp_path,endpoint)
    service._run()
    assert service.status()["phase"]=="ready" and service.status()["ready"]
    service._run()
    assert len(calls)==1 and (service.directory/"model.bin").read_bytes()==tiny_manifest


@pytest.mark.parametrize("mode",["bad_hash","bad_size","host_redirect","cancelled"])
def test_failed_download_is_atomic_and_never_redirects_credentials(tmp_path,tiny_manifest,mode):
    calls=[]
    def endpoint(request):
        calls.append(request)
        if mode=="host_redirect":return httpx.Response(302,headers={"location":"https://unexpected.example/private"})
        return httpx.Response(200,content=(b"x"*len(tiny_manifest) if mode=="bad_hash" else tiny_manifest+b"x"))
    service=installer(tmp_path,endpoint)
    if mode=="cancelled":service.close()
    service._run()
    assert not service.directory.exists()
    assert not list(service.directory.parent.glob(".nero-download-*"))
    assert service.status()["phase"] in {"download_failed","cancelled"}
    assert len(calls)<=1


def test_existing_users_model_is_never_replaced(tmp_path,tiny_manifest):
    service=installer(tmp_path,lambda _:pytest.fail("Existing files must not initiate download"))
    service.directory.mkdir(parents=True)
    original=service.directory/"model.bin"
    original.write_bytes(b"user-existing-different-model")
    service._run()
    assert original.read_bytes()==b"user-existing-different-model"
    assert service.status()["phase"]=="failed_existing_preserved"


def test_locked_partial_cleanup_still_reaches_a_terminal_state(tmp_path,tiny_manifest,monkeypatch):
    service=installer(tmp_path,lambda _:httpx.Response(200,content=b"wrong"))
    def locked(_):raise PermissionError("test-only locked file")
    monkeypatch.setattr(model_setup.shutil,"rmtree",locked)
    service._run()
    assert service.status()["phase"]=="download_failed" and not service.status()["ready"]


def test_owner_consent_required_and_no_automatic_model_download(db_path,monkeypatch):
    app=create_app(Settings(),session_token="a"*64,relay_token="b"*64,database_path=db_path)
    monkeypatch.setattr(app.state.model_installer,"start",lambda:pytest.fail("No consent"))
    with TestClient(app) as client:
        assert client.get("/internal/stt/model").status_code==401
        assert client.get("/internal/stt/model",headers={"Authorization":"Bearer "+"b"*64}).status_code==403
        result=client.post("/internal/stt/model",headers={"Authorization":"Bearer "+"a"*64},json={"confirmed":False})
        assert result.json()["status"]=="consent_required"


def test_frozen_discord_uses_sibling_stt_never_dev_env(tmp_path,monkeypatch):
    executable=tmp_path/"runtime/backend/nero-backend.exe"
    stt=tmp_path/"runtime/stt/nero-stt.exe"
    stt.parent.mkdir(parents=True)
    stt.touch()
    monkeypatch.setattr(sys,"frozen",True,raising=False)
    monkeypatch.setattr(sys,"executable",str(executable))
    command,cwd=stt_command(True)
    assert command==[str(stt),"--discord-parallel"] and cwd==stt.parent
    stt.unlink()
    with pytest.raises(RuntimeError,match="stt_runtime_missing"):stt_command()
