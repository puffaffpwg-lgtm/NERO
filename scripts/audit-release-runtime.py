"""Inspect shipping files and compressed Python constants without executing them.

No credentials/values are printed. Only the explicit release runtime is traversed.
This detects known token formats, not all possible secrets or malicious binaries.
"""
import argparse
import hashlib
import io
import json
import marshal
from pathlib import Path
import re
import types
import zipfile
import subprocess

from PyInstaller.archive.readers import CArchiveReader

ROOT=Path(__file__).resolve().parents[1]
PATTERN=re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----\r?\n[A-Za-z0-9+/=\r\n]{64,}-----END|\bsk[-_][A-Za-z0-9_-]{20,}|\bresell_api_[A-Za-z0-9_-]{16,}|\bmfa\.[A-Za-z0-9_-]{50,}")
findings=[]
checked=0
legacy_check=subprocess.run(["git","show","4bb83a4:README.md"],cwd=ROOT,capture_output=True)
legacy_readme=legacy_check.stdout if legacy_check.returncode == 0 else b""
LEGACY_IDS=re.findall(rb"(?:Voice ID|Model ID) `([^`]+)`",legacy_readme)


def inspect_bytes(label,data):
    global checked
    checked+=1
    # Public SSH security-key algorithm names in libssh/FFmpeg are not API keys.
    public_algorithms={b"sk-ecdsa-sha2-nistp256-cert-v01",b"sk-ssh-ed25519-cert-v01"}
    for match in PATTERN.finditer(data):
        if match.group() in public_algorithms and data[match.end():match.end()+len(b"@openssh.com")]==b"@openssh.com":
            continue
        findings.append(label)
    if any(value in data for value in LEGACY_IDS):findings.append(label+":legacy-author-default")


def inspect_code(label,code):
    if isinstance(code,types.CodeType):
        for value in code.co_consts:
            if isinstance(value,types.CodeType):inspect_code(label,value)
            elif isinstance(value,str):inspect_bytes(label,value.encode("utf-8",errors="replace"))
            elif isinstance(value,bytes):inspect_bytes(label,value)
            elif isinstance(value,(tuple,frozenset)):
                for item in value:
                    if isinstance(item,str):inspect_bytes(label,item.encode("utf-8",errors="replace"))
                    elif isinstance(item,bytes):inspect_bytes(label,item)


def inspect_archive(path):
    archive=CArchiveReader(str(path))
    for name,item in archive.toc.items():
        if item[-1]=="z":
            nested=archive.open_embedded_archive(name)
            for module in nested.toc:
                try:inspect_code(path.name+":"+module,nested.extract(module))
                except (ValueError,TypeError):raise RuntimeError("Archive parse failed; not declaring scan success") from None
        elif item[-1]=="s":
            inspect_code(path.name+":"+name,marshal.loads(archive.extract(name)))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--runtime",type=Path,default=ROOT/"src-tauri/runtime")
    args=parser.parse_args()
    runtime=args.runtime.resolve()
    allowed_roots=(ROOT/"src-tauri/runtime",ROOT/".release-build")
    assert any(runtime.is_relative_to(path.resolve()) for path in allowed_roots),"Explicit runtime/bundle inspection path required"
    manifest=[]
    for path in sorted(runtime.rglob("*")):
        assert not path.is_symlink(),"Symlink in release runtime"
        if not path.is_file():continue
        relative=path.relative_to(runtime)
        assert path.name != ".env" and not path.name.startswith(".env."),"Environment file in release"
        assert not set(relative.parts)&{".venv","recordings","logs","__pycache__",".cache"},"Forbidden runtime data folder: "+str(relative)
        assert relative.parts[:2] not in {("backend","models"),("stt","models")},"User model weights must not be bundled"
        assert path.suffix.lower() not in {".db",".sqlite",".sqlite3",".log",".mp3",".flac",".ogg",".m4a",".opus",".pcm",".safetensors",".pt",".pth"},"Forbidden release artifact"
        data=path.read_bytes()
        if path.suffix.lower()==".wav":
            assert str(relative).replace("\\","/")=="backend/_internal/assets/nero-activation.wav"
            assert data==(ROOT/".release-build/generated/nero-activation.wav").read_bytes(),"Unrecognized audio"
        inspect_bytes(str(relative),data)
        if path.name in {"nero-backend.exe","nero-stt.exe"}:inspect_archive(path)
        if path.suffix==".zip":
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for name in archive.namelist():
                    payload=archive.read(name)
                    inspect_bytes(str(relative)+":"+name,payload)
                    if name.endswith(".pyc"):inspect_code(str(relative)+":"+name,marshal.loads(payload[16:]))
        manifest.append({"path":str(relative).replace("\\","/"),"bytes":len(data),"sha256":hashlib.sha256(data).hexdigest()})
    print(json.dumps({"files":len(manifest),"bytes":sum(item["bytes"] for item in manifest),"inspected_items":checked,"candidate_locations":sorted(set(findings)),"values_suppressed":True}))
    assert not findings,"Secret-pattern candidate requires review; values suppressed"
    output=ROOT/".release-build/runtime-manifest.json"
    output.write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf-8")
