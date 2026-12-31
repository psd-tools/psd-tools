"""Smart object module."""

import contextlib
import io
import logging
import ntpath
import os
import re
import sys
from collections.abc import Iterator
from typing import IO

from psd_tools.api._deprecation import deprecated_alias
from psd_tools.api._descriptor import get_scalar
from psd_tools.api.protocols import LayerProtocol
from psd_tools.constants import Tag

logger = logging.getLogger(__name__)

# (prefix_bytes, filetype_string) — ordered so longer/more-specific prefixes
# come first (8BPS+version before bare 8BPS would collide; PSD/PSB checked
# as 6-byte prefixes including the version field).
_MAGIC_TABLE: tuple[tuple[bytes, str], ...] = (
    (b"8BPS\x00\x01", "8bps"),  # PSD  (version 1)
    (b"8BPS\x00\x02", "8bpb"),  # PSB  (version 2)
    (b"%PDF-", "pdf"),
    (b"\x89PNG", "png"),
    (b"\xff\xd8\xff", "jpg"),
    (b"GIF8", "gif"),
    (b"II*\x00", "tiff"),  # TIFF little-endian
    (b"MM\x00*", "tiff"),  # TIFF big-endian
    (b"PK\x03\x04", "zip"),  # ZIP / ZIP-based AI
    (b"BM", "bmp"),
)
_MAGIC_PREFIX_LEN = max(len(p) for p, _ in _MAGIC_TABLE)


def _detect_filetype_from_magic(data: bytes) -> str | None:
    """Return a filetype string inferred from *data* magic bytes, or ``None``."""
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    prefix = data[:_MAGIC_PREFIX_LEN]
    for magic, result in _MAGIC_TABLE:
        if prefix[: len(magic)] == magic:
            return result
    return None


def _is_inside(parent: str, child: str) -> bool:
    """Return True if child is inside parent (or equal to it)."""
    parent = os.path.normcase(parent)
    child = os.path.normcase(child)
    # Not commonpath: it can raise for a parent that is a UNC share root.
    return child == parent or child.startswith(os.path.join(parent, ""))


def _is_unc_or_device(path: str) -> bool:
    r"""Return True if *path* is a UNC or device path on Windows.

    Looking such a path up can contact the server it names, so this judges the
    string alone. Normalising first matters: ``\.\??\`` collapses to ``\??\``.
    """
    if os.name != "nt":
        return False
    return ntpath.normpath(path).startswith(("\\\\", "\\??\\"))


def _local_path(url: str) -> str:
    """Return the path on this machine that a stored ``fullPath`` names.

    Photoshop writes a ``file:///`` URL that starts with the drive on Windows
    and with the volume name on macOS, and percent-encodes nothing.
    """
    path = url.replace("\x00", "")
    if not path.startswith("file://"):
        return path
    path = path.removeprefix("file://")
    if os.name == "nt" and re.match(r"/[A-Za-z]:/", path):
        return path[1:]
    if sys.platform == "darwin" and os.path.exists("/Volumes" + path):
        return "/Volumes" + path
    return path


