psd-tools
==========

`psd-tools` is a Python package for working with Adobe Photoshop PSD files
as described in specification_.

.. _specification: https://www.adobe.com/devnet-apps/photoshop/fileformatashtml/
.. _psd-tools: https://github.com/psd-tools/psd-tools

Getting started
---------------

Install with ``pip install psd-tools``; see :doc:`installation` for the optional
rendering extras.

.. code-block:: python

    from psd_tools import PSDImage

    psd = PSDImage.open('example.psd')
    psd.composite().save('example.png')

    for layer in psd:
        print(layer)
        image = layer.composite()

Check out the :doc:`usage` documentation for more examples, and
:doc:`features` for what each layer kind supports.

.. toctree::
    :caption: User guide
    :maxdepth: 1

    installation
    usage
    features
    untrusted

.. toctree::
    :caption: High-level API
    :maxdepth: 1

    reference/psd_tools
    reference/psd_tools.api
    reference/psd_tools.api.adjustments
    reference/psd_tools.api.effects
    reference/psd_tools.api.layers
    reference/psd_tools.api.mask
    reference/psd_tools.api.paint
    reference/psd_tools.api.protocols
    reference/psd_tools.api.shape
    reference/psd_tools.api.smart_object
    reference/psd_tools.api.typesetting

.. toctree::
    :caption: Low-level PSD API
    :maxdepth: 1

    reference/psd_tools.psd
    reference/psd_tools.psd.adjustments
    reference/psd_tools.psd.base
    reference/psd_tools.psd.color_mode_data
    reference/psd_tools.psd.descriptor
    reference/psd_tools.psd.engine_data
    reference/psd_tools.psd.effects_layer
    reference/psd_tools.psd.filter_effects
    reference/psd_tools.psd.header
    reference/psd_tools.psd.image_data
    reference/psd_tools.psd.image_resources
    reference/psd_tools.psd.layer_and_mask
    reference/psd_tools.psd.linked_layer
    reference/psd_tools.psd.patterns
    reference/psd_tools.psd.tagged_blocks
    reference/psd_tools.psd.vector

.. toctree::
    :caption: Utilities
    :maxdepth: 1

    reference/psd_tools.color_convert
    reference/psd_tools.composite
    reference/psd_tools.compression
    reference/psd_tools.constants
    reference/psd_tools.terminology

.. toctree::
    :caption: Project
    :maxdepth: 1

    changelog
    upgrading
    architecture
    contributing

Indices and tables
------------------

* :ref:`genindex`
* :ref:`modindex`
* :ref:`search`
