#!/usr/bin/env python
"""Build script for the Cython extension."""

import os
import sys
import sysconfig
import warnings

from Cython.Build import cythonize
from setuptools import Extension, setup
from setuptools.command.build_ext import build_ext
from setuptools.errors import CCompilerError, ExecError, PlatformError

_BUILD_ERRORS = (CCompilerError, ExecError, PlatformError, ValueError)


def _require_extensions() -> bool:
    """Return True when failing to compile Cython extensions must be a hard error."""
    return os.environ.get("CIBUILDWHEEL", "").lower() not in ("", "0", "false")


class OptionalBuildExt(build_ext):
    """Allow development installs to fall back to the pure-Python RLE codec.

    When compiling an extension fails outside of ``cibuildwheel``, warn and
    continue so contributors without a C compiler can still install and test
    the package. Release builds under ``cibuildwheel`` keep failures fatal.
    """

    def run(self) -> None:
        """Build extensions, tolerating compiler failures outside release builds."""
        try:
            super().run()
        except _BUILD_ERRORS as exc:
            if _require_extensions():
                raise
            warnings.warn(
                f"Failed to build Cython extensions ({exc}); "
                "falling back to the pure-Python RLE implementation.",
                stacklevel=2,
            )

    def build_extension(self, ext: Extension) -> None:
        """Build a single extension, warning instead of failing outside release builds."""
        try:
            super().build_extension(ext)
        except _BUILD_ERRORS as exc:
            if _require_extensions():
                raise
            warnings.warn(
                f"Failed to build extension {ext.name!r} ({exc}); "
                "falling back to the pure-Python RLE implementation.",
                stacklevel=2,
            )

    def copy_extensions_to_source(self) -> None:
        """Copy built extensions into the source tree, skipping any that were not built."""
        build_py = self.get_finalized_command("build_py")
        original_extensions = self.extensions
        self.extensions = [
            ext
            for ext in original_extensions
            if os.path.exists(self._get_inplace_equivalent(build_py, ext)[1])
        ]
        try:
            super().copy_extensions_to_source()
        finally:
            self.extensions = original_extensions

    def get_outputs(self) -> list[str]:
        """Return only extension outputs that were actually built."""
        return [path for path in super().get_outputs() if os.path.exists(path)]

    def get_output_mapping(self) -> dict[str, str]:
        """Return output mappings only for extension files that exist on disk."""
        return {
            dest: src
            for dest, src in super().get_output_mapping().items()
            if os.path.exists(src)
        }


# Free-threaded Python (cp314t) does not support the Limited API / stable ABI.
# Each cp314t version needs its own version-specific wheel.
_py_gil_disabled = sysconfig.get_config_var("Py_GIL_DISABLED")
try:
    is_free_threaded = int(_py_gil_disabled or 0) != 0
except (TypeError, ValueError):
    is_free_threaded = False
# On Windows, the stable-ABI extension links against python3.dll which is absent
# in many embedded Python environments (e.g. Substance Painter). Windows wheels
# are already built per-version, so there is no benefit to the Limited API there.
use_limited_api = (
    sys.version_info >= (3, 13) and not is_free_threaded and sys.platform != "win32"
)

extensions = [
    Extension(
        "psd_tools.compression._rle",
        ["src/psd_tools/compression/_rle.pyx"],
        extra_compile_args=["/d2FH4-"] if sys.platform == "win32" else [],
        define_macros=[("Py_LIMITED_API", 0x030D0000)] if use_limited_api else [],
        py_limited_api=use_limited_api,
    )
]


if __name__ == "__main__":
    setup(
        ext_modules=cythonize(extensions),
        cmdclass={"build_ext": OptionalBuildExt},
    )
