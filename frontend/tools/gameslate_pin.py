"""Pin GameSlate's release in the console bundle (system AC-S10): ``./run gameslate-pin [vX.Y.Z]``.

With no version it takes GameSlate's latest release. It downloads that release's archive, refuses
it unless it matches the SHA-256 the release publishes beside it and holds what the console runs
(``frontend/run``'s ``gameslate_check``), then rewrites ``tool:gameslate`` in
``bundle/n64mini.json`` (version, ``fetch.url``, ``fetch.sha256``) and nothing else. It prints the
plugins the release carries, so a bump says which games' plugins it moves. The repository is the
one the current pin downloads from, so the pin is the only place that names it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

MANIFEST: Final = Path(__file__).resolve().parents[2] / "bundle" / "n64mini.json"
COMPONENT: Final = "tool:gameslate"
NEEDED: Final = ("gameslate.mjs", "web/index.html", "LICENSE")  # as frontend/run's gameslate_check
_REPO_RE: Final = re.compile(r"^https://github\.com/([\w.-]+/[\w.-]+)/releases/download/")
_ARCHIVE_RE: Final = re.compile(r"^gameslate-\d+\.\d+\.\d+\.tar\.gz$")
_SHA256_RE: Final = re.compile(r"^([0-9a-f]{64})\b")


class PinError(RuntimeError):
    """The release can't be pinned: none found, or its archive isn't what it says."""


@dataclass(frozen=True, slots=True)
class Release:
    """A GameSlate release's tag and the download addresses of its archive and checksum."""

    tag: str
    archive_url: str
    sha256_url: str


def component(manifest: dict[str, object]) -> dict[str, object]:
    """The manifest's ``tool:gameslate`` entry."""
    for entry in cast("list[dict[str, object]]", manifest["components"]):
        if entry.get("name") == COMPONENT:
            return entry
    raise PinError(f"bundle/n64mini.json has no {COMPONENT}")


def repo_of(entry: dict[str, object]) -> str:
    """``owner/name`` of the GitHub repository the current pin downloads from."""
    fetch = entry.get("fetch")
    url = cast("dict[str, object]", fetch).get("url") if isinstance(fetch, dict) else None
    match = _REPO_RE.match(url) if isinstance(url, str) else None
    if match is None:
        raise PinError(f"{COMPONENT} has no GitHub release download to update ({url!r})")
    return match[1]


def api_url(repo: str, version: str) -> str:
    """The GitHub API address of release ``version`` (``latest``: the newest)."""
    which = "latest" if version == "latest" else f"tags/{version}"
    return f"https://api.github.com/repos/{repo}/releases/{which}"


def release_from(api_answer: dict[str, object]) -> Release:
    """The archive and its checksum, from the GitHub API's answer about a release."""
    tag = str(api_answer["tag_name"])
    assets = {
        str(a["name"]): str(a["browser_download_url"])
        for a in cast("list[dict[str, object]]", api_answer.get("assets", []))
    }
    archives = [name for name in assets if _ARCHIVE_RE.match(name)]
    if len(archives) != 1:
        raise PinError(
            f"release {tag} has no single gameslate-X.Y.Z.tar.gz (assets: {sorted(assets)})"
        )
    archive = archives[0]
    if f"{archive}.sha256" not in assets:
        raise PinError(f"release {tag} publishes no {archive}.sha256 to check the download against")
    return Release(tag, assets[archive], assets[f"{archive}.sha256"])


def published_sha256(sha256_file: str) -> str:
    """The digest in a ``sha256sum``-style line."""
    match = _SHA256_RE.match(sha256_file.strip())
    if match is None:
        raise PinError(f"the published checksum isn't a SHA-256: {sha256_file.strip()[:80]!r}")
    return match[1]


def check_archive(path: Path) -> dict[str, str]:
    """Plugin id -> version, once the archive is one folder holding what the console runs."""
    with tarfile.open(path, "r:gz") as tar:
        names = tar.getnames()
        tops = {name.split("/", 1)[0] for name in names}
        if len(tops) != 1:
            raise PinError(f"the archive should hold one folder, not {sorted(tops)}")
        top = tops.pop()
        for needed in NEEDED:
            if f"{top}/{needed}" not in names:
                raise PinError(f"the archive has no {needed}")
        plugins: dict[str, str] = {}
        for name in names:
            parts = name.split("/")
            if parts[1:2] == ["plugins"] and parts[3:] == ["manifest.json"]:
                member = tar.extractfile(name)
                if member is not None:
                    plugins[parts[2]] = str(json.load(member).get("version", "?"))
        return dict(sorted(plugins.items()))


def pinned(manifest_text: str, release: Release, sha256: str) -> str:
    """The manifest with ``tool:gameslate`` on ``release``; everything else as it was."""
    manifest = json.loads(manifest_text)
    entry = component(manifest)
    entry["version"] = release.tag
    entry["fetch"] = {"url": release.archive_url, "sha256": sha256}
    return json.dumps(manifest, indent=1, ensure_ascii=False) + "\n"


def _get(url: str) -> bytes:
    """``url``'s body, by curl as ``frontend/run`` downloads (fails on an HTTP error)."""
    done = subprocess.run(
        ["curl", "-fsSL", "--max-time", "120", "-A", "n64mini-gameslate-pin", url],
        capture_output=True,
        check=False,
    )
    if done.returncode != 0:
        raise PinError(f"couldn't download {url}: {done.stderr.decode().strip()}")
    return done.stdout


def download_checked(release: Release) -> tuple[str, dict[str, str]]:
    """The release archive's SHA-256 and its plugins, once it matches its published checksum."""
    expected = published_sha256(_get(release.sha256_url).decode())
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "gameslate.tar.gz"
        archive.write_bytes(_get(release.archive_url))
        actual = hashlib.sha256(archive.read_bytes()).hexdigest()
        if actual != expected:
            raise PinError(f"the download's SHA-256 is {actual}, the release says {expected}")
        return actual, check_archive(archive)


def main(argv: list[str] | None = None) -> int:
    """Pin the release named on the command line (or the latest); 1 when it can't be pinned."""
    parser = argparse.ArgumentParser(description="Pin GameSlate's release in the console bundle.")
    parser.add_argument("version", nargs="?", default="latest", help="a tag (vX.Y.Z), or latest")
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    args = parser.parse_args(argv)
    text = args.manifest.read_text(encoding="utf-8")
    try:
        before = component(json.loads(text))
        release = release_from(json.loads(_get(api_url(repo_of(before), args.version))))
        sha256, plugins = download_checked(release)
    except PinError as exc:
        print(f"gameslate-pin: {exc}", file=sys.stderr)
        return 1
    args.manifest.write_text(pinned(text, release, sha256), encoding="utf-8")
    print(f"{COMPONENT}: {before.get('version')} -> {release.tag}")
    for plugin, version in plugins.items():
        print(f"  plugin {plugin} {version}")
    print("Next: ./run check, ./run bundle DIR (and the VM), then commit bundle/n64mini.json.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