class SmartObject:
    """
    Smart object that represents embedded or external file.

    Smart objects are attached to
    :py:class:`~psd_tools.api.layers.SmartObjectLayer`.
    """

    _config = deprecated_alias("_config", "low_level")

    def __init__(self, layer: LayerProtocol):
        #: The placed-layer descriptor, or None.
        self.low_level = None
        for key in (Tag.SMART_OBJECT_LAYER_DATA1, Tag.SMART_OBJECT_LAYER_DATA2):
            self.low_level = layer.tagged_blocks.get_data(key)
            if self.low_level is not None:
                break

        self._placed_layer = None
        for key in (Tag.PLACED_LAYER1, Tag.PLACED_LAYER2):
            self._placed_layer = layer.tagged_blocks.get_data(key)
            if self._placed_layer is not None:
                break

        self._data = None
        unique_id = self._read_unique_id()
        if unique_id is not None and layer._psd.tagged_blocks is not None:
            for key in (
                Tag.LINKED_LAYER1,
                Tag.LINKED_LAYER2,
                Tag.LINKED_LAYER3,
                Tag.LINKED_LAYER_EXTERNAL,
            ):
                data = layer._psd.tagged_blocks.get_data(key)
                if data is not None:
                    for item in data:
                        if item.uuid == unique_id:
                            self._data = item
                            break
                    if self._data:
                        break

    @property
    def kind(self) -> str:
        """Kind of the link, 'data', 'alias', or 'external'."""
        if self._data is None:
            raise ValueError("Smart object data not found")
        return self._data.kind.name.lower()

    @property
    def filename(self) -> str:
        """Original file name of the object."""
        if self._data is None:
            raise ValueError("Smart object data not found")
        return self._data.filename.strip("\x00")

    @contextlib.contextmanager
    def open(
        self,
        external_dir: str | os.PathLike | None = None,
        *,
        trust_full_path: bool = False,
    ) -> Iterator[IO[bytes]]:
        """
        Open the smart object as binary IO.

        For external smart objects the linked file is read from disk. By default
        the read is confined to a directory: ``external_dir`` when given,
        otherwise the current working directory. A ``fullPath`` stored in the PSD
        is honoured only when it resolves inside that directory; otherwise it is
        ignored and ``relPath`` (resolved inside the directory) is tried instead.
        A ``relPath`` that escapes the directory raises :py:exc:`ValueError`. On
        Windows, a UNC or device path stored in the PSD is never looked up unless
        it is spelled as a path under the directory's resolved location. This
        default prevents a crafted PSD from reading arbitrary files via an
        absolute ``fullPath``. Note that the confinement directory itself is
        trusted: a ``relPath`` resolving to a file *inside* it is still read, so
        point ``external_dir`` at a location that holds only linked assets when
        processing untrusted files.

        :param external_dir: Directory to resolve and confine external paths
            against. Defaults to the current working directory. Strongly
            recommended to set explicitly when processing untrusted PSD files.
        :param trust_full_path: When ``True``, disable confinement entirely and
            trust ``fullPath``/``relPath`` from the PSD verbatim (the historical
            behaviour). Only use this for fully trusted files. Cannot be combined
            with ``external_dir``.
        :raises ValueError: If ``trust_full_path`` is combined with
            ``external_dir``, a ``relPath`` escapes the confinement directory, or
            the link is an alias.

        Example::

            with layer.smart_object.open() as f:
                data = f.read()
        """
        if self._data is None:
            raise ValueError("Smart object data not found")
        if trust_full_path and external_dir is not None:
            raise ValueError(
                "external_dir cannot be combined with trust_full_path=True; "
                "trust_full_path disables path confinement entirely"
            )
        if self.kind == "data":
            with io.BytesIO(self._data.data) as f:
                yield f
        elif self.kind == "external":
            # safe_dir is the confinement boundary; None means confinement is
            # disabled (trust_full_path=True) and paths are used verbatim.
            safe_dir = (
                None
                if trust_full_path
                else os.path.realpath(
                    external_dir if external_dir is not None else os.getcwd()
                )
            )
            linked_file = self._data.linked_file
            filepath = _local_path(get_scalar(linked_file, b"fullPath", str, ""))
            # A UNC or device path is looked up only if it is spelled inside
            # safe_dir, which keeps the server one the caller chose.
            if safe_dir is not None and _is_unc_or_device(filepath):
                filepath = os.path.normpath(filepath)
                if not _is_inside(safe_dir, filepath):
                    filepath = ""
            if safe_dir is not None and filepath:
                resolved = os.path.realpath(filepath)
                if _is_inside(safe_dir, resolved):
                    # Open the validated, symlink-resolved path rather than the
                    # raw value, matching the relPath branch below.
                    filepath = resolved
                else:
                    # fullPath escapes safe_dir — fall through to relPath
                    filepath = ""
            if not filepath or not os.path.exists(filepath):
                relpath = get_scalar(linked_file, b"relPath", str, "")
                relpath = relpath.replace("\x00", "")
                if not relpath:
                    raise ValueError("External smart object has no readable path")
                if safe_dir is not None:
                    filepath = os.path.join(safe_dir, relpath)
                    escapes = (
                        f"External smart object path escapes external_dir: {relpath!r}"
                    )
                    # A UNC or device path is judged as a string first, as
                    # realpath() would already contact the server.
                    if _is_unc_or_device(filepath):
                        filepath = os.path.normpath(filepath)
                        if not _is_inside(safe_dir, filepath):
                            raise ValueError(escapes)
                    filepath = os.path.realpath(filepath)
                    if not _is_inside(safe_dir, filepath):
                        raise ValueError(escapes)
                else:
                    filepath = relpath
                if not os.path.exists(filepath):
                    raise FileNotFoundError(f"Smart object file not found: {filepath}")
            with open(filepath, "rb") as f:
                yield f
        else:
            raise ValueError("Alias smart objects are not supported")

    @property
    def data(self) -> bytes:
        """Embedded file content as bytes.

        For ``kind == 'data'`` this returns the bytes stored in the PSD without
        any filesystem access.  For ``kind == 'external'`` this calls
        :py:meth:`open` with default confinement, so the read is restricted to
        the current working directory and an absolute ``fullPath`` pointing
        outside it is ignored.  Use :py:meth:`open` with an explicit
        ``external_dir`` to read linked files from a known location, or
        ``open(trust_full_path=True)`` to restore the historical unconfined
        behaviour for fully trusted files.
        """
        if self._data is None:
            raise ValueError("Smart object data not found")
        if self.kind == "data":
            return self._data.data
        else:
            with self.open() as f:
                return f.read()

    def _read_unique_id(self) -> str | None:
        if self.low_level is not None:
            value = get_scalar(self.low_level.data, b"Idnt", str, None)
        elif self._placed_layer is not None:
            # A file from before Photoshop CS3 has no descriptor.
            value = self._placed_layer.uuid.decode("macroman")
        else:
            value = None
        return None if value is None else value.strip("\x00")

    @property
    def unique_id(self) -> str:
        """UUID of the object."""
        unique_id = self._read_unique_id()
        if unique_id is None:
            if self.low_level is None:
                raise ValueError("Smart object config not found")
            raise ValueError("Smart object identifier not found")
        return unique_id

    @property
    def filesize(self) -> int:
        """File size of the object."""
        if self._data is None:
            raise ValueError("Smart object data not found")
        if self.kind == "data":
            return len(self._data.data)
        return self._data.filesize

    @property
    def filetype(self) -> str | None:
        """4-byte file-type code stored in the PSD, lowercased and stripped.

        Returns ``None`` when the field is absent or blank (e.g. some
        Adobe Illustrator smart objects store four spaces instead of a real
        type code).  Use :py:attr:`detected_filetype` for a best-effort
        guess that falls back to the filename extension and magic bytes.
        """
        if self._data is None:
            raise ValueError("Smart object data not found")
        raw = self._data.filetype.strip(b" \x00").lower().decode("ascii")
        return raw if raw else None

    @property
    def detected_filetype(self) -> str | None:
        """Best-effort file type, falling back when :py:attr:`filetype` is ``None``.

        Resolution order:

        1. :py:attr:`filetype` — the value stored in the PSD.
        2. Extension taken from :py:attr:`filename` (lower-cased, dot stripped).
        3. Magic-byte sniffing of the first few embedded bytes
           (only for ``kind == 'data'``; external objects are not read from
           disk to keep this property side-effect-free).

        .. warning::
            Steps 2 and 3 are heuristic.  Do not use the result for
            security-sensitive decisions (e.g. deciding whether to execute
            content or trust a type boundary).
        """
        ft = self.filetype
        if ft is not None:
            return ft

        # Extension from the embedded filename (safe: no filesystem access)
        clean = self._data.filename.replace("\x00", "").strip() if self._data else ""
        _, ext = os.path.splitext(clean)
        suffix = ext.lstrip(".").lower()
        if suffix:
            return suffix

        # Magic bytes — only for embedded (data-kind) objects
        if self._data is not None and self.kind == "data":
            raw_data = self._data.data
            if raw_data:
                return _detect_filetype_from_magic(raw_data)

        return None

    def is_psd(self) -> bool:
        """Return True if the file is embedded PSD/PSB.

        Checks the stored :py:attr:`filetype` first; if that is ``None``
        (blank field), falls back to inspecting the first four magic bytes of
        the embedded data.  The filename extension is intentionally *not* used
        as a fallback to avoid misclassifying non-PSD files named ``*.psd``.
        """
        ft = self.filetype
        if ft in ("8bpb", "8bps"):
            return True
        if self._data is not None and self.kind == "data":
            raw_data = self._data.data
            if raw_data and len(raw_data) >= 4:
                return raw_data[:4] == b"8BPS"
        return False

    @property
    def warp(self) -> object | None:
        """Warp parameters."""
        if self.low_level is None:
            raise ValueError("Smart object config not found")
        return self.low_level.data.get(b"warp")

    @property
    def resolution(self) -> float | None:
        """Resolution in pixels per inch, or `None` if the file does not record one."""
        if self.low_level is None:
            raise ValueError("Smart object config not found")
        return get_scalar(self.low_level.data, b"Rslt", float, None)

    @property
    def transform_box(
        self,
    ) -> tuple[float, float, float, float, float, float, float, float] | None:
        """
        A tuple representing the coordinates of the smart objects's transformed box. This box is the result of one or more transformations such as scaling, rotation, translation, or skewing to the original bounding box of the smart object.

        The format of the tuple is as follows:
        (x1, y1, x2, y2, x3, y3, x4, y4)

        Where 1 is top left corner, 2 is top right, 3 is bottom right and 4 is bottom left.
        """
        if self._placed_layer and hasattr(self._placed_layer, "transform"):
            return self._placed_layer.transform
        else:
            return None

    def save(
        self,
        filename: str | os.PathLike | None = None,
        directory: str | os.PathLike | None = None,
        external_dir: str | os.PathLike | None = None,
        *,
        trust_full_path: bool = False,
    ) -> None:
        """
        Save the smart object to a file.

        :param filename: Explicit destination path. When provided it is used
            as-is and ``directory`` is ignored.
        :param directory: Output directory used when ``filename`` is ``None``.
            Defaults to the current working directory. The embedded basename is
            written inside this directory; path-traversal sequences in the
            embedded name are stripped automatically.
        :param external_dir: Passed to :py:meth:`open` when the smart object
            kind is ``'external'``. Constrains which paths on disk may be read.
            Strongly recommended when processing untrusted PSD files.
        :param trust_full_path: Passed to :py:meth:`open` when the smart object
            kind is ``'external'``. When ``True``, disable read confinement and
            trust the PSD paths verbatim. Cannot be combined with
            ``external_dir``.
        :raises ValueError: If the embedded name contains no safe basename,
            resolves outside ``directory``, ``trust_full_path`` is combined with
            ``external_dir``, or (for external kind) the source path escapes
            ``external_dir``.
        """
        if trust_full_path and external_dir is not None:
            raise ValueError(
                "external_dir cannot be combined with trust_full_path=True; "
                "trust_full_path disables path confinement entirely"
            )
        if filename is None:
            basename = os.path.basename(self.filename)
            if not basename or basename == ".":
                raise ValueError(
                    f"Embedded smart object filename has no safe basename: {self.filename!r}"
                )
            outdir = os.path.realpath(
                directory if directory is not None else os.getcwd()
            )
            resolved = os.path.realpath(os.path.join(outdir, basename))
            if not _is_inside(outdir, resolved):
                raise ValueError(
                    f"Embedded filename resolves outside target directory: {self.filename!r}"
                )
            filename = resolved
        if self.kind == "external":
            with self.open(
                external_dir=external_dir, trust_full_path=trust_full_path
            ) as f:
                content = f.read()
        else:
            content = self.data
        with open(filename, "wb") as f:
            f.write(content)

    def __repr__(self) -> str:
        if self._data is None:
            return "SmartObject(data not found)"
        try:
            filetype, detected = self.filetype, self.detected_filetype
        except UnicodeDecodeError:
            # repr() must not raise: show the undecodable code as bytes.
            filetype = detected = self._data.filetype
        return f"SmartObject({self.filename!r} kind={self.kind!r} type={filetype!r} detected={detected!r} size={self.filesize})"
