Installation
============

psd-tools requires Python 3.11 or later. Install it with ``pip``::

    pip install psd-tools

Reading, editing and saving PSD files, and compositing pixel layers, work with
this alone.

Rendering extras
----------------

The ``composite`` extra installs ``aggdraw`` and ``scipy``::

    pip install 'psd-tools[composite]'

``aggdraw`` draws vector strokes; filled shapes and pattern fills do not need
it. ``scipy`` is needed for gradients (those of a stroke included), drop shadows, outer glows, and some
adjustments, including brightness/contrast and hue/saturation.

Without them, the stored preview and pixel layers still render. A feature that
needs a missing package raises ``ImportError`` with this install command. See
:doc:`usage/compositing`.

Installing from source
----------------------

A C compiler is optional. If the Cython RLE extension cannot be built, the
install succeeds with a warning that ``pip`` shows only under ``pip install -v``,
and uses the slower pure-Python codec. To see which one loaded::

    python -c "import psd_tools.compression as c; print(c.rle_impl.__name__)"

This prints ``psd_tools.compression._rle`` for the extension and
``psd_tools.compression.rle`` for the fallback.

See :doc:`contributing` to set up a development environment.
