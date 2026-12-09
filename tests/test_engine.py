# SPDX-License-Identifier: GPL-2.0-only
from __future__ import annotations

import hashlib
import io
import json
import tarfile
from pathlib import Path
from unittest.mock import Mock

import pytest

from study_builder.engine import EngineManifest, GetBibleSwordManager


@pytest.mark.parametrize(
    ("architecture", "sha256"),
    [
        ("x86_64", "58f8c1d1c0e23af0e121ce8ec192ab5d8d3da5fba9f832d7c678eceba5c7fbf5"),
        ("arm64", "03476d274f09638653cb770b304483b57fb49532499a37765cce89fed9c4e968"),
    ],
)
def test_manifest_pins_release_and_architectures(
    project_root: Path, monkeypatch, architecture: str, sha256: str
) -> None:
    manifest = EngineManifest.load(project_root / "conf/getbiblesword.json")
    assert manifest.version == "0.4.0"
    assert manifest.tag == "v0.4.0"
    monkeypatch.setattr("study_builder.engine.platform.system", lambda: "Linux")
    monkeypatch.setattr("study_builder.engine.platform.machine", lambda: architecture)
    asset = manifest.platform_asset()
    assert asset.name == f"getbiblesword-0.4.0-linux-{architecture}.tar.gz"
    assert asset.sha256 == sha256
    assert manifest.asset_url(asset) == (
        "https://get.vastdevelopmentmethod.com/api/packages/getBible/generic/getbiblesword/"
        f"0.4.0/{asset.name}"
    )


def test_release_asset_url_is_scoped_to_pinned_repository(
    project_root: Path, tmp_path: Path
) -> None:
    manager = GetBibleSwordManager(project_root / "conf/getbiblesword.json", tmp_path)
    manager._validate_asset_url(
        "https://get.vastdevelopmentmethod.com/api/packages/getBible/generic/getbiblesword/"
        "0.4.0/getbiblesword-0.4.0-linux-x86_64.tar.gz",
        "getbiblesword-0.4.0-linux-x86_64.tar.gz",
    )
    with pytest.raises(RuntimeError, match="outside https://get.vastdevelopmentmethod.com"):
        manager._validate_asset_url(
            "https://example.com/archive.tar.gz",
            "getbiblesword-0.4.0-linux-x86_64.tar.gz",
        )


def test_install_downloads_only_the_pinned_distributor_archive(
    project_root: Path, tmp_path: Path, monkeypatch
) -> None:
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz") as package:
        payload = b"test getbiblesword executable"
        member = tarfile.TarInfo("usr/bin/getbiblesword")
        member.mode = 0o755
        member.size = len(payload)
        package.addfile(member, io.BytesIO(payload))
    archive_bytes = archive.getvalue()
    archive_sha256 = hashlib.sha256(archive_bytes).hexdigest()
    manifest_value = json.loads(
        (project_root / "conf/getbiblesword.json").read_text(encoding="utf-8")
    )
    manifest_value["assets"]["linux-x86_64"]["sha256"] = archive_sha256
    manifest_path = tmp_path / "getbiblesword.json"
    manifest_path.write_text(json.dumps(manifest_value), encoding="utf-8")
    monkeypatch.setattr("study_builder.engine.platform.system", lambda: "Linux")
    monkeypatch.setattr("study_builder.engine.platform.machine", lambda: "x86_64")

    class PackageHttp:
        def __init__(self) -> None:
            self.urls: list[str] = []

        def download(self, url, target, expected_sha256=None, headers=None):
            self.urls.append(url)
            assert url == (
                "https://get.vastdevelopmentmethod.com/api/packages/getBible/generic/"
                "getbiblesword/0.4.0/getbiblesword-0.4.0-linux-x86_64.tar.gz"
            )
            assert expected_sha256 == archive_sha256
            assert headers is None
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive_bytes)
            return target

    http = PackageHttp()
    manager = GetBibleSwordManager(manifest_path, tmp_path, http=http)
    monkeypatch.setattr(manager, "verify", lambda executable: {"path": str(executable)})

    installed = manager.install()

    assert installed.read_bytes() == b"test getbiblesword executable"
    assert http.urls == [manager.manifest.asset_url(manager.manifest.platform_asset())]

    # Offline builds can restore a removed executable from the verified archive.
    installed.unlink()
    manager.offline = True
    assert manager.ensure().read_bytes() == b"test getbiblesword executable"
    assert http.urls == [manager.manifest.asset_url(manager.manifest.platform_asset())]


def test_offline_engine_rejects_missing_release_without_downloading(project_root, tmp_path) -> None:
    http = Mock()
    manager = GetBibleSwordManager(
        project_root / "conf/getbiblesword.json", tmp_path, http=http, offline=True
    )

    with pytest.raises(RuntimeError, match="no cached getbiblesword release exists"):
        manager.ensure()

    http.download.assert_not_called()


def test_offline_engine_verifies_cached_release_before_extracting(
    project_root, tmp_path, monkeypatch
) -> None:
    http = Mock()
    manager = GetBibleSwordManager(
        project_root / "conf/getbiblesword.json", tmp_path, http=http, offline=True
    )
    asset = manager.manifest.platform_asset()
    archive = tmp_path / "downloads/getbiblesword" / manager.manifest.version / asset.name
    archive.parent.mkdir(parents=True)
    archive.write_bytes(b"corrupt cached archive")
    extract = Mock()
    monkeypatch.setattr(manager, "_extract_binary", extract)

    with pytest.raises(RuntimeError, match="Checksum mismatch for cached"):
        manager.ensure()

    extract.assert_not_called()
    http.download.assert_not_called()
