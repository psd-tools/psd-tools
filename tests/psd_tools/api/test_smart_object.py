import io
import logging
import os
import struct
import sys
import tracemalloc
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from psd_tools.api import smart_object
from psd_tools.api.layers import SmartObjectLayer
from psd_tools.api.psd_image import PSDImage
from psd_tools.api.smart_object import SmartObject
from psd_tools.constants import LinkedLayerType, Tag
from psd_tools.psd.linked_layer import LinkedLayer, LinkedLayers
from psd_tools.psd.tagged_blocks import TaggedBlock

from ..utils import full_name

windows_only = pytest.mark.skipif(
    sys.platform != "win32", reason="UNC and device paths are specific to Windows"
)

logger = logging.getLogger(__name__)


@pytest.fixture
def embedded_object() -> Iterator[SmartObject]:
    psdimage = PSDImage.open(full_name("placedLayer.psd"))
    layer = psdimage[3]
    assert isinstance(layer, SmartObjectLayer)
    yield layer.smart_object


@pytest.fixture
def external_object() -> Iterator[SmartObject]:
    psdimage = PSDImage.open(full_name("placedLayer.psd"))
    layer = psdimage[1]
    assert isinstance(layer, SmartObjectLayer)
    yield layer.smart_object


@pytest.fixture
def linked_layer_png() -> Iterator[bytes]:
    with open(full_name("linked-layer.png"), "rb") as f:
        yield f.read()


def test_smart_object_data(
    embedded_object: SmartObject, linked_layer_png: bytes, tmp_path: Path
) -> None:
    assert embedded_object.kind in "data"
    assert embedded_object.filename == "linked-layer.png"
    assert embedded_object.filetype == "png"
    assert embedded_object.unique_id == "5a96c404-ab9c-1177-97ef-96ca454b82b7"
    assert embedded_object.is_psd() is False
    assert embedded_object.warp
    assert embedded_object.resolution == 144.0
    assert embedded_object.filesize == 17272
    assert embedded_object.data == linked_layer_png
    with embedded_object.open() as f:
        assert f.read() == linked_layer_png
    tmppath = tmp_path / embedded_object.filename
    embedded_object.save(str(tmppath))


def test_smart_object_external(
    external_object: SmartObject, linked_layer_png: bytes
) -> None:
    assert external_object.kind in "external"
    assert external_object.filename == "linked-layer.png"
    assert external_object.filetype == "png"
    assert external_object.unique_id == "5a96c402-ab9c-1177-97ef-96ca454b82b7"
    assert external_object.is_psd() is False
    assert external_object.warp
    assert external_object.resolution == 144.0
    assert external_object.filesize == 17272
    with external_object.open(full_name("")) as f:
        assert f.read() == linked_layer_png


def test_placed_layer_without_descriptor(linked_layer_png: bytes) -> None:
    """A file from before Photoshop CS3 names the linked file in ``plLd`` alone."""
    psdimage = PSDImage.open(full_name("placedLayer.psd"))
    blocks = psdimage[3].tagged_blocks
    placed = blocks[Tag.PLACED_LAYER2].data
    del blocks[Tag.SMART_OBJECT_LAYER_DATA1], blocks[Tag.PLACED_LAYER2]
    blocks[Tag.PLACED_LAYER1] = TaggedBlock(key=Tag.PLACED_LAYER1, data=placed)
    with io.BytesIO() as f:
        psdimage.save(f)
        f.seek(0)
        layer = PSDImage.open(f)[3]
    assert isinstance(layer, SmartObjectLayer)
    smart_object = layer.smart_object
    assert smart_object.unique_id == "5a96c404-ab9c-1177-97ef-96ca454b82b7"
    assert smart_object.kind == "data"
    assert smart_object.filename == "linked-layer.png"
    assert smart_object.data == linked_layer_png


def test_smart_object_without_any_block_has_no_id() -> None:
    psdimage = PSDImage.open(full_name("placedLayer.psd"))
    blocks = psdimage[3].tagged_blocks
    del blocks[Tag.SMART_OBJECT_LAYER_DATA1], blocks[Tag.PLACED_LAYER2]
    smart_object = SmartObject(psdimage[3])
    with pytest.raises(ValueError, match="config not found"):
        smart_object.unique_id
    with pytest.raises(ValueError, match="data not found"):
        smart_object.data


# ---------------------------------------------------------------------------
# Security tests — GHSA-2rmg-vrx8-9j2f
# ---------------------------------------------------------------------------


