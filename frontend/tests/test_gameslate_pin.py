"""``./run gameslate-pin``: moving the bundle to a GameSlate release (system AC-S10)."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import tarfile
from typing import TYPE_CHECKING

import pytest
from tools import gameslate_pin as gp

from n64mini.paths import REPO_ROOT

if TYPE_CHECKING:
    from pathlib import Path

REPO = "Ryandev/gameslate"
BASE = f"https://github.com/{REPO}/releases/download/v9.0.0"


def _archive(path: Path, files: dict[str, bytes]) -> bytes:
    with tarfile.open(path, "w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path.read_bytes()


GOOD = {
    "gameslate-9.0.0/gameslate.mjs": b"// daemon",
    "gameslate-9.0.0/web/index.html": b"<!doctype html>",
    "gameslate-9.0.0/LICENSE": b"MIT",
    "gameslate-9.0.0/plugins/n64/manifest.json": b'{"id": "n64", "version": "0.70.0"}',
    "gameslate-9.0.0/plugins/idtech1/manifest.json": b'{"id": "idtech1"}',
    "gameslate-9.0.0/plugins/n64/index.js": b"",
}


def _api(*names: str) -> dict[str, object]:
    return {
        "tag_name": "v9.0.0",
        "assets": [{"name": n, "browser_download_url": f"{BASE}/{n}"} for n in names],
    }


def test_the_repository_is_the_one_the_pin_downloads_from() -> None:
    manifest = json.loads((REPO_ROOT / "bundle/n64mini.json").read_text(encoding="utf-8"))
    assert gp.repo_of(gp.component(manifest)) == REPO
    assert gp.api_url(REPO, "latest") == f"https://api.github.com/repos/{REPO}/releases/latest"
    assert gp.api_url(REPO, "v9.0.0").endswith("/releases/tags/v9.0.0")
    bad: list[dict[str, object]] = [
        {"version": "abc"},
        {"fetch": {"url": "https://example.com/g.tar.gz"}},
    ]
    for entry in bad:
        with pytest.raises(gp.PinError, match="no GitHub release download"):
            gp.repo_of(entry)
    with pytest.raises(gp.PinError, match="has no tool:gameslate"):
        gp.component({"components": [{"name": "tool:node"}]})


def test_a_release_needs_one_archive_and_its_checksum() -> None:
    archive = "gameslate-9.0.0.tar.gz"
    assert gp.release_from(_api(archive, f"{archive}.sha256", "notes.txt")) == gp.Release(
        "v9.0.0", f"{BASE}/{archive}", f"{BASE}/{archive}.sha256"
    )
    with pytest.raises(gp.PinError, match=r"no single gameslate-X\.Y\.Z\.tar\.gz"):
        gp.release_from(_api("notes.txt"))
    with pytest.raises(gp.PinError, match=r"publishes no gameslate-9\.0\.0\.tar\.gz\.sha256"):
        gp.release_from(_api(archive))
    digest = "ab" * 32
    assert gp.published_sha256(f"{digest}  {archive}\n") == digest
    with pytest.raises(gp.PinError, match="isn't a SHA-256"):
        gp.published_sha256("<html>not found</html>")


def test_the_archive_must_hold_what_the_console_runs(tmp_path: Path) -> None:
    _archive(tmp_path / "good.tgz", GOOD)
    assert gp.check_archive(tmp_path / "good.tgz") == {"idtech1": "?", "n64": "0.70.0"}
    no_web = {k: v for k, v in GOOD.items() if "/web/" not in k}
    _archive(tmp_path / "no-web.tgz", no_web)
    with pytest.raises(gp.PinError, match=r"has no web/index\.html"):
        gp.check_archive(tmp_path / "no-web.tgz")
    _archive(tmp_path / "two.tgz", {**GOOD, "stray.txt": b""})
    with pytest.raises(gp.PinError, match="one folder"):
        gp.check_archive(tmp_path / "two.tgz")


def test_pinning_changes_only_gameslates_entry() -> None:
    text = (REPO_ROOT / "bundle/n64mini.json").read_text(encoding="utf-8")
    release = gp.Release("v9.0.0", f"{BASE}/gameslate-9.0.0.tar.gz", "unused")
    after = gp.pinned(text, release, "cd" * 32)
    entry = gp.component(json.loads(after))
    assert entry["version"] == "v9.0.0"
    assert entry["fetch"] == {"url": f"{BASE}/gameslate-9.0.0.tar.gz", "sha256": "cd" * 32}
    lines = zip(text.splitlines(), after.splitlines(), strict=True)
    changed = [old for old, new in lines if old != new]
    assert len(changed) == 3  # the version, the url and the sha256 lines; the layout is kept


def _fake_downloads(
    monkeypatch: pytest.MonkeyPatch, archive: bytes, sha256_file: str, api: dict[str, object]
) -> list[str]:
    asked: list[str] = []

    def get(url: str) -> bytes:
        asked.append(url)
        if url.startswith("https://api.github.com/"):
            return json.dumps(api).encode()
        return sha256_file.encode() if url.endswith(".sha256") else archive

    monkeypatch.setattr(gp, "_get", get)
    return asked


def test_main_pins_a_release_that_matches_its_checksum(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = tmp_path / "n64mini.json"
    manifest.write_text((REPO_ROOT / "bundle/n64mini.json").read_text(encoding="utf-8"))
    archive = _archive(tmp_path / "a.tgz", GOOD)
    digest = hashlib.sha256(archive).hexdigest()
    api = _api("gameslate-9.0.0.tar.gz", "gameslate-9.0.0.tar.gz.sha256")
    asked = _fake_downloads(monkeypatch, archive, f"{digest}  gameslate-9.0.0.tar.gz\n", api)
    assert gp.main(["v9.0.0", "--manifest", str(manifest)]) == 0
    assert asked[0] == f"https://api.github.com/repos/{REPO}/releases/tags/v9.0.0"
    entry = gp.component(json.loads(manifest.read_text(encoding="utf-8")))
    assert entry["fetch"] == {"url": f"{BASE}/gameslate-9.0.0.tar.gz", "sha256": digest}
    out = capsys.readouterr().out
    assert "tool:gameslate: v2.3.0 -> v9.0.0" in out
    assert "plugin n64 0.70.0" in out


def test_main_refuses_a_download_that_does_not_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = tmp_path / "n64mini.json"
    before = (REPO_ROOT / "bundle/n64mini.json").read_text(encoding="utf-8")
    manifest.write_text(before)
    archive = _archive(tmp_path / "a.tgz", GOOD)
    api = _api("gameslate-9.0.0.tar.gz", "gameslate-9.0.0.tar.gz.sha256")
    _fake_downloads(monkeypatch, archive, "00" * 32 + "  gameslate-9.0.0.tar.gz\n", api)
    assert gp.main(["--manifest", str(manifest)]) == 1
    assert "the release says 0000" in capsys.readouterr().err
    assert manifest.read_text(encoding="utf-8") == before  # nothing is written


def test_a_failed_download_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ran: list[list[str]] = []

    def curl(argv: list[str], **_k: object) -> subprocess.CompletedProcess[bytes]:
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 22, b"", b"curl: (22) returned error: 404\n")

    monkeypatch.setattr(subprocess, "run", curl)
    manifest = tmp_path / "n64mini.json"
    manifest.write_text((REPO_ROOT / "bundle/n64mini.json").read_text(encoding="utf-8"))
    assert gp.main(["v0.0.0", "--manifest", str(manifest)]) == 1
    assert ran[0][:2] == ["curl", "-fsSL"]
    assert "couldn't download" in capsys.readouterr().err
