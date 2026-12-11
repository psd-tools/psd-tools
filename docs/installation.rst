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
it. ``scipy`` is needed for gradients, stroke effects, and some adjustments,
including brightness/contrast and hue/saturation.

Without them, the stored preview and pixel layers still render. A feature that
needs a missing package raises ``ImportError`` with this install command. See
:doc:`usage/compositing`.

Installing from source
----------------------

See :doc:`contributing` to set up a development environment.
