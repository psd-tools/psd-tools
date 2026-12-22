#!/usr/bin/env python
"""Build script for the Cython extension."""

import os
import sys
import sysconfig
import warnings

from Cython.Build import cythonize
from setuptools import Extension, setup
from setuptools.command.build_ext import build_ext
from setuptools.errors import BaseError, CCompilerError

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


class OptionalBuildExt(build_ext):
    """Build the Cython extension when possible, but allow a pure-Python install."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._failed_extensions = set()

    def build_extension(self, ext):
        """Build one extension, tolerating compiler failures outside wheel releases."""
        try:
            super().build_extension(ext)
        except (BaseError, CCompilerError, OSError) as error:
            if os.environ.get("CIBUILDWHEEL"):
                raise
            self._failed_extensions.add(ext.name)
            self._remove_extension_outputs(ext)
            warnings.warn(
                f"Could not build {ext.name}: {error}. "
                "Falling back to the pure-Python implementation.",
                stacklevel=2,
            )

    def _remove_extension_outputs(self, ext):
        """Remove stale build and in-place outputs after a failed rebuild."""
        inplace = self.inplace
        try:
            for value in (False, True):
                self.inplace = value
                path = self.get_ext_fullpath(ext.name)
                if os.path.isfile(path):
                    os.remove(path)
        finally:
            self.inplace = inplace

    def copy_extensions_to_source(self, ext_dir=None, ext_list=None):
        """Copy only extensions that were built successfully during editable installs."""
        if ext_list is None:
            extensions = self.extensions
            self.extensions = [
                ext for ext in extensions if ext.name not in self._failed_extensions
            ]
            try:
                super().copy_extensions_to_source()
            finally:
                self.extensions = extensions
        else:
            built = [ext for ext in ext_list if ext.name not in self._failed_extensions]
            super().copy_extensions_to_source(ext_dir, built)


setup(ext_modules=cythonize(extensions), cmdclass={"build_ext": OptionalBuildExt})
