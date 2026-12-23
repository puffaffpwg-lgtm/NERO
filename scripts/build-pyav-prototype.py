"""Bounded, isolated PyAV rebuild using existing release FFmpeg; no promotion.

Default: verify inputs only. Explicit --fetch, --prepare, --build and --freeze
operate solely in ignored prototype folders, never src-tauri/runtime.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ".release-tools/pyav-lgpl-prototype"
ENV = ROOT / ".release-tools/pyav-prototype-env"
OUTPUT = ROOT / ".release-build/pyav-lgpl-prototype"
FFMPEG = ROOT / ".release-tools/ffmpeg/ffmpeg-n8.1.4-43-gfc652537fd-win64-lgpl-shared-8.1"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("fetch", "prepare", "build", "freeze"):
        parser.add_argument("--" + flag, action="store_true")
    args = parser.parse_args()
    for path in (TOOLS, ENV, OUTPUT):
        assert path.resolve().is_relative_to(ROOT.resolve()), "Refuse external/junction output"
    manifest = json.loads((ROOT / "packaging/pyav-prototype/inputs.json").read_text())
    TOOLS.mkdir(parents=True, exist_ok=True)
    for item in manifest["inputs"]:
        path = TOOLS / item["name"]
        assert path.name == item["name"] and item["bytes"] < 8 * 1024 * 1024
        if not path.exists():
            if not args.fetch:
                raise FileNotFoundError("Pinned input missing; explicit --fetch required")
            assert item["url"].startswith("https://files.pythonhosted.org/")
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(item["url"], timeout=40) as response:
                data = response.read(item["bytes"] + 1)
            assert len(data) == item["bytes"] and hashlib.sha256(data).hexdigest() == item["sha256"]
            with path.open("xb") as file:
                file.write(data)
        assert path.stat().st_size == item["bytes"] and hashlib.sha256(path.read_bytes()).hexdigest() == item["sha256"]
    source = TOOLS / "av-15.1.0"
    python = ENV / "Scripts/python.exe"
    base = ROOT / ".release-tools/Python-3.12.16/PCbuild/amd64/python.exe"
    if args.prepare:
        if not python.exists():
            subprocess.run([str(base), "-m", "venv", str(ENV)], check=True, timeout=60)
        if not source.exists():
            with tarfile.open(TOOLS / "av-15.1.0.tar.gz") as archive:
                for member in archive.getmembers():
                    assert (TOOLS / member.name).resolve().is_relative_to(TOOLS.resolve())
                    assert not member.issym() and not member.islnk()
                archive.extractall(TOOLS, filter="data")
        wheels = [str(TOOLS / item["name"]) for item in manifest["inputs"] if item["name"].endswith(".whl")]
        subprocess.run([str(python), "-m", "pip", "install", "--no-index", "--no-deps", *wheels], check=True, timeout=60)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if args.build:
        vswhere = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
        studio = Path(subprocess.check_output([str(vswhere), "-latest", "-products", "*", "-requires",
            "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"], text=True).strip())
        batch = OUTPUT / "build.cmd"
        batch.write_text('@echo off\ncall "' + str(studio / "VC/Auxiliary/Build/vcvars64.bat") + '" >nul\n'
            'if errorlevel 1 exit /b 1\nset PYTHONIOENCODING=utf-8\nset LIB=' + str(base.parent) + ';%LIB%\n'
            '"' + str(python) + '" setup.py build_ext --parallel=2 bdist_wheel --ffmpeg-dir="' + str(FFMPEG) + '"\n', encoding="utf-8")
        with (OUTPUT / "build.log").open("w", encoding="utf-8") as log:
            subprocess.run([os.environ["ComSpec"], "/d", "/c", str(batch)], cwd=source, stdout=log,
                stderr=subprocess.STDOUT, check=True, timeout=240)
        wheel = source / "dist/av-15.1.0-cp312-cp312-win_amd64.whl"
        subprocess.run([str(python), "-m", "pip", "install", "--no-index", "--no-deps", "--force-reinstall", str(wheel)], check=True, timeout=30)
    if args.build or args.freeze:
        site = ENV / "Lib/site-packages"
        (site / "nero-prototype-dependencies.pth").write_text(str(ROOT / ".release-tools/runtime-stt-env/Lib/site-packages") + "\n", encoding="utf-8")
        (site / "nero-prototype-dll.pth").write_text("import os; os._nero_prototype_dll_handle = os.add_dll_directory(" + repr(str(FFMPEG / "bin")) + ")\n", encoding="utf-8")
    if args.freeze:
        spec = (ROOT / "packaging/runtime.spec").read_text(encoding="utf-8")
        replacements = {
            "root = Path(SPECPATH).parent": "root = Path.cwd()",
            'site = root / ".release-tools" / ("runtime-" + kind + "-env") / "Lib/site-packages"':
                'site = root / ".release-tools/pyav-prototype-env/Lib/site-packages"',
            "data, binaries, hidden = [], [], []":
                'data, binaries, hidden = [], [(str(p), ".") for p in (root / ".release-tools/ffmpeg/ffmpeg-n8.1.4-43-gfc652537fd-win64-lgpl-shared-8.1/bin").glob("*.dll")], []',
        }
        for before, after in replacements.items():
            assert spec.count(before) == 1, "Base spec changed; review prototype recipe"
            spec = spec.replace(before, after)
        recipe = OUTPUT / "runtime.spec"
        recipe.write_text(spec, encoding="utf-8")
        environment = dict(os.environ, NERO_FREEZE_KIND="stt", PYTHONIOENCODING="utf-8",
            PYINSTALLER_CONFIG_DIR=str(ROOT / ".release-tools/pyinstaller-cache-prototype"))
        with (OUTPUT / "freeze.log").open("w", encoding="utf-8") as log:
            subprocess.run([str(python), "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(OUTPUT / "runtime"),
                "--workpath", str(OUTPUT / "freeze"), str(recipe)], cwd=ROOT, env=environment,
                stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
        for name in ("backend", "licenses"):
            destination = OUTPUT / "runtime" / name
            if not destination.exists():
                shutil.copytree(ROOT / "src-tauri/runtime" / name, destination)
    print(json.dumps({"verified_input_bytes": sum(x["bytes"] for x in manifest["inputs"]),
                      "production_runtime_changed": False, "promotion_approved": False,
                      "complete_corresponding_source": False}))


if __name__ == "__main__":
    main()