def _make_data_smart_object(
    embedded_filename: str,
    payload: bytes = b"pwned",
    filetype: bytes = b"    ",
) -> SmartObject:
    """Build a SmartObject whose _data mimics a DATA-kind LinkedLayer."""
    data_mock = MagicMock()
    data_mock.kind = LinkedLayerType.DATA
    data_mock.filename = embedded_filename
    data_mock.data = payload
    data_mock.filetype = filetype

    config_mock = MagicMock()
    config_mock.data = {b"Idnt": MagicMock(value="test-uuid\x00")}

    so = object.__new__(SmartObject)
    so._data = data_mock
    so.low_level = config_mock
    so._placed_layer = None
    return so


def _make_external_smart_object(
    full_path: str,
    rel_path: str,
    embedded_filename: str = "linked.png",
    filetype: bytes = b"    ",
) -> SmartObject:
    """Build a SmartObject whose _data mimics an EXTERNAL-kind LinkedLayer."""
    linked_file = {
        b"fullPath": MagicMock(value=full_path),
        b"relPath": MagicMock(value=rel_path),
    }
    data_mock = MagicMock()
    data_mock.kind = LinkedLayerType.EXTERNAL
    data_mock.filename = embedded_filename
    data_mock.linked_file = linked_file
    data_mock.filetype = filetype

    config_mock = MagicMock()
    config_mock.data = {b"Idnt": MagicMock(value="test-uuid\x00")}

    so = object.__new__(SmartObject)
    so._data = data_mock
    so.low_level = config_mock
    so._placed_layer = None
    return so


def _photoshop_url(path: Path) -> str:
    """Spell *path* as Photoshop does in ``fullPath`` on this platform."""
    url = path.resolve().as_posix().lstrip("/")
    if sys.platform == "darwin":
        for volume in Path("/Volumes").iterdir():
            if volume.is_symlink() and volume.resolve() == Path("/"):
                return f"file:///{volume.name}/{url}"
        pytest.skip("the startup volume has no name in /Volumes")
    return f"file:///{url}"


