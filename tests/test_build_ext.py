import importlib
import runpy
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

setuptools = pytest.importorskip("setuptools")
build_ext = importlib.import_module("setuptools.command.build_ext").build_ext
CompileError = importlib.import_module("setuptools.errors").CompileError
Distribution = setuptools.Distribution
Extension = setuptools.Extension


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


@pytest.mark.parametrize("error", [CompileError, FileNotFoundError])
def test_failed_extension_is_optional(optional_build_ext, monkeypatch, error):
    command = object.__new__(optional_build_ext)
    command._failed_extensions = set()
    monkeypatch.setattr(command, "_remove_extension_outputs", lambda ext: None)
    extension = SimpleNamespace(name="psd_tools.compression._rle")

    def fail(self, ext):
        raise error("compiler missing")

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
        raise CompileError("compiler missing")

    monkeypatch.setattr(build_ext, "build_extension", fail)
    with pytest.raises(CompileError, match="compiler missing"):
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


def test_failed_rebuild_removes_stale_outputs(
    optional_build_ext, monkeypatch, tmp_path
):
    command = object.__new__(optional_build_ext)
    command._failed_extensions = set()
    command.inplace = False
    extension = SimpleNamespace(name="psd_tools.compression._rle")
    build_output = tmp_path / "build" / "_rle.so"
    inplace_output = tmp_path / "src" / "_rle.so"
    build_output.parent.mkdir()
    inplace_output.parent.mkdir()
    build_output.write_bytes(b"stale")
    inplace_output.write_bytes(b"stale")

    def fullpath(self, name):
        return str(inplace_output if self.inplace else build_output)

    def fail(self, ext):
        raise CompileError("compiler missing")

    monkeypatch.setattr(optional_build_ext, "get_ext_fullpath", fullpath)
    monkeypatch.setattr(build_ext, "build_extension", fail)
    with pytest.warns(UserWarning, match="pure-Python"):
        command.build_extension(extension)
    assert not build_output.exists()
    assert not inplace_output.exists()
    assert command.inplace is False


@pytest.fixture
def dispatched_build(optional_build_ext, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "mod.c").write_text("")
    extension = Extension("pkg._mod", ["mod.c"])
    command = optional_build_ext(Distribution({"ext_modules": [extension]}))
    command.build_lib = str(tmp_path / "lib")
    command.build_temp = str(tmp_path / "tmp")
    command.ensure_finalized()

    def fail(self, ext):
        raise CompileError("compiler missing")

    monkeypatch.setattr(build_ext, "build_extension", fail)
    return command


def test_dispatcher_falls_back_on_compile_error(dispatched_build, monkeypatch):
    monkeypatch.delenv("CIBUILDWHEEL", raising=False)
    with pytest.warns(UserWarning, match="pure-Python"):
        dispatched_build.build_extensions()
    assert dispatched_build._failed_extensions == {"pkg._mod"}


def test_dispatcher_fails_release_build_on_compile_error(dispatched_build, monkeypatch):
    monkeypatch.setenv("CIBUILDWHEEL", "1")
    with pytest.raises(CompileError, match="compiler missing"):
        dispatched_build.build_extensions()


def test_unexpected_error_propagates(optional_build_ext, monkeypatch):
    command = object.__new__(optional_build_ext)
    command._failed_extensions = set()
    extension = SimpleNamespace(name="psd_tools.compression._rle")

    def fail(self, ext):
        raise RuntimeError("bug")

    monkeypatch.setattr(build_ext, "build_extension", fail)
    with pytest.raises(RuntimeError, match="bug"):
        command.build_extension(extension)
