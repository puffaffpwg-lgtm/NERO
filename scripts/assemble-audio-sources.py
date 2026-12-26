"""Assemble exact corresponding sources/notices beside the private installer.

No binaries/toolchain caches, user databases or audio recordings are enumerated.
Only manifest-pinned upstream archives and the explicit text allowlist are read.
"""
import argparse
import hashlib
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    manifest = json.loads((ROOT / "packaging/audio-source-closure.json").read_text())
    parser = argparse.ArgumentParser()
    parser.add_argument("--destination", default="release-artifacts/audio-only")
    args = parser.parse_args()
    version = json.loads((ROOT / "package.json").read_text())["version"]
    output = ROOT / args.destination / f"NERO_{version}_sources.zip"
    if output.exists():
        raise FileExistsError("Preserve existing source companion; choose a new candidate before replacing it")
    output.parent.mkdir(parents=True, exist_ok=True)
    texts = ["LICENSE", "docs/RELEASE_0_2_0_ALPHA_1.md", "docs/AUDIO_RUNTIME_BUILD.md", "scripts/build-audio-runtime.py", "scripts/build-discord-opus.ps1", "scripts/build-audio-runtime.sh",
             "scripts/build-runtimes.py", "scripts/prepare-release.py", "packaging/runtime.spec", "packaging/backend_entry.py",
             "packaging/updater-dependencies.json", "docs/UPDATER.md", "package.json", "package-lock.json",
             "src-tauri/Cargo.toml", "src-tauri/Cargo.lock", "src-tauri/tauri.conf.json",
             "scripts/collect-release-notices.py", "scripts/assemble-audio-sources.py", "packaging/hooks/hook-imageio_ffmpeg.py", "packaging/license-sources.json",
             "packaging/stt_entry.py", "packaging/audio-runtime.json", "packaging/audio-toolchain.json", "packaging/audio-source-closure.json",
             "packaging/audio-pyav-bootstrap.patch", "packaging/build-tools.lock", "packaging/sources.json", "backend/requirements.lock",
             "packaging/audio-discord-opus-notice.txt",
             "backend/stt/requirements.lock", "packaging/pyav-prototype/inputs.json", "packaging/readiness/COMPONENT_NOTICES.md",
             "packaging/readiness/THIRD_PARTY_NOTICE_BUNDLE.txt", "packaging/THIRD_PARTY_NOTICES.md"]
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_STORED) as archive:
        for index, item in enumerate(manifest["sources"]):
            path = (ROOT / item["path"]).resolve()
            assert path.is_relative_to(ROOT.resolve()) and not path.is_symlink()
            with path.open("rb") as stream:
                assert hashlib.file_digest(stream, "sha256").hexdigest() == item["sha256"]
            archive.write(path, "upstream/" + str(index) + "-" + path.name)
        for relative in texts:
            archive.write(ROOT / relative, relative)
        for path in sorted((ROOT / "src-tauri/runtime/licenses").glob("*")):
            if path.is_file() and path.suffix in {".txt", ".json"}:
                archive.write(path, "runtime-notices/" + path.name)
    print(json.dumps({"file": str(output.relative_to(ROOT)), "bytes": output.stat().st_size,
                      "sha256": hashlib.sha256(output.read_bytes()).hexdigest(), "legal_compliance_certified": False}))


if __name__ == "__main__":
    main()
