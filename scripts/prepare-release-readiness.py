"""Verify/fetch the private licensing evidence; never certify redistribution.

No downloaded code is executed or extracted. --fetch explicitly permits network.
--assemble writes a private companion directory, not the existing installer.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "packaging/readiness"
CACHE = ROOT / ".release-tools/redistribution-sources/downloads"
HOSTS = {"codeload.github.com", "raw.githubusercontent.com", "static.crates.io", "ffmpeg.org"}


class SourceRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def validate_url(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in HOSTS or parsed.username or parsed.password or parsed.port not in (None, 443):
        raise ValueError("Source URL is not an allowed public HTTPS origin")


def checked_file(item, fetch):
    name = item["local_file"]
    if name in ("", ".", "..") or Path(name).name != name or "\\" in name or "/" in name:
        raise ValueError("Source filename must be a basename")
    path = CACHE / name
    if path.is_symlink():
        raise ValueError("Source cache symlinks are not allowed")
    if not path.exists():
        if not fetch:
            raise FileNotFoundError("Missing pinned source; run with --fetch: " + item["label"])
        validate_url(item["url"])
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), SourceRedirect())
        request = urllib.request.Request(item["url"], headers={"User-Agent": "NERO-release-readiness"})
        with opener.open(request, timeout=45) as response:
            data = response.read(item["bytes"] + 1)
        if len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError("Source integrity mismatch: " + item["label"])
        CACHE.mkdir(parents=True, exist_ok=True)
        # Never overwrite an existing source, including a failed earlier download.
        with path.open("xb") as output:
            output.write(data)
    if path.stat().st_size != item["bytes"]:
        raise ValueError("Source size mismatch: " + item["label"])
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != item["sha256"]:
            raise ValueError("Source hash mismatch: " + item["label"])
    return path


def companion_destination(path):
    destination = path.resolve()
    release_root = (ROOT / "release-artifacts").resolve()
    if not release_root.is_relative_to(ROOT.resolve()) or destination == release_root or not destination.is_relative_to(release_root):
        raise ValueError("Companion destination must stay inside release-artifacts")
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--assemble", action="store_true")
    parser.add_argument("--destination", type=Path, default=ROOT / "release-artifacts/licensing")
    args = parser.parse_args()
    manifest = json.loads((EVIDENCE / "source-manifest.json").read_text(encoding="utf-8"))
    items = manifest["archives"] + manifest["evidence_files"]
    assert manifest["redistribution_ready"] is False and manifest["complete_corresponding_source"] is False
    assert len({item["local_file"] for item in items}) == len(items)
    assert all(0 < item["bytes"] <= 32 * 1024 * 1024 for item in items)
    assert sum(item["bytes"] for item in items) == manifest["total_source_bytes"] <= 96 * 1024 * 1024
    bundle = EVIDENCE / "THIRD_PARTY_NOTICE_BUNDLE.txt"
    assert hashlib.sha256(bundle.read_bytes()).hexdigest() == manifest["notice_bundle_sha256"]
    sources = [checked_file(item, args.fetch) for item in items]
    if args.assemble:
        destination = companion_destination(args.destination)
        if destination.exists():
            raise FileExistsError("Private companion already exists; preserve/review it instead of overwriting")
        destination.mkdir(parents=True)
        (destination / "sources").mkdir()
        for path in sources:
            shutil.copyfile(path, destination / "sources" / path.name)
        for name in ("source-manifest.json", "binary-evidence.json", "ffmpeg-dependencies.json", "THIRD_PARTY_NOTICE_BUNDLE.txt", "COMPONENT_NOTICES.md"):
            shutil.copyfile(EVIDENCE / name, destination / name)
        shutil.copyfile(ROOT / "docs/RELEASE_READINESS.md", destination / "README.md")
        shutil.copyfile(ROOT / "LICENSE", destination / "NERO_LICENSE.txt")
    print(json.dumps({"verified_artifacts": len(items), "source_bytes": manifest["total_source_bytes"],
                      "notice_texts": manifest["notice_text_count"], "redistribution_ready": False,
                      "installer_modified": False, "network_requested": args.fetch}))


if __name__ == "__main__":
    main()
