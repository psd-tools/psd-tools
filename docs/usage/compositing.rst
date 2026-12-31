Compositing
===========

:py:meth:`PSDImage.composite() <psd_tools.PSDImage.composite>` and
:py:meth:`Layer.composite() <psd_tools.api.layers.Layer.composite>` render
layers, masks, clipping layers and effects into a :py:class:`PIL.Image.Image`::

    image = psd.composite()
    layer_image = layer.composite()

Rendering is bounded by an allocation budget; see :doc:`/untrusted`.

Preview or render
-----------------

``PSDImage.composite()`` returns the document's stored preview when it has one
and the document has not been edited. Passing ``ignore_preview``, ``force``,
``layer_filter``, ``viewport``, or a ``color`` or ``alpha`` other than the
default renders the layers instead::

    image = psd.composite(ignore_preview=True)

``force=True`` also draws vector shapes instead of reading the pixels Photoshop
stored with the layer.

Choosing what is drawn
----------------------

``layer_filter`` takes a layer and returns whether to draw it. The default is
:py:meth:`~psd_tools.api.layers.Layer.is_visible`::

    image = psd.composite(
        layer_filter=lambda layer: layer.is_visible() and layer.kind != 'type')

``viewport`` is an ``(x1, y1, x2, y2)`` box in document coordinates. It defaults
to the canvas for a document and to the layer's bounding box for a layer::

    image = psd.composite(viewport=(0, 0, 100, 100))

A layer's effects can paint outside its bounding box. Pass
``include_effects=True`` to :py:meth:`Layer.composite()
<psd_tools.api.layers.Layer.composite>` to size the result by
:py:attr:`~psd_tools.api.layers.Layer.effects_bbox`. It cannot be combined with
``viewport``.

Backdrop
--------

``color`` and ``alpha`` set what the layers are drawn over, in the range 0 to 1.
``color`` is a scalar, one value per channel, or a full array::

    image = psd.composite(color=(1.0, 0.0, 0.0), alpha=1.0)

The default is a white, fully transparent backdrop for a document.

Blend modes
-----------

All blend modes are implemented except Dissolve, which draws as Normal.

Layer effects
-------------

Effects are drawn when the layer has them enabled.

.. list-table::
    :header-rows: 1

    * - Effect
      - Rendering
    * - Stroke
      - Drawn
    * - Drop shadow
      - Solid colour; the blur approximates Photoshop's, and contour and noise
        are not applied
    * - Outer glow
      - Solid colour only; gradient glows, contour and noise are not drawn
    * - Color overlay, gradient overlay, pattern overlay
      - Drawn
    * - Inner shadow, inner glow, satin, bevel and emboss
      - Not drawn

Adjustment layers
-----------------

Brightness/contrast, levels, curves, exposure, hue/saturation, black and white,
invert, channel mixer, selective color, posterize, threshold and color lookup are
applied. Other adjustment layers are skipped. Black and white approximates its tint
and leaves CMYK and grayscale unchanged. Channel mixer and selective color leave
grayscale unchanged. Selective color approximates which colors a CMYK pixel belongs
to. Color lookup draws from the profile stored with the layer.

Dithering
---------

Photoshop's dither option, on gradients and on color lookup, is not drawn. Photoshop
adds a small noise to hide banding, so a render can differ from the stored preview by
a level or so at single pixels. The ``dither`` setting is still read and written.

Type layers draw the pixels Photoshop stored with them; text is not rendered.

Optional dependencies
---------------------

The ``composite`` extra supplies ``aggdraw``, which draws vector strokes, and
``scipy``, which draws gradients, drop shadows and outer glows. Without them, a stored preview and
pixel layers still render, and a feature that needs a missing package raises
``ImportError`` with the install command::

    pip install 'psd-tools[composite]'

Color modes
-----------

- Duotone and LAB blending is approximated, and warns when used.
- CMYK and LAB images are converted to sRGB through the embedded ICC profile
  by default. Pass ``apply_icc=False`` to
  :py:meth:`~psd_tools.PSDImage.composite` or
  :py:meth:`~psd_tools.PSDImage.topil` to keep the document's own colour space.
  A CMYK document without an embedded profile stays in CMYK, which PNG cannot
  store; save it as TIFF or JPEG instead.
- Multichannel documents come back as a single-channel image, because PIL has
  no multichannel mode and only the first spot channel survives the conversion.
  Use :py:func:`psd_tools.composite.composite` to get every channel as a NumPy
  array.
- Photoshop discards the layer records when it opens a multichannel document
  and displays the merged image data, so compositing a multichannel document
  that has layers does not reproduce what Photoshop shows for the same file.
  Use :py:meth:`~psd_tools.PSDImage.topil` for the merged data.

See :doc:`/architecture` for how the viewport and artboards clip the result.
