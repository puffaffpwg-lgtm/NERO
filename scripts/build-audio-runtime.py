"""Rebuild the pinned audio runtime using the documented isolated MSYS2 setup.

Default verifies current artifacts. --build uses existing prepared source/tools,
two workers, bounded subprocesses; it never installs global software or repins
tracked hashes. New build outputs require explicit manifest review.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()
    manifest = json.loads((ROOT / "packaging/audio-runtime.json").read_text())
    ffmpeg = ROOT / manifest["ffmpeg_root"]
    if args.build:
        work = ROOT / ".release-build/audio-production"
        assert work.resolve().is_relative_to(ROOT.resolve())
        work.mkdir(parents=True, exist_ok=True)
        toolchain = ROOT / ".release-tools/msys2-build/portable/msys64"
        assert (toolchain / "usr/bin/make.exe").is_file(), "Prepare the pinned isolated MSYS2 environment first"
        # Verify source archives, never substitute a moving branch or binary build.
        source = manifest["sources"]["ffmpeg"]
        assert sha(ROOT / ".release-tools/redistribution-sources/downloads" / source["local_file"]) == source["sha256"]
        assert sha(ROOT / ".release-tools/audio-minimal/opus-1.5.2.tar.gz") == manifest["sources"]["opus"]["sha256"]
        vswhere = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
        studio = Path(subprocess.check_output([str(vswhere), "-latest", "-products", "*", "-requires",
            "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"], text=True).strip())
        cmake_root = studio / "Common7/IDE/CommonExtensions/Microsoft/CMake"
        prefix = ROOT / ".release-tools/audio-minimal/prefix"
        lines = ['@echo off', 'call "' + str(studio / "VC/Auxiliary/Build/vcvars64.bat") + '" >nul',
            'if errorlevel 1 exit /b 1',
            'set "PATH=' + str(cmake_root / "CMake/bin") + ';' + str(cmake_root / "Ninja") + ';%PATH%"',
            'cmake -S "' + str(ROOT / ".release-tools/audio-minimal/opus-1.5.2") + '" -B "' + str(ROOT / ".release-build/audio-minimal/opus") + '" -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="' + str(prefix) + '" -DOPUS_BUILD_SHARED_LIBRARY=OFF -DOPUS_BUILD_PROGRAMS=OFF -DOPUS_BUILD_TESTING=OFF -DOPUS_DNN=OFF',
            'if errorlevel 1 exit /b 1',
            'cmake --build "' + str(ROOT / ".release-build/audio-minimal/opus") + '" --parallel 2',
            'if errorlevel 1 exit /b 1',
            'cmake --install "' + str(ROOT / ".release-build/audio-minimal/opus") + '"',
            'if errorlevel 1 exit /b 1', 'set MSYSTEM=MSYS', 'set MSYS2_PATH_TYPE=inherit',
            '"' + str(toolchain / "usr/bin/bash.exe") + '" --login "' + str(ROOT / "scripts/build-audio-runtime.sh").replace("\\", "/") + '"']
        build_python = ROOT / ".release-tools/pyav-prototype-env/Scripts/python.exe"
        pyav_source = ROOT / ".release-tools/pyav-lgpl-prototype/av-15.1.0"
        lines += ['if errorlevel 1 exit /b 1',
            'set LIB=' + str(ROOT / ".release-tools/Python-3.12.16/PCbuild/amd64") + ';%LIB%',
            'cd /d "' + str(pyav_source) + '"',
            '"' + str(build_python) + '" setup.py build_ext --force --parallel=2 bdist_wheel --ffmpeg-dir="' + str(ffmpeg) + '"',
            'if errorlevel 1 exit /b 1',
            '"' + str(build_python) + '" -m delvewheel repair "' + str(pyav_source / "dist/av-15.1.0-cp312-cp312-win_amd64.whl") + '" --add-path "' + str(ffmpeg / "bin") + '" --no-mangle-all --exclude "vcruntime140.dll;vcruntime140_1.dll;msvcp140.dll;ucrtbase.dll" -w "' + str(ROOT / ".release-tools/audio-production/wheels") + '"']
        batch = work / "build-source.cmd"
        batch.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with (work / "rebuild.log").open("w", encoding="utf-8") as log:
            subprocess.run([os.environ["ComSpec"], "/d", "/c", str(batch)], cwd=ROOT, stdout=log,
                stderr=subprocess.STDOUT, check=True, timeout=600)
        print("Native rebuild finished. Repair/reinstall PyAV as documented and review new hashes before release.")
        return
    for item in manifest["ffmpeg_files"]:
        path = ffmpeg / item["path"]
        assert path.stat().st_size == item["bytes"] and sha(path) == item["sha256"], "Native audio hash mismatch"
    assert sha(ROOT / manifest["wheel"]["path"]) == manifest["wheel"]["sha256"], "Audio wheel hash mismatch"
    for item in manifest["microsoft"].values():
        assert sha(ROOT / item["path"]) == item["sha256"], "Microsoft redist hash mismatch"
    assert sha(ROOT / manifest["discord_opus"]["path"]) == manifest["discord_opus"]["sha256"], "Discord Opus hash mismatch"
    print(json.dumps({"audio_artifacts_verified": True, "source_revision": manifest["ffmpeg_revision"],
                      "global_changes": False, "legal_compliance_certified": False}))


if __name__ == "__main__":
    main()
