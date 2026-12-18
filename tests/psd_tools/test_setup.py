import importlib.util
import sys
import types
from pathlib import Path
from typing import Any

import pytest

SETUP_PY = Path(__file__).resolve().parents[2] / "setup.py"


class _FakeCCompilerError(Exception):
    pass


class _FakeExecError(Exception):
    pass


class _FakePlatformError(Exception):
    pass


def _load_setup_module(
    monkeypatch: pytest.MonkeyPatch,
    *,
    run_error: Exception | None = None,
    build_error: Exception | None = None,
    outputs: list[str] | None = None,
    output_mapping: dict[str, str] | None = None,
) -> tuple[types.ModuleType, dict[str, Any]]:
    state: dict[str, Any] = {"copied": []}

    class _FakeExtension:
        def __init__(self, name: str, sources: list[str], **kwargs: Any) -> None:
            self.name = name
            self.sources = sources
            self.kwargs = kwargs

    class _FakeBuildExt:
        def __init__(self) -> None:
            self.extensions: list[Any] = []
            self.equivalents: dict[str, tuple[str, str]] = {}

        def run(self) -> None:
            if run_error is not None:
                raise run_error

        def build_extension(self, ext: Any) -> None:
            if build_error is not None:
                raise build_error

        def get_finalized_command(self, name: str) -> Any:
            return name

        def _get_inplace_equivalent(self, build_py: Any, ext: Any) -> tuple[str, str]:
            return self.equivalents[ext.name]

        def copy_extensions_to_source(self) -> None:
            state["copied"] = [ext.name for ext in self.extensions]

        def get_outputs(self) -> list[str]:
            return list(outputs or [])

        def get_output_mapping(self) -> dict[str, str]:
            return dict(output_mapping or {})

    cython_pkg = types.ModuleType("Cython")
    cython_build = types.ModuleType("Cython.Build")
    cython_build.cythonize = lambda exts: exts  # type: ignore[attr-defined]
    cython_pkg.Build = cython_build  # type: ignore[attr-defined]

    setuptools_pkg = types.ModuleType("setuptools")
    setuptools_pkg.Extension = _FakeExtension  # type: ignore[attr-defined]
    setuptools_pkg.setup = lambda **kwargs: kwargs  # type: ignore[attr-defined]
    setuptools_cmd = types.ModuleType("setuptools.command")
    setuptools_build_ext = types.ModuleType("setuptools.command.build_ext")
    setuptools_build_ext.build_ext = _FakeBuildExt  # type: ignore[attr-defined]
    setuptools_errors = types.ModuleType("setuptools.errors")
    setuptools_errors.CCompilerError = _FakeCCompilerError  # type: ignore[attr-defined]
    setuptools_errors.ExecError = _FakeExecError  # type: ignore[attr-defined]
    setuptools_errors.PlatformError = _FakePlatformError  # type: ignore[attr-defined]

    for mod_name, mod in (
        ("Cython", cython_pkg),
        ("Cython.Build", cython_build),
        ("setuptools", setuptools_pkg),
        ("setuptools.command", setuptools_cmd),
        ("setuptools.command.build_ext", setuptools_build_ext),
        ("setuptools.errors", setuptools_errors),
    ):
        monkeypatch.setitem(sys.modules, mod_name, mod)

    spec = importlib.util.spec_from_file_location("_psd_tools_setup_test", SETUP_PY)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, state


def test_build_extension_warns_without_cibuildwheel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CIBUILDWHEEL", raising=False)
    module, _ = _load_setup_module(
        monkeypatch, build_error=_FakePlatformError("no C compiler")
    )

    cmd = module.OptionalBuildExt()
    ext = module.extensions[0]
    with pytest.warns(UserWarning, match="pure-Python RLE"):
        cmd.build_extension(ext)


def test_build_extension_fails_strictly_under_cibuildwheel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CIBUILDWHEEL", "1")
    module, _ = _load_setup_module(
        monkeypatch, build_error=_FakeCCompilerError("broken toolchain")
    )

    cmd = module.OptionalBuildExt()
    ext = module.extensions[0]
    with pytest.raises(_FakeCCompilerError, match="broken toolchain"):
        cmd.build_extension(ext)


def test_run_tolerates_compiler_error_outside_cibuildwheel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CIBUILDWHEEL", "0")
    module, _ = _load_setup_module(
        monkeypatch, run_error=_FakeExecError("missing cl.exe")
    )

    cmd = module.OptionalBuildExt()
    with pytest.warns(UserWarning, match="pure-Python RLE"):
        cmd.run()


def test_copy_and_outputs_skip_unbuilt_extensions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    built = tmp_path / "built.pyd"
    built.write_bytes(b"ok")
    missing = tmp_path / "missing.pyd"

    module, state = _load_setup_module(
        monkeypatch,
        outputs=[str(built), str(missing)],
        output_mapping={"dest_built": str(built), "dest_missing": str(missing)},
    )
    cmd = module.OptionalBuildExt()
    ext_built = types.SimpleNamespace(name="built")
    ext_missing = types.SimpleNamespace(name="missing")
    cmd.extensions = [ext_built, ext_missing]
    cmd.equivalents = {
        "built": (str(tmp_path / "in_built.pyd"), str(built)),
        "missing": (str(tmp_path / "in_missing.pyd"), str(missing)),
    }

    cmd.copy_extensions_to_source()
    assert state["copied"] == ["built"]
    assert cmd.extensions == [ext_built, ext_missing]
    assert cmd.get_outputs() == [str(built)]
    assert cmd.get_output_mapping() == {"dest_built": str(built)}
