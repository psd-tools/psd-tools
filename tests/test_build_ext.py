import importlib
import runpy
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

setuptools = pytest.importorskip("setuptools")
build_ext = importlib.import_module("setuptools.command.build_ext").build_ext


@pytest.fixture
def optional_build_ext(monkeypatch):
    cython = ModuleType("Cython")
    cython_build = ModuleType("Cython.Build")
    cython_build.cythonize = lambda extensions: extensions
    cython.Build = cython_build
    monkeypatch.setitem(sys.modules, "Cython", cython)
    monkeypatch.setitem(sys.modules, "Cython.Build", cython_build)

    setup_calls = []
    monkeypatch.setattr(
        setuptools, "setup", lambda **kwargs: setup_calls.append(kwargs)
    )
    runpy.run_path(str(Path(__file__).resolve().parents[1] / "setup.py"))
    return setup_calls[0]["cmdclass"]["build_ext"]


def test_failed_extension_is_optional(optional_build_ext, monkeypatch):
    command = object.__new__(optional_build_ext)
    command._failed_extensions = set()
    extension = SimpleNamespace(name="psd_tools.compression._rle")

    def fail(self, ext):
        raise RuntimeError("compiler missing")

    monkeypatch.setattr(build_ext, "build_extension", fail)
    with pytest.warns(UserWarning, match="pure-Python"):
        command.build_extension(extension)
    assert extension.name in command._failed_extensions


def test_cibuildwheel_is_strict(optional_build_ext, monkeypatch):
    command = object.__new__(optional_build_ext)
    command._failed_extensions = set()
    extension = SimpleNamespace(name="psd_tools.compression._rle")
    monkeypatch.setenv("CIBUILDWHEEL", "1")

    def fail(self, ext):
        raise RuntimeError("compiler missing")

    monkeypatch.setattr(build_ext, "build_extension", fail)
    with pytest.raises(RuntimeError, match="compiler missing"):
        command.build_extension(extension)
    assert extension.name not in command._failed_extensions


def test_copy_skips_failed_extensions(optional_build_ext, monkeypatch):
    command = object.__new__(optional_build_ext)
    command._failed_extensions = {"failed"}
    good = SimpleNamespace(name="good")
    failed = SimpleNamespace(name="failed")
    copied = []
    monkeypatch.setattr(
        build_ext,
        "copy_extensions_to_source",
        lambda self, ext_dir, extensions: copied.extend(extensions),
    )

    command.copy_extensions_to_source("build/lib", [good, failed])
    assert copied == [good]


def test_editable_copy_uses_filtered_extensions(optional_build_ext, monkeypatch):
    command = object.__new__(optional_build_ext)
    command._failed_extensions = {"failed"}
    good = SimpleNamespace(name="good")
    failed = SimpleNamespace(name="failed")
    command.extensions = [good, failed]
    copied = []

    def copy(self):
        copied.extend(self.extensions)

    monkeypatch.setattr(build_ext, "copy_extensions_to_source", copy)
    command.copy_extensions_to_source()
    assert copied == [good]
    assert command.extensions == [good, failed]
