"""Explicit preparation of pinned Windows release tools; no model downloads."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

ROOT=Path(__file__).resolve().parents[1]
TOOLS=ROOT/".release-tools"


def fetch(item,target):
    if not target.exists():
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(item["url"],timeout=120) as response,target.open("xb") as output:
            if not response.url.startswith("https://"):raise RuntimeError("HTTPS required")
            while chunk:=response.read(1024*1024):output.write(chunk)
    with target.open("rb") as source:
        assert hashlib.file_digest(source,"sha256").hexdigest()==item["sha256"],"Pinned download hash mismatch"


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--fetch",action="store_true",help="Explicitly allow public build tool/dependency downloads")
    parser.add_argument("--bootstrap-only",action="store_true",help="Prepare CPython/build tools before the audio-only source build")
    options=parser.parse_args()
    if os.name!="nt" or not options.fetch:raise SystemExit("Windows only. Use --fetch to explicitly allow build downloads; models are never fetched.")
    pins=json.loads((ROOT/"packaging/sources.json").read_text())
    TOOLS.mkdir(exist_ok=True)
    fetch(pins["python"],TOOLS/"Python-3.12.16.tgz")
    source=TOOLS/"Python-3.12.16"
    if not source.exists():
        with tarfile.open(TOOLS/"Python-3.12.16.tgz") as archive:archive.extractall(TOOLS,filter="data")
    python=source/"PCbuild/amd64/python.exe"
    if not python.exists():
        subprocess.run(["cmd.exe","/d","/c",str(source/"PCbuild/get_externals.bat")],cwd=source,check=True)
        vswhere=Path(os.environ.get("ProgramFiles(x86)",r"C:\Program Files (x86)"))/"Microsoft Visual Studio/Installer/vswhere.exe"
        install=Path(subprocess.check_output([str(vswhere),"-latest","-products","*","-requires","Microsoft.Component.MSBuild","-property","installationPath"]).decode().strip())
        msbuild=install/"MSBuild/Current/Bin/msbuild.exe"
        candidates=list((install/"MSBuild/Microsoft/VC").glob("v*/Platforms/x64/PlatformToolsets/v*"))
        toolset="v143" if any(path.name=="v143" for path in candidates) else sorted(path.name for path in candidates)[-1]
        subprocess.run([str(msbuild),"PCbuild/pcbuild.proj","/t:Build","/m:2","/nologo","/v:minimal","/p:Configuration=Release","/p:Platform=x64","/p:PlatformToolset="+toolset,"/p:IncludeExternals=true","/p:IncludeTkinter=false"],cwd=source,check=True)
    assert subprocess.check_output([str(python),"-I","-c","import sys;print(sys.version.split()[0])"]).strip()==b"3.12.16"
    # Audio is built from exact FFmpeg/Opus source; never fetch the old full build.
    for kind in (("build",) if options.bootstrap_only else ("build","runtime-backend","runtime-stt")):
        directory=TOOLS/(kind+"-env")
        if not directory.exists():subprocess.run([str(python),"-m","venv",str(directory)],check=True)
        command=[str(directory/"Scripts/python.exe"),"-m","pip","install","--disable-pip-version-check","-r",str(ROOT/"packaging/build-tools.lock")]
        if kind!="build":
            requirements=ROOT/"backend"/("stt/requirements.lock" if kind=="runtime-stt" else "requirements.lock")
            if kind=="runtime-stt":
                filtered=ROOT/".release-build/runtime-stt-dependencies.lock"
                filtered.parent.mkdir(exist_ok=True)
                filtered.write_text("\n".join(line for line in requirements.read_text().splitlines() if not line.startswith("av=="))+"\n")
                requirements=filtered
            command += ["-r",str(requirements)]
        subprocess.run(command,cwd=ROOT,check=True)
        if kind=="runtime-stt":
            audio=json.loads((ROOT/"packaging/audio-runtime.json").read_text())
            wheel=ROOT/audio["wheel"]["path"]
            assert wheel.is_file() and hashlib.sha256(wheel.read_bytes()).hexdigest()==audio["wheel"]["sha256"], "Build the pinned repaired audio-only wheel first"
            subprocess.run([str(directory/"Scripts/python.exe"),"-m","pip","install","--no-index","--no-deps","--force-reinstall",str(wheel)],check=True)
    license_dir=TOOLS/"license-downloads"
    license_dir.mkdir(exist_ok=True)
    for name,pin in json.loads((ROOT/"packaging/license-sources.json").read_text()).items():
        fetch(pin,license_dir/(name+".txt"))
    print("Release tool preparation complete. No Whisper/Qwen weights or user configuration copied.")
