Supported features
==================

Every layer kind is read and written back to the file. Tagged blocks and fields
the package does not interpret are kept as bytes on save.

.. list-table::
    :header-rows: 1
    :widths: 18 30 28 24

    * - Layer
      - Read
      - Composite
      - Edit
    * - Pixel
      - Pixels as PIL or NumPy
      - Drawn
      - Attributes and position; new layers from PIL or NumPy
    * - Group
      - Children
      - Drawn, including pass-through
      - Attributes, children; position is read-only
    * - Artboard
      - Children, background
      - Drawn, clipped to the artboard
      - Attributes, children; position is read-only
    * - Type
      - Text, ``typesetting``, engine data
      - Stored pixels; text is not rendered
      - Attributes and position; text is read-only
    * - Shape
      - ``vector_mask``, ``origination``
      - Stored pixels; ``force=True`` draws the path
      - Attributes; position is read-only
    * - Smart object
      - Embedded or linked file
      - Stored pixels; the content is not re-rendered
      - Attributes and position
    * - Fill (solid, gradient, pattern)
      - Fill settings
      - Drawn
      - Attributes
    * - Adjustment
      - Settings
      - Brightness/contrast, levels, curves, exposure, hue/saturation, black and
        white, invert, posterize and threshold; others are skipped
      - Attributes

"Attributes" are the name, visibility, opacity, blend mode, clipping and fill
opacity. Any layer can get a pixel mask, and be moved, duplicated or copied to another
document; see :doc:`usage/editing`.

Compositing also covers blend modes, masks, clipping and layer effects; see
:doc:`usage/compositing` for what each draws. The low-level structures behind
every layer are in :doc:`usage/low-level`.

Not supported:

- Editing text, or rendering it from fonts
- Creating type layers, shape layers or smart objects
- Inner shadow, inner glow, satin, bevel and emboss effects
- Dissolve, which draws as Normal
