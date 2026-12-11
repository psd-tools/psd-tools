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

They are needed for:

- Vector shape and stroke rendering
- Stroke and shadow effects, which ``scipy`` places
- Gradient and pattern fills

Without them, the stored preview and pixel layers still render. A feature that
needs a missing package raises ``ImportError`` with this install command. See
:doc:`usage/compositing`.

32-bit documents
----------------

Pillow's binary wheels bundle LittleCMS2, which converts 32-bit documents, so
``pip install`` needs nothing more. Only a Pillow built from source needs the
library installed first, for example ``apt-get install liblcms2-dev`` or
``brew install little-cms2``.

Installing from source
----------------------

See :doc:`contributing` to set up a development environment.
