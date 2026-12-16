Low-level structures
====================

The high-level API wraps the structures in :py:mod:`psd_tools.psd`, which mirror
the binary layout of the file. Reach for them when the high-level API does not
expose a field.

.. note::

    The structures are read-only by design. Mutating them under the high-level
    API is outside the contract. After an edit the API cannot see,
    :py:meth:`~psd_tools.PSDImage.mark_updated` marks the stored preview stale so
    that it is rendered again. It does not refresh wrappers that already read the
    record, such as a smart object or typesetting, so fetch those again or reopen
    the file. See :doc:`/architecture`.

Reaching the structures
-----------------------

The document's low-level structure is ``psdimage.low_level``, a
:py:class:`~psd_tools.psd.PSD` whose sections are attributes::

    psd = PSDImage.open('example.psd')
    record = psd.low_level
    print(record.header.version, record.header.width, record.header.depth)

The sections that carry metadata have public accessors::

    psd.image_resources         # document-level resources
    psd.tagged_blocks           # document-level tagged blocks, or None
    layer.tagged_blocks         # tagged blocks of one layer
    layer.low_level             # the layer's LayerRecord
    layer.mask.low_level        # MaskData; likewise vector_mask, stroke,
                                # effects and smart_object

A :py:class:`~psd_tools.psd.PSD` can also be read and written without
building the layer tree::

    from psd_tools.psd import PSD

    with open('example.psd', 'rb') as f:
        record = PSD.read(f)
    with open('copy.psd', 'wb') as f:
        record.write(f)

Tagged blocks
-------------

Layer and document metadata live in tagged blocks keyed by
:py:class:`~psd_tools.constants.Tag`. A mapping holds them, and ``get_data()``
returns the parsed value, or ``None`` when the block is absent::

    from psd_tools.constants import Tag

    if Tag.TYPE_TOOL_OBJECT_SETTING in layer.tagged_blocks:
        setting = layer.tagged_blocks.get_data(Tag.TYPE_TOOL_OBJECT_SETTING)
        print(setting.transform, setting.warp)

Image resources
---------------

Image resources are keyed by :py:class:`~psd_tools.constants.Resource`, and
read the same way::

    from psd_tools.constants import Resource

    info = psd.image_resources.get_data(Resource.RESOLUTION_INFO)

Descriptors
-----------

Many blocks hold a :py:class:`~psd_tools.psd.descriptor.Descriptor`, a
dictionary keyed by 4-byte identifiers. Keys are ``bytes``, or the matching
member of :py:class:`~psd_tools.terminology.Key`::

    setting = layer.tagged_blocks.get_data(Tag.TYPE_TOOL_OBJECT_SETTING)
    print(setting.text_data[b'Txt '])

    for key in setting.text_data:
        print(key, setting.text_data[key])

Pretty-printing a descriptor in IPython is the quickest way to see what a file
holds.

Unknown data
------------

Tagged blocks and fields the library does not recognise are kept as bytes and
written back unchanged, so opening and saving a file does not drop them::

    psd.save('copy.psd')
