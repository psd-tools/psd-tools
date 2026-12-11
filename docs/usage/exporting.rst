Exporting
=========

Exporting data to PIL
---------------------

Export the entire document as :py:class:`PIL.Image.Image`::

    image = psd.composite()
    image.save('exported.png')

Export a single layer including masks and clipping layers::

    image = layer.composite()

Export layer and mask separately without composition::

    image = layer.topil()
    mask = layer.mask.topil()

To composite specific layers, such as layers except for texts, use layer_filter
option::

    image = psd.composite(
        layer_filter=lambda layer: layer.is_visible() and layer.kind != 'type')

.. note::

    Advanced compositing features require optional dependencies. Install with::

        pip install psd-tools[composite]

    These dependencies (``aggdraw``, ``scipy``) are needed for:

    - Vector strokes
    - Gradient and pattern fills
    - Layer effects

    Basic compositing works without them by using cached previews or simple
    pixel-based operations. If a feature requires missing dependencies, an
    ``ImportError`` with installation instructions will be raised.

    Note that most layer effects are not supported. Adjustment layers have
    limited support (BrightnessContrast, Levels, Curves, Exposure, Invert,
    Posterize, Threshold). The compositing result may look different from
    Photoshop.

.. note::

    Color mode caveats when compositing:

    - Duotone and LAB blending is approximated, and warns when used.
    - CMYK and LAB images are converted to sRGB through the embedded ICC
      profile by default. Pass ``apply_icc=False`` to
      :py:meth:`~psd_tools.PSDImage.composite` or
      :py:meth:`~psd_tools.PSDImage.topil` to keep the document's
      own colour space. A CMYK document without an embedded profile stays
      in CMYK, which PNG cannot store; save it as TIFF or JPEG instead.
    - Multichannel documents come back as a single-channel image, because PIL
      has no multichannel mode and only the first spot channel survives the
      conversion. Use :py:func:`psd_tools.composite.composite` to get every
      channel as a NumPy array.
    - Photoshop discards the layer records when it opens a multichannel
      document and displays the merged image data, so compositing a
      multichannel document that has layers does not reproduce what Photoshop
      shows for the same file. Use
      :py:meth:`~psd_tools.PSDImage.topil` for the merged data.

.. _exporting-layers-as-png-files:

Exporting layers as PNG files
-----------------------------

To preview the layers of a document as separate images, composite each layer on
its own. This example writes one PNG per eligible layer, plus ``index.json``
that maps each file to the layer name and its index path, because layer names
are not unique::

    import json
    import os
    import tempfile
    import warnings

    from psd_tools import PSDImage
    from psd_tools.constants import BlendMode, ColorMode

    def exportable(layer):
        return (
            layer.kind == "pixel"
            and layer.is_visible()
            and layer.blend_mode == BlendMode.NORMAL
            and not layer.clipping
            and not layer.has_clip_layers()
        )


    def walk(group, path=()):
        for i, layer in enumerate(group):
            if layer.is_group():
                yield from walk(layer, path + (i,))
            elif exportable(layer):
                yield path + (i,), layer
            elif layer.is_visible():
                warnings.warn(f"skipped layer {layer.name!r} at {list(path + (i,))}")


    def export_layers(psd_path, out_dir):
        psd = PSDImage.open(psd_path)
        if psd.color_mode != ColorMode.RGB or psd.depth != 8:
            raise ValueError("only 8-bit RGB documents are supported")
        if os.path.exists(out_dir):
            raise FileExistsError(out_dir)

        parent = os.path.dirname(os.path.abspath(out_dir))
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            index = []
            for n, (path, layer) in enumerate(walk(psd)):
                filename = f"{n:04d}.png"
                image = layer.composite()
                if image is None:
                    warnings.warn(f"skipped empty layer {layer.name!r} at {list(path)}")
                    continue
                image.save(os.path.join(tmp, filename))
                index.append({"file": filename, "name": layer.name, "path": list(path)})
            with open(os.path.join(tmp, "index.json"), "w") as f:
                json.dump(index, f, indent=2)
            os.rename(tmp, out_dir)

    export_layers('example.psd', 'assets')

Each ``path`` in ``index.json`` addresses the layer as ``psd[i][j]``, the form
the command line takes, so ``psd-tools export example.psd[2][0] layer.png``
renders the same layer. The path only holds for this exact file: inserting or
reordering layers changes it, and the file names carry no meaning across
revisions.

The example is deliberately narrow:

- Only visible, unclipped pixel layers with the Normal blend mode are exported.
  Groups are traversed, and other visible layers, such as type, shape, smart
  object, fill and adjustment layers, and empty layers, are skipped with a warning.
- Each PNG shows the layer alone. It does not promise the pixels the layer has
  in the full document, and the PNGs do not recompose into it. This matters for
  layers in a pass-through group or with a knockout, whose look depends on what
  lies behind them.
- Only 8-bit RGB documents are accepted. Other modes and depths are rejected
  rather than converted.
- The output is written to a temporary directory and renamed on success, so a
  failure leaves no partial index. An existing output directory is an error.

Exporting data to NumPy
-----------------------

PSDImage or layers can be exported to NumPy array by
:py:meth:`~psd_tools.api.layers.Layer.toarray` method, and built back with
:py:meth:`~psd_tools.PSDImage.fromarray`, :py:meth:`~psd_tools.api.layers.PixelLayer.fromarray`
and ``create_mask_from_array()``::

    image = psd.toarray()
    layer_image = layer.toarray()

``numpy()`` is an alias of ``toarray()``.