@pytest.mark.parametrize(
    "url, expected",
    [
        ("file:///Users/a.png", "/Volumes/Users/a.png"),
        ("/Users/a.png", "/Users/a.png"),
    ],
)
def test_only_a_url_names_a_volume(
    monkeypatch: pytest.MonkeyPatch, url: str, expected: str
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(os.path, "exists", lambda path: True)
    assert smart_object._local_path(url) == expected


def test_alias_smart_object_raises_value_error() -> None:
    so = _make_external_smart_object("/x/a.png", "a.png")
    assert so._data is not None
    so._data.kind = LinkedLayerType.ALIAS
    assert so.kind == "alias"
    with pytest.raises(ValueError, match="Alias"), so.open():
        pass
    with pytest.raises(ValueError, match="Alias"):
        _ = so.data


class TestSaveSecurity:
    """SmartObject.save() must not write outside the target directory."""

    def test_safe_basename_writes_inside_directory(self, tmp_path: Path) -> None:
        so = _make_data_smart_object("photo.png", b"data")
        so.save(directory=str(tmp_path))
        assert (tmp_path / "photo.png").read_bytes() == b"data"

    def test_traversal_basename_is_stripped(self, tmp_path: Path) -> None:
        """../../escape.bin should write as escape.bin inside out_dir, not escape."""
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        so = _make_data_smart_object("../../escape.bin", b"data")
        so.save(directory=str(out_dir))
        assert (out_dir / "escape.bin").read_bytes() == b"data"
        # nothing escaped to the parent directories within tmp_path
        assert not (tmp_path / "escape.bin").exists()

    def test_absolute_embedded_path_is_stripped(self, tmp_path: Path) -> None:
        """An absolute embedded path is reduced to its basename inside out_dir."""
        # Keep sentinel and output dir both inside tmp_path to avoid parallel
        # test interference when writing to shared parent directories.
        source_dir = tmp_path / "source"
        source_dir.mkdir()
        sentinel = source_dir / "sentinel.bin"
        sentinel.write_bytes(b"original")
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        so = _make_data_smart_object(str(sentinel), b"data")
        so.save(directory=str(out_dir))
        # basename of sentinel is written inside out_dir
        assert (out_dir / "sentinel.bin").read_bytes() == b"data"
        # the original file is untouched
        assert sentinel.read_bytes() == b"original"

    def test_empty_basename_raises(self, tmp_path: Path) -> None:
        """A name that has no basename (e.g. trailing slash) must raise."""
        so = _make_data_smart_object("../../", b"data")
        with pytest.raises(ValueError, match="no safe basename"):
            so.save(directory=str(tmp_path))

    def test_explicit_filename_bypasses_sanitization(self, tmp_path: Path) -> None:
        """When caller provides explicit filename, it is used as-is."""
        dest = tmp_path / "explicit.bin"
        so = _make_data_smart_object("../../evil.bin", b"data")
        so.save(filename=str(dest))
        assert dest.read_bytes() == b"data"

    def test_default_directory_is_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        so = _make_data_smart_object("output.bin", b"data")
        so.save()
        assert (tmp_path / "output.bin").read_bytes() == b"data"

    def test_dot_basename_raises_value_error(self, tmp_path: Path) -> None:
        """filename='.' must raise ValueError, not IsADirectoryError."""
        so = _make_data_smart_object(".", b"data")
        with pytest.raises(ValueError, match="no safe basename"):
            so.save(directory=str(tmp_path))

    def test_external_save_malicious_fullpath_with_external_dir_raises(
        self, tmp_path: Path
    ) -> None:
        """Malicious fullPath outside external_dir must not be read."""
        system_file = (
            "/etc/hosts"
            if sys.platform != "win32"
            else "C:\\Windows\\System32\\drivers\\etc\\hosts"
        )
        if not Path(system_file).exists():
            pytest.skip(f"{system_file} not available on this system")
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        so = _make_external_smart_object(system_file, "benign.png", "benign.png")
        # fullPath escapes external_dir so it is ignored; relPath "benign.png"
        # does not exist inside out_dir → FileNotFoundError
        with pytest.raises(FileNotFoundError):
            so.save(directory=str(out_dir), external_dir=str(out_dir))
        assert list(out_dir.iterdir()) == []

    def test_external_save_with_matching_external_dir_succeeds(
        self, tmp_path: Path
    ) -> None:
        """External save works when source is inside external_dir."""
        source_dir = tmp_path / "sources"
        source_dir.mkdir()
        (source_dir / "asset.png").write_bytes(b"asset-bytes")
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        so = _make_external_smart_object(
            str(source_dir / "asset.png"), "asset.png", "asset.png"
        )
        so.save(directory=str(out_dir), external_dir=str(source_dir))
        assert (out_dir / "asset.png").read_bytes() == b"asset-bytes"


class TestOpenSecurity:
    """SmartObject.open() external kind must not read outside external_dir."""

    def test_relative_path_inside_external_dir(self, tmp_path: Path) -> None:
        target = tmp_path / "asset.png"
        target.write_bytes(b"asset")
        so = _make_external_smart_object("", "asset.png")
        with so.open(external_dir=str(tmp_path)) as f:
            assert f.read() == b"asset"

    def test_relpath_traversal_raises(self, tmp_path: Path) -> None:
        so = _make_external_smart_object("", "../../etc/passwd")
        with pytest.raises(ValueError, match="escapes external_dir"):
            with so.open(external_dir=str(tmp_path)) as f:
                f.read()

    def test_fullpath_outside_external_dir_falls_back_to_relpath(
        self, tmp_path: Path
    ) -> None:
        """A fullPath outside external_dir is ignored; relPath inside is used."""
        target = tmp_path / "asset.png"
        target.write_bytes(b"asset")
        so = _make_external_smart_object("/etc/passwd", "asset.png")
        with so.open(external_dir=str(tmp_path)) as f:
            assert f.read() == b"asset"


# ---------------------------------------------------------------------------
# Security tests — GHSA-r6c8-3pw3-m54g
# ---------------------------------------------------------------------------


class TestExternalReadConfinement:
    """External reads are confined to the CWD unless a boundary is given.

    Regression tests for GHSA-r6c8-3pw3-m54g: a crafted PSD must not be able to
    read arbitrary files via an absolute ``fullPath`` when no ``external_dir``
    is supplied.
    """

    def test_data_ignores_malicious_absolute_fullpath(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """.data must not disclose an absolute fullPath outside the CWD."""
        secret = tmp_path / "secret.txt"
        secret.write_bytes(b"TOP-SECRET")
        workdir = tmp_path / "work"
        workdir.mkdir()
        monkeypatch.chdir(workdir)
        so = _make_external_smart_object(str(secret), "missing.png")
        with pytest.raises(FileNotFoundError):
            _ = so.data

    def test_open_default_confines_to_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """open() with no external_dir must not read a fullPath outside the CWD."""
        secret = tmp_path / "secret.txt"
        secret.write_bytes(b"TOP-SECRET")
        workdir = tmp_path / "work"
        workdir.mkdir()
        monkeypatch.chdir(workdir)
        so = _make_external_smart_object(str(secret), "missing.png")
        with pytest.raises(FileNotFoundError), so.open() as f:
            f.read()

    def test_open_default_honours_fullpath_inside_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A fullPath that resolves inside the CWD is still read."""
        workdir = tmp_path / "work"
        workdir.mkdir()
        target = workdir / "asset.png"
        target.write_bytes(b"asset")
        monkeypatch.chdir(workdir)
        so = _make_external_smart_object(str(target), "missing.png")
        with so.open() as f:
            assert f.read() == b"asset"

    @pytest.mark.parametrize("name", ["asset.png", "50%25 \u00e9t\u00e9.png"])
    def test_photoshop_fullpath_inside_external_dir_is_read(
        self, tmp_path: Path, name: str
    ) -> None:
        """A relPath counts from the PSD's folder, so it misses a subfolder."""
        assets = tmp_path / "assets"
        assets.mkdir()
        (assets / name).write_bytes(b"asset")
        so = _make_external_smart_object(
            _photoshop_url(assets / name) + "\x00", f"assets/{name}\x00"
        )
        with so.open(external_dir=assets) as f:
            assert f.read() == b"asset"

    def test_photoshop_fullpath_outside_external_dir_is_ignored(
        self, tmp_path: Path
    ) -> None:
        secret = tmp_path / "secret.txt"
        secret.write_bytes(b"TOP-SECRET")
        workdir = tmp_path / "work"
        workdir.mkdir()
        so = _make_external_smart_object(_photoshop_url(secret), "missing.png")
        with pytest.raises(FileNotFoundError), so.open(external_dir=workdir):
            pass

    def test_trust_full_path_reads_photoshop_fullpath(self, tmp_path: Path) -> None:
        target = tmp_path / "asset.png"
        target.write_bytes(b"asset")
        so = _make_external_smart_object(_photoshop_url(target), "missing.png")
        with so.open(trust_full_path=True) as f:
            assert f.read() == b"asset"

    def test_open_default_falls_back_to_relpath_inside_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A fullPath outside CWD is ignored; relPath inside CWD is used."""
        workdir = tmp_path / "work"
        workdir.mkdir()
        (workdir / "asset.png").write_bytes(b"asset")
        monkeypatch.chdir(workdir)
        so = _make_external_smart_object("/etc/passwd", "asset.png")
        with so.open() as f:
            assert f.read() == b"asset"

    def test_open_default_relpath_traversal_raises(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A relPath escaping the CWD raises even without external_dir.

        The escape is detected by ``os.path.commonpath`` before any filesystem
        access, so this is platform independent: the ``..`` segments are
        resolved (``/`` is a separator on Windows too) to a path above the CWD
        and no file is ever opened.
        """
        workdir = tmp_path / "work"
        workdir.mkdir()
        monkeypatch.chdir(workdir)
        so = _make_external_smart_object("", "../../outside.txt")
        with pytest.raises(ValueError, match="escapes external_dir"):
            with so.open() as f:
                f.read()

    def test_trust_full_path_restores_verbatim_read(self, tmp_path: Path) -> None:
        """trust_full_path=True reads the absolute fullPath verbatim."""
        secret = tmp_path / "secret.txt"
        secret.write_bytes(b"TOP-SECRET")
        so = _make_external_smart_object(str(secret), "missing.png")
        with so.open(trust_full_path=True) as f:
            assert f.read() == b"TOP-SECRET"

    def test_trust_full_path_with_external_dir_raises(self, tmp_path: Path) -> None:
        """Combining external_dir with trust_full_path is rejected."""
        so = _make_external_smart_object("/etc/passwd", "asset.png")
        with pytest.raises(ValueError, match="cannot be combined"):
            with so.open(external_dir=str(tmp_path), trust_full_path=True) as f:
                f.read()

    def test_trust_full_path_uses_relpath_verbatim(self, tmp_path: Path) -> None:
        """Under trust mode, a missing fullPath falls back to relPath verbatim."""
        target = tmp_path / "asset.png"
        target.write_bytes(b"asset")
        # Empty fullPath forces the relPath fallback; the absolute relPath is
        # read verbatim because confinement is disabled.
        so = _make_external_smart_object("", str(target))
        with so.open(trust_full_path=True) as f:
            assert f.read() == b"asset"

    @windows_only
    @pytest.mark.parametrize(
        "path",
        [
            r"\\attacker\share\x.png",
            "//attacker/share/x.png",
            r"\/attacker\share\x.png",
            "\\\x00\\attacker\\share\\x.png",
            r"\\?\UNC\attacker\share\x.png",
            r"\\.\pipe\x",
            r"\??\UNC\attacker\share\x.png",
            r"\.\??\UNC\attacker\share\x.png",
            "/x/../??/UNC/attacker/share/x.png",
            "file:////attacker/share/x.png",
        ],
    )
    @pytest.mark.parametrize("field", ["full_path", "rel_path"])
    def test_unc_path_is_never_looked_up(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        field: str,
        path: str,
    ) -> None:
        # A path that starts with this drive letter cannot name a server.
        drive = os.path.splitdrive(os.path.realpath(tmp_path))[0]
        remote: list[str] = []
        for name in ("realpath", "exists"):
            original = getattr(os.path, name)

            def spy(p, *args, _name=name, _original=original, **kwargs):
                value = str(p)
                named = "attacker" in value or "pipe" in value
                if named and not value.startswith(drive):
                    remote.append(value)
                    # Keep a regression from reaching the network.
                    return value if _name == "realpath" else False
                return _original(p, *args, **kwargs)

            monkeypatch.setattr(os.path, name, spy)

        paths = {"full_path": "", "rel_path": "", field: path}
        so = _make_external_smart_object(paths["full_path"], paths["rel_path"])
        with pytest.raises((ValueError, OSError)):
            with so.open(external_dir=tmp_path):
                pass
        assert not remote

    @windows_only
    def test_unc_fullpath_falls_back_to_relpath(self, tmp_path: Path) -> None:
        (tmp_path / "asset.png").write_bytes(b"linked")
        so = _make_external_smart_object(r"\\attacker\share\x.png", "asset.png")
        with so.open(external_dir=tmp_path) as f:
            assert f.read() == b"linked"

    @windows_only
    @pytest.mark.parametrize("external_dir", [r"\\server\share", r"\\server\share\dir"])
    @pytest.mark.parametrize("field", ["full_path", "rel_path"])
    def test_unc_path_under_unc_external_dir_is_read(
        self, monkeypatch: pytest.MonkeyPatch, external_dir: str, field: str
    ) -> None:
        target = external_dir + r"\x.png"
        # No server exists, so stand in for every filesystem call.
        monkeypatch.setattr(os.path, "realpath", lambda p, **kwargs: str(p))
        monkeypatch.setattr(os.path, "exists", lambda p: True)
        monkeypatch.setattr(
            smart_object,
            "open",
            lambda p, mode: io.BytesIO(p.encode()),
            raising=False,
        )
        paths = {"full_path": "", "rel_path": "", field: target}
        so = _make_external_smart_object(paths["full_path"], paths["rel_path"])
        with so.open(external_dir=external_dir) as f:
            assert f.read().decode() == target

    @windows_only
    @pytest.mark.parametrize("field", ["full_path", "rel_path"])
    @pytest.mark.parametrize(
        "path",
        [
            r"..\secret.txt",
            r"sub\..\..\secret.txt",
            r"\\server\share\dir\..\secret.txt",
        ],
    )
    def test_path_leaving_unc_external_dir_is_not_read(
        self, monkeypatch: pytest.MonkeyPatch, path: str, field: str
    ) -> None:
        opened: list[str] = []
        # No server exists, so stand in for every filesystem call. Leaving the
        # path unnormalised in realpath() is the harder case for the check.
        monkeypatch.setattr(os.path, "realpath", lambda p, **kwargs: str(p))
        monkeypatch.setattr(os.path, "exists", lambda p: True)

        def fake_open(p: str, mode: str) -> io.BytesIO:
            opened.append(p)
            return io.BytesIO()

        monkeypatch.setattr(smart_object, "open", fake_open, raising=False)
        paths = {"full_path": "", "rel_path": "", field: path}
        so = _make_external_smart_object(paths["full_path"], paths["rel_path"])
        with pytest.raises(ValueError):
            with so.open(external_dir=r"\\server\share\dir"):
                pass
        assert not opened

    def test_sibling_with_common_prefix_is_outside(self, tmp_path: Path) -> None:
        (tmp_path / "ab").mkdir()
        (tmp_path / "ab" / "x.png").write_bytes(b"sibling")
        (tmp_path / "a").mkdir()
        so = _make_external_smart_object("", "../ab/x.png")
        with pytest.raises(ValueError, match="escapes"):
            with so.open(external_dir=tmp_path / "a"):
                pass

    @pytest.mark.skipif(
        sys.platform == "win32", reason="symlink creation needs privileges on Windows"
    )
    def test_symlink_escape_via_relpath_raises(self, tmp_path: Path) -> None:
        """A relPath symlink inside safe_dir pointing outside is rejected."""
        safe_dir = tmp_path / "safe"
        safe_dir.mkdir()
        outside = tmp_path / "outside.txt"
        outside.write_bytes(b"SECRET")
        (safe_dir / "link.txt").symlink_to(outside)
        so = _make_external_smart_object("", "link.txt")
        with pytest.raises(ValueError, match="escapes external_dir"):
            with so.open(external_dir=str(safe_dir)) as f:
                f.read()

    @pytest.mark.skipif(
        sys.platform == "win32", reason="symlink creation needs privileges on Windows"
    )
    def test_symlink_escape_via_fullpath_falls_back(self, tmp_path: Path) -> None:
        """A fullPath symlink whose target escapes safe_dir is ignored."""
        safe_dir = tmp_path / "safe"
        safe_dir.mkdir()
        outside = tmp_path / "outside.txt"
        outside.write_bytes(b"SECRET")
        link = safe_dir / "link.txt"
        link.symlink_to(outside)
        (safe_dir / "asset.png").write_bytes(b"asset")
        so = _make_external_smart_object(str(link), "asset.png")
        with so.open(external_dir=str(safe_dir)) as f:
            # symlink target escapes safe_dir → ignored, relPath used instead
            assert f.read() == b"asset"

    def test_save_default_confines_to_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """save() with no external_dir must not copy a fullPath outside the CWD."""
        secret = tmp_path / "secret.txt"
        secret.write_bytes(b"TOP-SECRET")
        workdir = tmp_path / "work"
        workdir.mkdir()
        out_dir = workdir / "out"
        out_dir.mkdir()
        monkeypatch.chdir(workdir)
        so = _make_external_smart_object(str(secret), "missing.png", "missing.png")
        with pytest.raises(FileNotFoundError):
            so.save(directory=str(out_dir))
        assert list(out_dir.iterdir()) == []

    def test_save_trust_full_path_reads_verbatim(self, tmp_path: Path) -> None:
        """save(trust_full_path=True) copies from the verbatim fullPath source."""
        source_dir = tmp_path / "source"
        source_dir.mkdir()
        (source_dir / "asset.png").write_bytes(b"asset-bytes")
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        so = _make_external_smart_object(
            str(source_dir / "asset.png"), "asset.png", "asset.png"
        )
        so.save(directory=str(out_dir), trust_full_path=True)
        assert (out_dir / "asset.png").read_bytes() == b"asset-bytes"

    def test_save_trust_full_path_with_external_dir_raises(
        self, tmp_path: Path
    ) -> None:
        """save() rejects external_dir combined with trust_full_path.

        The guard raises before any path is dereferenced, so the paths here are
        inert placeholders and the behaviour is platform independent.
        """
        so = _make_external_smart_object("full-path", "asset.png", "asset.png")
        with pytest.raises(ValueError, match="cannot be combined"):
            so.save(
                directory=str(tmp_path),
                external_dir=str(tmp_path),
                trust_full_path=True,
            )


# ---------------------------------------------------------------------------
# filetype / detected_filetype / is_psd tests — Issue #599
# ---------------------------------------------------------------------------


class TestFiletypeBlank:
    """filetype returns None for blank stored field; detected_filetype falls back."""

    def test_filetype_returns_none_when_blank(self) -> None:
        so = _make_data_smart_object("foo.pdf", b"%PDF-1.5 rest", filetype=b"    ")
        assert so.filetype is None

    def test_filetype_returns_none_when_all_nul(self) -> None:
        # b"\x00\x00\x00\x00" is the LinkedLayer dataclass default and must
        # be treated as blank, not returned as a string of NUL characters.
        so = _make_data_smart_object(
            "foo.pdf", b"%PDF-1.5 rest", filetype=b"\x00\x00\x00\x00"
        )
        assert so.filetype is None

    def test_detected_falls_back_when_filetype_all_nul(self) -> None:
        so = _make_data_smart_object(
            "foo.pdf", b"%PDF-1.5 rest", filetype=b"\x00\x00\x00\x00"
        )
        assert so.detected_filetype == "pdf"

    def test_filetype_returns_value_when_present(self) -> None:
        so = _make_data_smart_object("foo.png", b"\x89PNG\r\n\x1a\n", filetype=b"PNG ")
        assert so.filetype == "png"

    # --- detected_filetype: stored value wins ---

    def test_detected_uses_stored_filetype_when_present(self) -> None:
        so = _make_data_smart_object("foo.pdf", b"\x89PNG\r\n\x1a\n", filetype=b"PNG ")
        # stored type is "png" even though filename says .pdf
        assert so.detected_filetype == "png"

    # --- detected_filetype: filename extension fallback ---

    def test_detected_falls_back_to_extension(self) -> None:
        so = _make_data_smart_object(
            "document.pdf", b"not-a-real-pdf", filetype=b"    "
        )
        assert so.detected_filetype == "pdf"

    def test_detected_extension_strips_null_bytes(self) -> None:
        so = _make_data_smart_object("image.png\x00", b"garbage", filetype=b"    ")
        assert so.detected_filetype == "png"

    def test_detected_trailing_dot_falls_through_to_magic(self) -> None:
        # "foo." yields ext="." which strips to "" — must not return ""
        so = _make_data_smart_object("foo.", b"%PDF-1.5 body", filetype=b"    ")
        assert so.detected_filetype == "pdf"

    def test_detected_psd_extension_returns_psd_not_8bps(self) -> None:
        # extension path returns the extension string; magic path returns the code.
        # Documented: detected_filetype is raw-code-oriented (stored value) but
        # extension-as-is for the filename fallback.
        so = _make_data_smart_object("file.psd", b"\x00\x01\x02\x03", filetype=b"    ")
        assert so.detected_filetype == "psd"

    # --- detected_filetype: magic bytes fallback ---

    def test_detected_magic_pdf(self) -> None:
        so = _make_data_smart_object("unknown", b"%PDF-1.5 body", filetype=b"    ")
        assert so.detected_filetype == "pdf"

    def test_detected_magic_png(self) -> None:
        so = _make_data_smart_object(
            "unknown", b"\x89PNG\r\n\x1a\ndata", filetype=b"    "
        )
        assert so.detected_filetype == "png"

    def test_detected_magic_jpeg(self) -> None:
        so = _make_data_smart_object(
            "unknown", b"\xff\xd8\xff\xe0data", filetype=b"    "
        )
        assert so.detected_filetype == "jpg"

    def test_detected_magic_gif(self) -> None:
        so = _make_data_smart_object("unknown", b"GIF89a data", filetype=b"    ")
        assert so.detected_filetype == "gif"

    def test_detected_magic_tiff_le(self) -> None:
        so = _make_data_smart_object("unknown", b"II*\x00data", filetype=b"    ")
        assert so.detected_filetype == "tiff"

    def test_detected_magic_tiff_be(self) -> None:
        so = _make_data_smart_object("unknown", b"MM\x00*data", filetype=b"    ")
        assert so.detected_filetype == "tiff"

    def test_detected_magic_webp(self) -> None:
        so = _make_data_smart_object(
            "unknown", b"RIFFxxxxWEBPVP8 data", filetype=b"    "
        )
        assert so.detected_filetype == "webp"

    def test_detected_magic_zip(self) -> None:
        so = _make_data_smart_object("unknown", b"PK\x03\x04data", filetype=b"    ")
        assert so.detected_filetype == "zip"

    def test_detected_magic_bmp(self) -> None:
        so = _make_data_smart_object("unknown", b"BMdata", filetype=b"    ")
        assert so.detected_filetype == "bmp"

    def test_detected_magic_psd_version1(self) -> None:
        so = _make_data_smart_object("unknown", b"8BPS\x00\x01rest", filetype=b"    ")
        assert so.detected_filetype == "8bps"

    def test_detected_magic_psb_version2(self) -> None:
        so = _make_data_smart_object("unknown", b"8BPS\x00\x02rest", filetype=b"    ")
        assert so.detected_filetype == "8bpb"

    def test_detected_returns_none_when_all_fallbacks_fail(self) -> None:
        so = _make_data_smart_object("unknown", b"\x00\x01\x02\x03", filetype=b"    ")
        assert so.detected_filetype is None

    # --- non-SVG XML must not be misdetected ---

    def test_xml_not_detected_as_svg(self) -> None:
        so = _make_data_smart_object(
            "data.xml", b"<?xml version='1.0'?><root/>", filetype=b"    "
        )
        # extension fallback kicks in first: "xml", not "svg"
        assert so.detected_filetype == "xml"

    def test_generic_xml_magic_no_extension_returns_none(self) -> None:
        # No extension, and magic bytes don't match anything in the table
        so = _make_data_smart_object(
            "unknown", b"<?xml version='1.0'?><root/>", filetype=b"    "
        )
        assert so.detected_filetype is None

    # --- is_psd ---

    def test_is_psd_true_via_stored_filetype(self) -> None:
        so = _make_data_smart_object("f.psd", b"8BPS\x00\x01rest", filetype=b"8BPS")
        assert so.is_psd() is True

    def test_is_psd_true_via_stored_filetype_psb(self) -> None:
        so = _make_data_smart_object("f.psb", b"8BPS\x00\x02rest", filetype=b"8BPB")
        assert so.is_psd() is True

    def test_is_psd_true_via_magic_when_filetype_blank(self) -> None:
        so = _make_data_smart_object("f.psd", b"8BPS\x00\x01rest", filetype=b"    ")
        assert so.is_psd() is True

    def test_is_psd_false_for_pdf_named_psd(self) -> None:
        # Extension is intentionally NOT used by is_psd()
        so = _make_data_smart_object("trick.psd", b"%PDF-1.5", filetype=b"    ")
        assert so.is_psd() is False

    def test_is_psd_false_for_png(self) -> None:
        so = _make_data_smart_object(
            "f.png", b"\x89PNG\r\n\x1a\ndata", filetype=b"    "
        )
        assert so.is_psd() is False

    # --- external kind: no filesystem access in detected_filetype ---

    def test_detected_external_uses_extension_not_magic(self, tmp_path: Path) -> None:
        so = _make_external_smart_object(
            "", "asset.png", embedded_filename="asset.pdf", filetype=b"    "
        )
        # Extension from embedded_filename wins; magic bytes NOT read from disk
        assert so.detected_filetype == "pdf"

    def test_detected_external_no_filesystem_read(self, tmp_path: Path) -> None:
        """detected_filetype for external kind must not touch the filesystem."""
        sentinel = tmp_path / "asset.png"
        sentinel.write_bytes(b"\x89PNG\r\n\x1a\ndata")
        so = _make_external_smart_object(
            str(sentinel), "asset.png", embedded_filename="no-ext", filetype=b"    "
        )
        # No extension, no filesystem read → None
        assert so.detected_filetype is None

    # --- __repr__ shows both raw and detected ---

    def test_repr_shows_type_none_and_detected(self) -> None:
        so = _make_data_smart_object("foo.pdf", b"%PDF-1.5", filetype=b"    ")
        r = repr(so)
        assert "type=None" in r
        assert "detected='pdf'" in r

    def test_repr_shows_stored_type_when_present(self) -> None:
        so = _make_data_smart_object("foo.png", b"\x89PNG\r\n\x1a\n", filetype=b"PNG ")
        r = repr(so)
        assert "type='png'" in r
        assert "detected='png'" in r


def _document_with_embedded_payload(payload: bytes) -> bytes:
    """A minimal v1 document whose lnk2 block is dominated by *payload*.

    The layer section is empty and the document-level tagged blocks hold one
    embedded smart object, mirroring how Photoshop files place them.
    """
    entry = LinkedLayer(kind=LinkedLayerType.DATA, version=4, data=payload)
    body = LinkedLayers([entry]).tobytes()  # type: ignore[list-item]
    block = b"8BIM" + Tag.LINKED_LAYER2.value + struct.pack(">I", len(body)) + body
    header = b"8BPS" + struct.pack(">H", 1) + b"\0" * 6
    header += struct.pack(">HIIHH", 3, 4, 4, 8, 3)
    section = struct.pack(">I", 0) + block
    layers = struct.pack(">I", len(section)) + section
    image = struct.pack(">H", 0) + b"\x80" * 48
    return header + struct.pack(">I", 0) * 2 + layers + image


def test_open_of_a_dominant_embedded_payload_holds_one_copy(tmp_path: Path) -> None:
    """Opening a document dominated by one embedded payload.

    The payload must not be materialized more than once (#899).
    """
    payload = os.urandom(6 * 1024 * 1024)
    document = _document_with_embedded_payload(payload)
    path = tmp_path / "forged.psd"
    path.write_bytes(document)

    tracemalloc.start()
    try:
        with open(path, "rb") as f:
            psd = PSDImage.open(f)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    # The retained copy plus slack: a second full-size buffer fails this.
    ceiling = len(payload) + max(2 * 1024 * 1024, len(payload) // 8)
    assert peak <= ceiling

    blocks = psd.tagged_blocks
    assert blocks is not None
    entries = blocks.get_data(Tag.LINKED_LAYER2)
    assert entries is not None
    assert [entry.data for entry in entries] == [payload]

    buffer = io.BytesIO()
    psd.save(buffer)
    assert buffer.getvalue() == document


def test_smart_object_resolution_is_the_document_ppi() -> None:
    psd = PSDImage.open(full_name("placedLayer.psd"))
    ppi = psd.image_resources.get_data(1005).horizontal / 65536
    layer = next(layer for layer in psd.descendants() if layer.kind == "smartobject")
    assert isinstance(layer, SmartObjectLayer)

    assert ppi == 144.0
    assert layer.smart_object.resolution == ppi


def test_repr_without_linked_data() -> None:
    layer = MagicMock()
    layer.tagged_blocks.get_data.return_value = None
    assert repr(SmartObject(layer)) == "SmartObject(data not found)"


def test_repr_with_non_ascii_filetype(embedded_object: SmartObject) -> None:
    assert embedded_object._data is not None
    embedded_object._data.filetype = b"\xffpng"
    r = repr(embedded_object)
    assert "type=b'\\xffpng'" in r
    assert "detected=b'\\xffpng'" in r
