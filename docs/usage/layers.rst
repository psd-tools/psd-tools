Working with layers
===================

There are various layer kinds in Photoshop.

The most basic layer type is :py:class:`~psd_tools.api.layers.PixelLayer`::

    print(layer.name)
    layer.kind == 'pixel'

Some of the layer attributes are editable, such as a layer name::

    layer.name = 'Updated layer 1'

psd_tools experimentally supports the creation of a new PixelLayer from a PIL object,
the PIL image will be converted to the color mode of the PSD File given in parameter::

    psdimage.create_pixel_layer(pil_image, name="Layer name")

To construct a layered PSD file from scratch::

    psdimage = PSDImage.new(mode='RGB', size=(640, 480), depth=8)
    group = psdimage.create_group(name="Group 1")
    layer = group.create_pixel_layer(pil_image, name="Layer 1", top=0, left=0, opacity=255)
    psdimage.save('new_image.psd')

A PIL image carries 8 bits per channel, so a pixel layer in a 16- or 32-bit document
keeps more precision only when created from an array::

    psdimage.create_pixel_layer_from_array(array, name="Deep layer")

See the function documentation for further parameter explanations.

:py:class:`~psd_tools.api.layers.Group` has internal layers::

    for layer in group:
        print(layer)

    first_layer = group[0]

Create a new group object.::

    group = psdimage.create_group(name="Group name")
    layer = group.create_pixel_layer(pil_image, name="Layer in group")

:py:class:`~psd_tools.api.layers.ShapeLayer` draws a vector shape, and the
shape information is stored in `vector_mask` and `origination` property.
Other layers can also have shape information as a mask::

    print(layer.vector_mask)
    for shape in layer.origination:
        print(shape)

:py:class:`~psd_tools.api.layers.TypeLayer` holds text, and
:py:class:`~psd_tools.api.layers.SmartObjectLayer` embeds or links an external
file; see :doc:`type-and-smart-objects`. Check ``layer.kind`` first::

    if layer.kind == 'type':
        print(layer.text)
    elif layer.kind == 'smartobject':
        print(layer.smart_object.filename)

:py:class:`~psd_tools.api.adjustments.SolidColorFill`,
:py:class:`~psd_tools.api.adjustments.PatternFill`, and
:py:class:`~psd_tools.api.adjustments.GradientFill` are fill layers that
paint the entire region if there is no associated mask. Sub-classes of
:py:class:`~psd_tools.api.layers.AdjustmentLayer` represents layer
adjustment applied to the composed image. See :ref:`adjustment-layers`.

Settings of an adjustment or fill layer are read-only unless the class documents a
setter, as :py:class:`~psd_tools.api.adjustments.Vibrance`,
:py:class:`~psd_tools.api.adjustments.Exposure`,
:py:class:`~psd_tools.api.adjustments.BlackAndWhite`,
:py:class:`~psd_tools.api.adjustments.BrightnessContrast`,
:py:class:`~psd_tools.api.adjustments.ColorBalance`,
:py:class:`~psd_tools.api.adjustments.PhotoFilter`,
:py:class:`~psd_tools.api.adjustments.GradientMap`,
:py:class:`~psd_tools.api.adjustments.Posterize`,
:py:class:`~psd_tools.api.adjustments.Threshold`,
:py:class:`~psd_tools.api.adjustments.Curves`,
:py:class:`~psd_tools.api.adjustments.Levels`,
:py:class:`~psd_tools.api.adjustments.HueSaturation`,
:py:class:`~psd_tools.api.adjustments.ChannelMixer`,
:py:class:`~psd_tools.api.adjustments.SelectiveColor`,
:py:class:`~psd_tools.api.adjustments.SolidColorFill`,
:py:class:`~psd_tools.api.adjustments.PatternFill`,
:py:class:`~psd_tools.api.adjustments.GradientFill` (``gradient``, ``angle``,
``gradient_kind`` and ``interpolation_method``) and
:py:class:`~psd_tools.api.adjustments.ColorLookup` (``dither`` only) do. A setter marks
the stored preview stale, so ``save()`` regenerates it, except on an adjustment the compositor cannot draw, where
the stored preview is kept; editing ``dither`` keeps it too, as it is not drawn. A value outside the range Photoshop accepts is
clamped to it with a ``UserWarning``, except a ``PatternFill`` scale and a ``PatternFill``
or ``GradientFill`` angle, which are stored as given.

:py:attr:`~psd_tools.PSDImage.artboards` lists the top-level
:py:class:`~psd_tools.api.layers.Artboard` layers. The document composite and
preview span the whole canvas; composite one artboard on its own with
:py:meth:`Artboard.composite() <psd_tools.api.layers.Artboard.composite>`, and
read its stored background with
:py:attr:`~psd_tools.api.layers.Artboard.background`::

    for artboard in psdimage.artboards:
        image = artboard.composite()
        print(artboard.name, artboard.bbox, artboard.background.kind)

See :doc:`/architecture` for how artboards clip the viewport when compositing.
