psd\_tools\.api
===============

.. automodule:: psd_tools.api

This module provides the high-level API for working with PSD files. It wraps
the low-level :py:mod:`psd_tools.psd` structures with convenient Pythonic
interfaces.

The document class is :py:class:`psd_tools.PSDImage`. For layer types, see
:doc:`psd_tools.api.layers`.

.. autofunction:: psd_tools.api.pil_io.post_process

.. autofunction:: psd_tools.api.utils.denormalize_color
