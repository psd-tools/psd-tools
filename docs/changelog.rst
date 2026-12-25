Changelog
=========

1.29.0 (unreleased)
-------------------

- [fix] ``repr()`` of a ``SmartObject`` no longer raises when its linked data is
  missing or its file type code is not ASCII. (#1403)
- [security] ``PSDImage.thumbnail()`` now raises ``ValueError`` for a crafted
  thumbnail that gave ``OverflowError`` or ``PIL.Image.DecompressionBombError``.
  **Backward incompatible** for code that catches those two types. Reported by
  Chris Purcell (L3Digital LLC). (GHSA-fmf8-9vhq-fq8q,
  #1402)
- [security] On Windows, a UNC or device path stored in an external smart object is
  no longer looked up, which could contact a server named by the file. Not affected
  if you pass ``trust_full_path=True``. (GHSA-fvqp-2h3j-2f99)
- [docs] ``ValueError`` and ``OSError`` are no longer guaranteed to be the only
  exceptions from malformed data. **Backward incompatible:** code catching only
  those two may see others; also catch ``Exception`` for untrusted files. A stray
  type is now a normal bug, not a security report. Published advisories are
  unchanged. (#1401)
- [api] Opening a document with layer groups nested more than 64 deep now raises
  ``ParseLimitError``, instead of a ``RecursionError`` from later calls.
  **Backward incompatible:** to open one, pass ``parse_limits`` with a higher
  ``max_nesting_depth`` to ``PSDImage.open()`` or the new ``PSDImage(parse_limits=)``.
  (#1398, #1400)
- [fix] Parsing engine data with a long string, or with NUL bytes after a ``>>``, no
  longer takes memory far out of proportion to its size. (#1396, #1397, #1399)
- [fix] Engine data with a string that ends in the byte ``0x5C``, such as a trailing
  backslash or U+4E5C, is now parsed correctly. It used to raise ``ValueError``, or
  silently merge the string with the ones after it. (#1394)
- [fix] ``BevelEmboss.altitude`` now returns the document's global altitude when the
  effect uses global light. It used to return the unused local value. (#1393)
- [fix] ``Layer.move_up()``, ``move_down()`` and ``Group.insert()`` with a
  non-integer offset or index now raise ``TypeError`` and keep the layer,
  instead of dropping it from the document. (#1392)
- [fix] ``psd-tools export`` now accepts a path with square brackets, such as
  ``design[1].psd``. It raised ``ValueError`` or opened another file. (#1391)
- [fix] Opening a file that declares 57 channels, or a height or width of 300,001, now
  raises ``ValueError``. **Backward incompatible:** these are one past the specification's
  limits and used to be accepted. (#1386, #1389)
- [fix] Out-of-range header, layer opacity and linked-layer version values now raise a
  ``ValueError`` naming the field, range and value. (#1382)
- [fix] Creating a pixel layer or group in a Bitmap, Indexed or Multichannel document now
  raises ``ValueError``. **Backward incompatible:** these calls used to succeed, and
  ``save()`` then wrote a wrong merged image. (#1378, #1380)
- [fix] Pixel layers imported from PIL images preserve keyed transparency and
  palette alpha, including partial transparency in palette PNGs. (#1371)
- [fix] ``PSDImage.frompil()`` no longer scrambles a TIFF with a 90-degree orientation tag
  that was not loaded yet, seen with Pillow 10.3. (#1377)
- [fix] ``PSDImage.frompil()`` now stores ``RGBA`` and ``LA`` color composited over white, as
  the file format expects. Partly transparent pixels read back with less precision as alpha
  drops. (#1369, #1370)
- [fix] ``ProtectedSetting.complete`` is now ``True`` when other lock flags are set along
  with ``COMPLETE``, as Photoshop reads it. (#1373)
- [fix] ``Layer.lock()`` now locks a layer that has no lock setting yet, such as one made with
  ``create_pixel_layer()`` or ``create_group()``. The first call had no effect. (#1367)
- [fix] Rotated pattern fills, overlays and strokes at a scale other than 100% now resample
  as Photoshop's Bicubic Automatic does, so they render differently. Quarter turns match
  closely; other angles remain approximate. (#1363)
- [fix] Unrotated pattern fills, overlays and strokes scaled to 50% or less now average and
  interpolate as Photoshop does, so they render differently. They are no longer held at one
  pixel per tile. (#1362, #1364)
- [fix] ``PSDImage.frompil()`` no longer inverts the colours of a ``CMYK`` image. Code that
  inverts the image first to work around this must stop doing so. (#1368)
- [fix] ``create_pixel_layer()``, ``create_pixel_layer_from_array()`` and ``create_group()``
  accept names outside Mac Roman, such as Japanese or emoji. ``save()`` raised
  ``UnicodeEncodeError`` for them. A name over 255 characters now raises ``ValueError``
  on creation, as setting ``layer.name`` does. (#1359)
- [fix] ``rgb_to_grayscale``, ``rgb_to_cmyk``, ``cmyk_to_rgb``, ``gray_to_rgb`` and
  ``gray_to_cmyk`` in ``psd_tools.color_convert`` now clamp out-of-range and
  non-finite inputs to ``[0, 1]`` (NaN maps to ``0.0``), matching the HSB/Lab
  conversions, instead of returning components outside that range. (#1358)
- [fix] Adding a mask to a group made with ``create_group()`` or ``Group.new()`` no longer
  saves a corrupt file. (#1360)
- [fix] ``create_mask()`` and ``create_mask_from_array()`` on a group, artboard or shape layer
  now place the mask at the layer's top left by default, as documented, instead of at the
  document origin. (#1366)
- [api] Add ``GradientFill.interpolation_method`` (``Classic``, ``Perceptual``, ``Linear`` or
  ``Smooth``), readable and settable.
  (#1345, #1351)
- [fix] ``composite()`` now follows the interpolation method of RGB gradient fill layers,
  shape fills and vector strokes instead of mixing linearly, so files that set one render
  differently. (#1356, #1357)
- [fix] RGB gradients with the Smooth interpolation method now follow Photoshop's curve
  instead of drawing as a linear ramp. Hard edges, moved midpoints, inset end stops and
  saturated multi-colour corners are still approximate. (#1256, #1347)
- [fix] RGB gradients in files older than the interpolation methods now ease between their
  stops, as Photoshop's Classic does, instead of mixing linearly, so such files render
  differently. (#1383)
- [fix] ``TypeLayer.typesetting`` splits text containing emoji or other characters outside the
  Basic Multilingual Plane at the right places. Runs and paragraphs after such a character
  were shifted, so text was reported with a neighbouring run's style. (#1352)
- [fix] A shallow knockout at the document root now stops at the Background layer instead of
  punching through to transparency, as Photoshop does. A hidden Background, or one rejected by
  ``layer_filter``, is no longer restored by either shallow or deep knockout. (#1215, #1353)
- [fix] ``PatternOverlay.linked`` now reads Photoshop's ``Algn`` flag (defaulting to ``True``
  when absent) instead of ``Lnkd``, while keeping ``Lnkd`` for ``Stroke``. (#1344, #1346)
- [fix] The ``aligned`` property of gradient and pattern overlays and ``Stroke.linked`` now
  report ``True`` rather than ``False`` when the key is absent. This includes solid and
  gradient strokes, which do not store ``Lnkd``. (#1348)
- [fix] The compositor now rotates pattern fills and pattern overlays by their stored angle, and a
  pattern overlay starts tiling at its layer's reference point plus phase, as Photoshop does,
  not at the layer's corner. Pattern strokes with an angle are not checked against Photoshop.
  (#1333, #1340, #1219)
- [fix] A gradient with two stops at one location, a hard edge, now draws as one instead of
  blending into the second stop's colour or opacity before the edge. (#1337, #1338)
- [fix] The opacity of RGB gradients with the Classic interpolation method now eases between its
  stops with the gradient's smoothness, as the colours do. It was always mixed linearly. (#1384)
- [fix] Gradient fills, overlays and stroke effects are now placed on their box as in
  Photoshop, including odd-sized radial, angle, reflected and diamond gradients, so
  gradients render slightly differently. (#1254, #1375)
- [fix] Gradient fills and overlays that are at an angle, scaled, moved or in a box that is not
  square now run along the same line as in Photoshop, to the pixel. A shape's gradient is laid
  over its path and a gradient fill layer's over the mask that confines it, so these render
  differently. (#1219, #1376)
- [fix] Editable and source installs no longer require a C compiler. If the optional
  Cython RLE extension cannot be built, installation warns and uses the pure-Python
  implementation; ``cibuildwheel`` release builds remain strict. (#1202)
- [api] Add ``Color``, an immutable tuple of channels tagged with its colour space (``rgb``,
  ``cmyk``, ``gray``, ``lab``, ``hsb``) that converts with ``to()``. ``SolidColorFill.color``
  returns one in the stored space and accepts one in any space; CMYK counts ink and Lab is in
  native units. (#1316, #1320)
- [api] Add ``PatternRef`` and ``PSDImage.patterns``. ``PatternFill`` gains ``pattern``,
  ``scale`` (a fraction), ``angle``, ``linked`` and ``phase``, all settable; ``pattern`` raises
  ``ValueError`` for an id the document lacks. ``PatternFill.data`` is deprecated. (#1283, #1316)
- [api] Add ``Gradient``, ``ColorStop`` and ``OpacityStop``, with stop positions, midpoints,
  opacity and smoothness as 0 to 1 fractions. ``GradientFill.gradient`` reads and sets one,
  and is ``None`` for a noise gradient. ``GradientFill.angle`` and ``gradient_kind`` are
  settable too, and ``GradientFill.data`` is deprecated. (#1284, #1316)
- [fix] A fill layer whose right or bottom edge is moved to exactly 0, just off the canvas,
  keeps its size. The edge was read as the document's width or height, so ``composite()``
  and a regenerated preview painted the fill over the whole canvas. (#1361)
- [fix] Setting ``left``, ``top`` or ``offset`` on a layer now also moves its vector mask,
  smart-object and type transforms, as ``duplicate(offset=)`` does. A move a vector path
  cannot store raises ``ValueError`` and leaves the layer unchanged; legacy type data and
  clipboard path records stay put with a warning. (#1327)
- [fix] Setting ``left``, ``top`` or ``offset`` on a layer now moves its pixel and real masks with it.
  The masks stayed at the old position, so a moved layer was clipped or hidden. (#1322)
- [fix] ``Vibrance.vibrance`` and ``Vibrance.saturation`` can be set on a layer whose block
  leaves the setting out, as Photoshop does for a zero, instead of raising ``ValueError``. (#1326)
- [fix] ``Layer.remove_mask()`` also removes a stored real mask channel, which was left
  behind without the mask block that gives its bounds. The vector mask is kept. (#1319)
- [fix] Adjustment layers in a colour mode Photoshop does not offer them in, such as
  Exposure in CMYK or Hue/Saturation in Grayscale, are now skipped when compositing
  instead of being applied. (#1302, #1309)
- [fix] ``repr(PSDImage)`` names the colour mode, ``mode=RGB``, rather than printing its number. (#1310)
- [fix] ``composite()`` and a regenerated preview now draw ``BlackAndWhite`` adjustment layers in RGB.
  Tint is approximate; CMYK and grayscale are left as they are. (#1290)
- [fix] ``composite()`` and a regenerated preview now draw ``ColorLookup`` adjustment layers
  in RGB, from the profile Photoshop stores with the layer. (#1289, #1297)
- [api] Add typed per-kind accessors on ``Effects`` (``strokes``, ``drop_shadows``,
  ``bevel_emboss``, ...), ``Effects.of_type()`` and ``Effects.active``. ``Effects.find()``
  is deprecated and warns; it returns the same effects as before. (#1193, #1257)
- [api] Add ``PSDImage.low_level`` and ``Layer.low_level`` for the underlying
  ``psd_tools.psd`` structures. ``PSDImage._record`` and ``Layer._record`` still work
  but now warn; use ``low_level``. (#1226, #1271)
- [api] Add ``low_level`` to ``Mask``, ``VectorMask``, ``Stroke``, ``Origination``,
  ``SmartObject``, ``Effects``, each effect, ``FontInfo``, ``CharacterStyle`` and
  ``ParagraphStyle``. ``Mask.data``, ``Effect.descriptor`` and the private ``_data`` and
  ``_config`` holders still work but warn. (#1226)

- [api] The settings of ``Vibrance``, ``Exposure``, ``BlackAndWhite``, ``BrightnessContrast``,
  ``ColorBalance``, ``PhotoFilter``, ``GradientMap``, ``Posterize``, ``Threshold``, ``Curves``
  (``points``), ``Levels`` (``levels``), ``HueSaturation`` (``ranges``), ``ChannelMixer``
  (``coefficients``), ``SelectiveColor`` (``corrections``) and ``SolidColorFill`` (``color``) are
  now settable, except other colors and gradient stops; a value outside Photoshop's range is
  clamped with a ``UserWarning``. Flags such as ``monochrome`` read as ``bool``; old ``data``
  getters warn. (#1270, #1273-#1282)
- [api] ``ColorLookup`` reads its settings (``lookup_type``, ``lut_format``, ``lut_path``,
  ``dither``); ``dither`` is settable, the lookup table is not. (#1270, #1285)

- [api] Add ``PSDImage.revision``, a count of edits made since the document was opened, for
  "save only if changed" and cache invalidation. ``is_updated()`` now clears after ``save()``
  regenerates the preview, and renaming, locking or opening a group count as edits. (#1231)

- [fix] Assigning ``VectorMask.initial_fill_rule`` now marks the preview stale, and creates the
  record when the path has none instead of silently ignoring the assignment. (#1265)

- [fix] On Python 3.10 and 3.11, ``PSDImage.bbox`` of a document with artboards could be
  cached from a half-built layer tree and stay wrong until the next edit. (#1230, #1259)

- [fix] Assigning ``Layer.reference_point`` a list equal to its current value no longer marks
  the stored preview stale. (#1230, #1264)

- [fix] A gradient saved by a recent Photoshop is drawn with the interpolation method it names:
  Classic, Perceptual or Linear, each with its smoothness. A gradient without a method key
  (older files), the Smooth method and non-RGB documents are unchanged. (#1241, #1253)
- [fix] A pattern layer-effect stroke is drawn in the colours of an indexed-colour pattern
  instead of grey, and its tiling starts at the document origin where Photoshop puts it
  rather than at the stroke's corner. (#1241, #1252)
- [fix] Writing an indexed-colour pattern keeps the 4 bytes after its color table instead of
  zeroing them, so a Photoshop-written pattern round-trips byte for byte. (#1241, #1251)
- [docs] Restructure the documentation: the index groups pages into User guide, High-level API,
  Low-level PSD API, Utilities and Project, and the Migration Guide is now ``upgrading``
  (the old ``migration`` URL still points to it). Usage is split into pages under ``usage/``,
  with new Compositing, Type layers and smart objects, and Low-level structures pages, plus
  Installation and Supported features pages, and the guide links to the Architecture
  contracts. Links to a section of the old page, such as
  ``usage.html#command-line``, no longer resolve. (#1221)
- [fix] ``PSDImage.composite()`` renders the layers when given ``viewport``, or a ``color`` or
  ``alpha`` other than the default. It used to ignore them and return the stored preview.
  (#1221)
- [fix] Clips outside a smaller pixel base are no longer dropped in an isolated group when
  Transparency Shapes Layer is off. (#1217, #1233)
- [api] ``PSDImage.frompil()`` and ``PSDImage.new()`` accept mode ``"P"``. ``new()`` takes the
  colors as ``palette``, by default a gray ramp, and ``ColorModeData.from_palette()`` builds
  the color table. An indexed document with a transparency channel or a depth other than 8 now
  raises ``ValueError``. (#1354, #1372)

1.28.0 (2026-12-11)
-------------------

- [api] **Backwards-incompatible.** Remove the APIs deprecated in 1.27.0:
  ``Layer.move_to_group()`` (use ``move_to()``), ``Group.group_layers()``
  (``parent.create_group()``), ``Layer.delete_layer()`` (``layer.parent.remove(layer)``),
  ``Layer.clipping_layer`` (``clipping``) and ``Effect.value`` (``Effect.descriptor``).
  (#1008)

- [api] ``SmartObject.open()`` and ``SmartObject.data`` on an alias link raise
  ``ValueError`` instead of ``NotImplementedError``; callers catching the latter must
  catch ``ValueError``. (#1111)

- [api] Add ``toarray()`` on ``PSDImage`` and layers (``numpy()`` stays as an alias),
  ``PSDImage.fromarray()``, ``Layer.create_mask_from_array()`` and
  ``Layer.update_mask_from_array()``. (#995)

- [security] ``composite()`` raises only ``ValueError`` on a malformed vector mask, shape
  bounding box or pattern channel count, and budgets a solid fill's size. A gradient layer
  over about 33 megapixels now needs a higher ``max_alloc_bytes``. (#1203, #1129)

- [fix] Malformed files fail cleanly: a truncated merged image raises ``ValueError``
  instead of ``IndexError``, and a tagged block parser that raises falls back to raw
  bytes instead of aborting ``PSDImage.open()``. (#1123, #1112)

- [fix] ``composite(force=True)`` draws a solid-colour Outer Glow; gradient glows are
  still not drawn. ``OuterGlow.spread`` now returns the Spread, not the jitter. (#382, #1200)

- [fix] Drop shadows match Photoshop more closely: eight blend modes, Spread on feathered
  layers, full-canvas and feathered fills, the layer's own stroke and its knockout, and
  shadows cast from past the canvas edge or from a distant layer. (#1076, #1075, #1156,
  #1137, #1070, #1139, #1074, #1177)

- [fix] Color Dodge, Linear Dodge, Color Burn, Linear Burn and Vivid Light respect Fill
  and Transparency Shapes Layer on pixel layers in every mode and bit depth, with vector
  masks, knockout or clip layers. Overlays and inner strokes keep their own blend mode.
  (#1066, #1190)

- [fix] Clipping follows Photoshop: "Blend Clipped Layers as Group" off, a lone overlay
  beneath its clips, Transparency Shapes Layer off on the base, and Smart Object bases.
  (#1065, #1212, #1146)

- [fix] Effects that are enabled but not marked present are drawn, and multi-effect lists
  take precedence over stale single effects. Files edited across versions may render
  differently. (#1149, #1148)

- [fix] ``composite()`` renders a layer mask's Feather, rounds exported alpha to the
  nearest byte (fractional alphas can differ by one level), and corrects vertical
  gradient overlays and curved inner strokes. (#326, #1064, #1138, #957)

- [fix] ``update_mask()`` drops a stored real mask; a stored-pixel fallback is no longer
  masked or stroked twice under ``force=True``; a layerless RGBA document keeps its
  alpha once layers are added. (#1119, #1059, #1120)

- [fix] Compositing a document with grouped strokes retains half as many group canvases.
  (#1072)

- [docs] Add a layer-PNG export recipe, state the units of live shape and artboard
  ``bbox`` and ``SmartObject.resolution``, document the missing reference types, and
  document ``PSDImage`` once under ``psd_tools``. (#1053, #1086, #1082, #1115)

1.27.0 (2026-11-18)
-------------------

- [fix] Drop shadow spread on a large feathered or masked layer no longer scales
  its render time with the canvas; it grows at fewer coverage levels as the
  canvas gets larger (#1073)

- [fix] A shape layer's pattern fill is drawn when compositing without the stored
  pixels (``force=True``, or no stored pixels); it was painted as an opaque fill
  (#1060)

- [fix] A pattern fill's tiling starts where Photoshop starts it, from the layer's
  reference point when ``Algn`` is on and from the document origin when off, shifted
  by ``phase``, in shape and pattern fill layers drawn without the stored pixels. It
  started at the layer's top-left, so the tiles were out of phase (#1106, #1107)

- [fix] A scaled pattern is sampled at a fractional tile size as Photoshop does, not
  a whole-pixel tile that drifts out of phase. This changes the pixels of scaled
  patterns drawn without the stored pixels (#1106)

- [api] ``Layer.move_to_group()``, ``Group.group_layers()``, ``Layer.delete_layer()`` and
  ``Layer.clipping_layer`` emit ``DeprecationWarning``; use ``move_to()``,
  ``create_group()``, ``parent.remove()`` and ``clipping``. ``clipping_layer`` warned
  through ``logging`` before, so ``-W error`` now fails on it (#1007)

- [api] **Backwards-incompatible.** Adding a layer from another document with
  ``append()``, ``extend()``, ``insert()``, item assignment, ``create_group()``,
  ``move_to_group()`` or ``group_layers()`` raises ``ValueError`` instead of moving
  it, as announced in 1.25.0. Use ``Layer.copy_to()`` (#1005, #1001)

- [fix] ``composite(force=True)`` no longer widens the outside stroke of a shape layer
  by a spurious column of pixels beside the path. Affects shape layers with a stroke
  effect whose path edge falls on a pixel boundary (#953)

- [api] ``Layer.duplicate()`` places an artboard copy 100 px to the right of its
  source, as Photoshop does, instead of on top of it. **Behaviour change** for
  artboards; pass ``offset=(0, 0)`` for the old placement. New ``offset=(dx, dy)``
  moves any copy and its contents (#996)

- [api] Add ``PSDImage.artboards``, the top-level artboards in z-order, and
  ``Artboard.background``, the stored background as an ``ArtboardBackground``
  (kind, RGB color, alpha) that does not depend on the document color mode.
  ``PSDImage.composite()`` is documented as spanning the whole canvas (#901)

- [fix] ``Artboard.composite()`` applies a custom background color on CMYK and Lab
  documents instead of rendering it transparent (#901)

- [fix] A PSB file wider or taller than 30,000 px is no longer rejected by
  ``numpy()``, ``topil()`` or ``composite()``; the per-axis limit is now
  300,000 px for PSB and stays 30,000 px for PSD. ``max_alloc_bytes`` still
  bounds memory (#930)

- [fix] ``get_pattern()`` no longer over-rejects, under ``max_alloc_bytes``, a pattern
  whose channels declare different rectangles; each channel is sized by its own (#927)

- [fix] Writing a version 2 ``BevelInfo`` emits its real highlight and shadow
  colours; one without them raises ``ValueError`` (#1095)

- [api] Annotate the ``object``-typed fields of ``psd_tools.psd`` structures with
  their real types. ``PlacedLayerData.warp`` now defaults to an empty
  ``DescriptorBlock2`` instead of ``None`` (#917)

- [fix] A vector stroke width stored in points is drawn at points x resolution / 72
  pixels, so strokes on non-72 dpi documents are no longer too thin (#853, #1085)

- [api] Add ``Layer.effects_bbox``, the layer box grown to hold its rendered
  strokes and drop shadows, and ``composite(include_effects=True)`` to
  composite on it. The default viewport is unchanged (#797)

- [docs] Link Python, NumPy and Pillow types in the API reference through
  intersphinx (#847)

- [fix] Clipped layers no longer over-attenuate the color of partially
  transparent pixel and group bases (#1057)

- [fix] Layers clipped to an adjustment layer over a partially transparent
  backdrop no longer over-darken the adjusted color (#1067)

- [fix] Rendering an 8-bit RGB document to PIL preserves fully opaque alpha
  instead of exporting 254 when floating-point compositing falls just below 1 (#1054)

- [fix] A simple Normal clipped pixel layer composites above its base's Color
  Overlay when interior effects are grouped but clipped layers are not (#1055, #1065)

- [fix] Color Dodge respects Fill and Transparency Shapes Layer on RGB8 pixel
  layers, including pixel masks and opacity (#1056)

- [fix] Vertical Gradient Overlays on RGB8 pixel and shape layers use the layer
  height as the gradient span instead of its width. Applies to Classic,
  non-dithered, aligned gradients with integer endpoints (#1062)

- [fix] A drop shadow layer effect is rendered when compositing from layers; it was
  dropped. Contour and noise are not applied and the blur approximates Photoshop's.
  Needs ``scipy`` (#679, #1069)

1.26.1 (2026-11-11)
-------------------

- [security] Compositing a file with a malformed solid-color, gradient or
  vector-stroke fill descriptor no longer raises ``KeyError``, ``AttributeError``
  or ``TypeError``. The unreadable fill is dropped instead (#1058)
- [fix] A Brightness/Contrast layer saved with *Use Legacy* reads as
  ``BrightnessContrast`` and composites with Photoshop's legacy formula
  instead of being an empty ``PixelLayer`` (#1039)
- [fix] Opening a PSD dominated by smart-object payloads no longer peaks at
  about three times the file size in memory (#899, #1037)

1.26.0 (2026-10-21)
-------------------

- [security] Compositing a layer with a wide stroke effect no longer exhausts
  memory and CPU: an ordinary file could take minutes and tens of gigabytes
  where it now takes seconds, with the same pixels. A stroke canvas is now
  budgeted at 128 bytes per pixel, so a stroked layer of more than about 33
  megapixels needs a higher ``max_alloc_bytes`` (#897, #895, #1029)
- [api] ``LinkedLayer`` reads the descriptor that ends a version 8 entry into
  ``content_descriptor``, and writes it back. Saving a file with a smart object
  embedded by Photoshop 26.9 or later no longer drops it. Photoshop refuses a
  file whose version 8 entry is missing it (#1011, #1012)
- [api] ``psd.adjustments.PhotoFilter.xyz`` is annotated ``tuple | None``: it is
  ``None`` for a version 2 record. Runtime behavior is unchanged (#692, #1019)

1.25.0 (2026-10-14)
-------------------

- [api] Layers can now be copied between documents and within one.
  ``Layer.copy_to(group, index=None)`` copies a layer or group into any
  document, converting it to the destination's mode and depth, carrying its
  patterns and linked smart objects, and leaving the source in place.
  ``Layer.duplicate()`` copies a layer or group within its document with fresh
  IDs. Moving a layer in from another document with ``append()``, ``extend()``,
  ``insert()`` or item assignment emits a ``DeprecationWarning`` and will raise
  ``ValueError``; use ``copy_to()`` instead (#882, #928, #999, #1000, #1001)
- [api] Add ``create_pixel_layer_from_array()`` and ``PixelLayer.fromarray()``
  to create a pixel layer from a ``float32``, ``uint8`` or ``uint16`` array,
  so a layer in a 16- or 32-bit document is not limited to PIL's 8 bits (#871)
- [fix] Moving a layer between documents keeps its opacity, blend mode, mask
  and tagged blocks, including between documents of the same colour mode whose
  merged-image alpha differs. Across a different colour mode, depth or file
  version it re-encodes the layer's channels, so it no longer reads back
  corrupt or with inverted CMYK colours. A move that cannot convert the layer,
  such as Lab into grayscale, raises before either document changes. A 32-bit
  layer moved into a shallower document is tone-mapped
  (#872, #989, #990, #991, #992, #999)
- [fix] ``PSDImage.new(..., depth=32)`` writes the ``hdrt`` color mode data
  block, so Photoshop can open the document (#869)
- [api] ``PSDImage.new("1", ...)`` and ``frompil`` of mode ``"1"`` build a
  depth-1 bitmap document, where ``new`` declared depth 8. **Backward
  incompatible:** ``color=255`` and ``background_color = 255`` raise
  ``ValueError``; white is ``1`` or ``1.0`` (#873, #975)
- [fix] A grayscale preview with declared transparency is un-matted on read
  and matted on write, as RGB already was (#868, #974)
- [fix] A pattern or gradient vector stroke is laid out across the path, as
  Photoshop does, instead of a box grown by the stroke width. Affects
  composites of shape layers with such strokes, most for wide strokes
  (#824, #987)
- [api] ``paint.draw_gradient_fill``, ``draw_pattern_fill`` and
  ``create_fill_desc`` gain an optional ``anchor`` to lay the fill out on a box
  other than the one drawn (#824, #987)
- [fix] ``TypeLayer``, ``ShapeLayer``, ``Stroke``, ``SmartObject``, ``Origination``,
  ``Line`` and ``VectorMask`` properties no longer raise ``AttributeError``,
  ``TypeError`` or ``KeyError`` on malformed or incomplete data. They degrade to
  empty values or Photoshop's defaults, or raise ``ValueError`` when nothing is
  readable (#980, #981, #982, #984, #985, #986, #997)
- [api] ``SmartObject.resolution`` returns ``None`` when the file records no
  readable resolution, instead of raising ``AttributeError``. **Backward
  incompatible:** callers that use the value as a ``float`` need a ``None``
  check (#985)
- [fix] The allocation guard counts the per-row objects RLE decoding holds, so
  a tall, narrow RLE document whose real peak is over ``max_alloc_bytes`` is
  refused with ``ValueError``. A document that straddles your budget now
  raises (#926, #973)
- [ci] Drop Python 3.10 and add Python 3.15. **Backward incompatible:**
  ``requires-python`` is now ``>=3.11``, and ``typing-extensions`` is no longer
  a dependency. aggdraw publishes no cp315 wheels, so the ``composite`` extra
  builds from source on 3.15; if that fails to find FreeType on Windows, set
  ``AGGDRAW_FREETYPE_ROOT`` to an empty value before installing (#964, #978, #979)
- [docs] Document the cross-document transfer contract, and the default ICC
  conversion of CMYK and LAB images on export (#237, #998, #1009)

1.24.0 (2026-10-06)
-------------------

- [fix] A group divider with no matching opener or closer is now read as an
  ordinary layer instead of failing with ``TypeError`` on open or
  ``AttributeError`` on ``layer.name``. ``Artboard.bbox`` raises ``ValueError``
  for a partial or non-finite ``artboardRect`` (#971)
- [fix] A document with deeply nested subpaths or ``Lr16``/``Lr32`` blocks now
  raises ``ParseLimitError`` instead of ``RecursionError``. Truncated text
  engine data no longer raises ``StopIteration``, and an empty pattern memory
  array reads as no data instead of raising ``AssertionError`` (#970)
- [fix] A document whose ``Lr16``/``Lr32`` layer block or section divider fails
  to parse now raises ``OSError``/``ValueError`` on open instead of
  ``AttributeError``. Other malformed tagged blocks keep their raw bytes and
  ``TaggedBlocks.get_data()`` returns the default for them, so rendering skips
  them instead of crashing with ``AttributeError``/``TypeError`` (#969)
- [fix] An indexed document with a truncated color table now raises
  ``ValueError`` from ``numpy()``, ``topil()`` and ``composite()`` instead of
  ``IndexError``. A table longer than 768 bytes now ignores the extra bytes
  rather than misreading the planes (#968)
- [ci] ``scikit-image`` is no longer installed by the ``composite`` extra;
  scaled pattern fills are resized with Pillow and may differ slightly at the
  tile edges. Depend on it directly if you need it (#963, #967)
- [ci] The minimum versions are now ``numpy>=1.22`` and, for the ``composite``
  extra, ``scipy>=1.9``. Older NumPy fails to import ``psd_tools.composite``.
  Newer installs are unaffected (#965)

1.23.1 (2026-10-06)
-------------------

- [security] ``convert_pattern_to_pil()`` now checks the pattern's declared size
  against the per-axis limit and ``max_alloc_bytes`` before allocating, and
  takes ``max_alloc_bytes``. It raises ``ValueError`` on a crafted file that
  declares a huge pattern or channel size. ``PSDImage`` never calls it (#960)

- [fix] An inner vector stroke over a gradient fill with transparent stops
  shows at its own opacity where the fill is clear, matching Photoshop, rather
  than fading with it. Affects ``force=True`` and layers without stored
  pixels (#941)

- [fix] A redrawn vector stroke (``force=True``, or no stored pixels) is
  painted Normal whatever its stored blend mode, matching Photoshop (#940)

- [fix] An inner vector stroke wider than half the shape is no longer left
  hollow down the middle. Needs scipy, and without it the old rendering
  remains (#890)

- [fix] A vector stroke on a combined path no longer paints the arcs one
  subpath buries inside another, away from the combined shape's outline.
  Needs scipy, and without it the old rendering remains. A mitred corner
  sharper than a right angle is now cut short on such paths (#889)

- [fix] A document whose display-info resource carries an alpha channel mode
  this version does not know now opens; ``AlphaChannel.mode`` keeps the raw
  ``int`` and writes it back. ``AlphaChannel(mode=99)`` is accepted again, any
  byte value now being valid (#864)

- [fix] Moving a layer out of a document that earlier received one from another
  document no longer raises ``TypeError`` (#862, #946)
- [fix] A shape or fill layer whose mask repeats its own stored coverage, such
  as a rasterized vector mask, no longer renders its antialiased edge squared.
  Redrawn renders (``force=True``) and a no-fill shape with a vector mask are
  unchanged (#885, #948)
- [fix] A stroke-only shape layer no longer has its interior filled when the
  layer is redrawn (``force=True``, or no stored pixels) (#937, #938)
- [fix] A centred or outer vector stroke is drawn outside its path too when
  the layer is redrawn (``force=True``, or no stored pixels) (#937, #939)
- [fix] A shape layer's stroke effect no longer paints across a fill that
  fades to transparent inside its path. Layers without a vector mask, and
  redrawn renders (``force=True``), are unchanged (#886, #952)

1.23.0 (2026-10-01)
-------------------

- [api] Add ``Layer.move_to(parent, *, index=None)``, a strict move within one
  document: ``index`` is the final position, an out-of-range one raises
  ``IndexError``, and a parent in another document raises ``ValueError``.
  ``move_to_group()`` stays deprecated (#812, #934)
- [api] ``create_pixel_layer()`` and ``create_group()`` are now on ``Group`` as
  well as ``PSDImage``, creating the layer directly in that group, e.g.
  ``group.create_pixel_layer(image)`` (#812, #935)
- [api] ``GroupMixinProtocol`` declares ``__setitem__``, so index assignment
  on a value typed as it, such as a narrowed ``layer.parent``, now type-checks
  (#812, #932)
- [fix] ``composite()`` and ``has_clip_layers()`` no longer raise on a layer
  removed from its document; ``clip_layers`` is empty (#812)
- [api] Backwards-incompatible: ``Layer.delete_layer()``, ``move_up()`` and
  ``move_down()`` raise ``ValueError`` on a layer not attached to a document,
  which includes one inside a removed group. ``delete_layer()`` used to do
  nothing on a removed layer (#812)
- [docs] "Modifying the layer structure" states the one-parent rule and that
  the list methods are a fixed set (#812, #932)
- [fix] ``be_array_to_bytes()`` and ``write_be_array()`` no longer byte-swap
  the caller's array in place on little-endian systems, so writing it twice
  gives the same bytes (#915)
- [security] Structural parsing now rejects a block whose declared length runs
  past its data or a nested section that overruns its parent, and stops at
  1,000,000 objects or 64 nested descriptor/text-engine levels with
  ``ParseLimitError``. **Backwards-incompatible** for a malformed file that
  used to parse (GHSA-v7vq-grqq-m352)
- [api] Add ``ParseLimits`` and ``ParseLimitError``, and a ``parse_limits``
  argument to ``PSDImage.open()``. Byte limits are opt-in. See "Handling
  untrusted files" (GHSA-v7vq-grqq-m352)
- [security] ``decompress()``, ``decode_rle()`` and the low-level ``get_data()``
  methods accept ``max_output_bytes`` and raise ``DecompressionLimitError``.
  An RLE stream that expands past 16 MiB and 1,000x its input now raises too
  (GHSA-v7vq-grqq-m352)
- [security] EngineData tokenization no longer copies the remaining text at each
  token, which was quadratic on large documents (GHSA-v7vq-grqq-m352)

1.22.0 (2026-09-30)
-------------------

- [api] ``max_alloc_bytes`` now defaults to 4 GiB instead of off, and a
  document's budget can be changed with the new ``PSDImage.max_alloc_bytes``
  property. **Backwards-incompatible**: an estimate over 4 GiB now raises
  ``ValueError`` or omits a layer effect; set ``"unlimited"`` (API or
  ``$PSD_TOOLS_MAX_ALLOC_BYTES``) for the old behaviour. See "Handling
  untrusted files" (#925, #929)
- [api] ``max_alloc_bytes`` now bounds each ``Layer.numpy()`` and
  ``Layer.topil()`` read, and so the stored-pixel reads of ``composite()``,
  at the layer's own size. A layer larger than the canvas that used to read
  unchecked is now rejected over budget. Solid and gradient fills drawn at a
  layer's own box are not covered (#842)
- [security] ``composite()`` now checks the canvases that a stroke effect's
  size, a vector stroke's width or a pattern fill's scale grow, against the
  per-axis limit and ``max_alloc_bytes`` (GHSA-mg89-vfv6-5pm4, #920)
- [security] ``composite()`` now bounds descriptor-grown canvases without
  ``max_alloc_bytes``. A stroke effect's size above Photoshop's 250 px limit is
  drawn at 250. A vector stroke far wider than its layer or the viewport, or a
  pattern scaled far past 1,000% of its own size, raises ``ValueError``
  (GHSA-mg89-vfv6-5pm4, #921)
- [security] ``composite()`` now checks a pattern record's declared size
  against the per-axis limit and ``max_alloc_bytes`` before decoding it (#922)
- [fix] A layer over 30,000 px on an axis now raises ``ValueError`` from
  ``Layer.numpy()`` / ``Layer.topil()`` instead of allocating (#842)
- [fix] Parser internals and normal control flow no longer log at INFO when
  opening or rendering an ordinary PSD; they are now DEBUG (#902)
- [fix] Decoding and encoding ZIP-with-prediction channels is much faster,
  which mainly helps large 16- and 32-bit documents. A truncated payload now
  gives a black channel with a warning instead of raising ``IndexError``
  (#903)
- [api] The ``TypeSetting`` style and font getters now read an unreadable scalar
  as the default style's value, or the documented default, instead of raising
  or coercing it. ``fill_color`` and ``stroke_color`` give ``float``
  components, and ``None`` if one is unreadable (#789)
- [api] The descriptor-backed adjustment and fill getters (``BrightnessContrast``,
  ``Vibrance``, ``BlackAndWhite``) now read a missing or unreadable value as
  its default instead of raising. **Backwards incompatible:**
  ``GradientFill.angle`` is ``float | None``, and gives ``None`` where it
  raised ``TypeError`` (#789)
- [api] ``BlackAndWhite`` weights, ``preset_kind`` and ``Origination.index``
  now return ``int``, and ``Stroke.line_dash_offset`` ``float``.
  **Backwards incompatible:** they returned ``Integer`` / ``UnitFloat``, so drop
  any ``.unit`` or ``.value``. A missing key gives ``None`` from
  ``Stroke.blend_mode`` and ``Origination.resolution`` (was an error) and
  ``0.0`` from ``line_dash_offset`` (was ``None``) (#788, #906)
- [api] ``Stroke.miter_limit``, ``scale_lock``, ``stroke_adjust`` and
  ``opacity`` now return ``float`` / ``bool``, or ``None`` if absent or unreadable.
  **Backwards incompatible:** they returned ``Double`` / ``Bool`` /
  ``UnitFloat``, so drop any ``.value`` or ``.unit`` (#789)
- [fix] A malformed value under an effect's numeric or boolean key now reads
  as that property's default instead of raising or counting as true (#789)
- [api] An effect's ``type``, ``position``, ``fill_type``, ``glow_type``,
  ``glow_source``, ``bevel_type``, ``bevel_style`` and ``direction`` now return
  members of new ``psd_tools.constants`` enums, which still equal and hash as
  the raw ``bytes`` code. **Backwards incompatible:** an unrecognised value
  gives ``None`` (was the bytes), and ``str()`` / ``repr()`` change.
  ``GradientFill.gradient_kind`` gives ``None`` where it raised (#789)
- [api] An effect's ``blend_mode``, ``BevelEmboss.highlight_mode`` and
  ``shadow_mode``, and ``Stroke.blend_mode`` now return a ``BlendMode``.
  **Backwards incompatible:** they returned the descriptor's ``bytes`` code, so
  ``effect.blend_mode == b"Nrml"`` is now ``False``; compare with
  ``BlendMode.NORMAL``. ``get_blend_func`` takes a ``BlendMode`` (#789)
- [api] ``SolidColorFill.data``, ``PatternFill.data``, ``GradientFill.data`` and
  ``BlackAndWhite.tint_color`` are annotated ``Descriptor | None``, and
  ``Curves.extra`` ``CurvesExtraMarker | None``. **Backwards incompatible:** a
  layer with no data block gives ``None`` where it raised ``ValueError``, and a
  non-descriptor value gives ``None`` (#789)
- [api] ``Stroke.line_alignment`` returns a ``StrokeAlignment`` (a ``str`` enum,
  so ``== "inner"`` still holds). **Backwards incompatible:** it answers
  ``None``, not an ``AttributeError`` or a ``repr`` string, when the file
  records no readable alignment (#789)
- [fix] An effect whose blend mode Photoshop writes as a long name, such as
  ``multiply`` or ``screen``, was composited as Normal, and now blends (#789)
- [api] The struct-backed adjustment getters (``Levels``, ``Curves.data``,
  ``Exposure``, ``HueSaturation``, ``GradientMap`` and the like) are annotated
  ``| None``. **Backwards incompatible:** a layer with no data block gives
  ``None`` where it raised ``ValueError``, and renders as a no-op (#789)

1.21.0 (2026-09-28)
-------------------

- [security] ``PSDImage.thumbnail()`` now rejects a raw or JPEG thumbnail
  whose dimensions would exceed the PSD spec limit or a configured
  ``max_alloc_bytes`` budget, instead of allocating straight from those
  dimensions before validating them (GHSA-7m55-42q7-888r)
- [fix] A stroke effect's distance field is much faster for a stroke size
  Photoshop treats as ordinary, which previously could take minutes. A
  filled shape's boundary now runs through one exact ``scipy`` grey erosion
  instead of a per-offset loop; a thin outline on a much bigger canvas keeps
  the loop but drops each pixel out as soon as its answer is settled. Pixel
  output is unchanged (#895, #896)
- [fix] Stroke and overlay effects are composited into the layer they belong
  to instead of onto the finished composite, so a layer whose coverage is
  partial no longer renders its effect with the backdrop mixed through it.
  Layer opacity now fades a layer's effects along with the layer; fill
  opacity still fades the layer's own paint alone. A layer with hard edges,
  full opacity and no fill opacity renders as before (#846)
- [fix] A vector stroke is now drawn on the side of the path its
  ``strokeStyleLineAlignment`` names, rather than always centred on it.
  **Rendering change** for any ``inner`` or ``outer`` stroke: an inner one
  now covers its whole width inside the shape rather than straddling the
  edge (#854, #887)
- [fix] A vector stroke is now composited onto the fill it outlines instead of
  replacing it. **Rendering change** for every stroked layer:
  ``strokeStyleOpacity`` was discarded entirely, and a pixel the stroke
  covered in part came out as its colour at full strength (#883, #887)
- [chore] Bump ruff from 0.16.7 to 0.16.8 (#888)

1.20.0 (2026-09-25)
-------------------

- [docs] ``PSDImage.new()`` now records two limitations of the documents it
  builds: Photoshop cannot open one made at ``depth=32``, which lacks the
  ``hdrt`` block every 32-bit document carries, and mode ``"1"`` gets a depth-8
  ``BITMAP`` header where Photoshop writes depth 1 (#869, #873, #879)
- [ci] ``auto-tag`` now closes the matching release milestone once a release PR
  is merged (#859, #876)
- [fix] A pixel layer or mask added to a 16- or 32-bit document is stored at
  the document's depth rather than PIL's, so it no longer reads back empty.
  ``create_pixel_layer()``, ``PixelLayer.frompil()``, ``create_mask()`` and
  ``update_mask()`` were all affected; the layer still carries a PIL image's
  8 bits of precision, widened to the document's depth (#867, #874)
- [fix] A pixel layer moved between documents differing in bit depth, or
  between a PSD and a PSB, is re-encoded for the destination instead of being
  carried across in the source's packing, which decoded as wrong colours, NaN
  or a fully transparent layer. Other layer types are still not re-encoded on
  such a move (#867, #874)
- [fix] ``save()`` regenerates the preview in the document's own channels,
  depth and conventions rather than PIL's, so an edited 16- or 32-bit, spot,
  bitmap, indexed or profiled document is no longer written back malformed or
  in the wrong colours. Backwards-incompatible: a CMYK document saved with
  ``color=(0, 0, 0, 0)`` stored white and now stores full ink, the sense
  ``background_color`` documents (#866, #870)
- [fix] ``PSDImage.new(..., depth=32)`` no longer fills the document with
  NaN: a 32-bit channel holds floats, and the fill was packed as the integer
  ``0xffffffff``, which reads back as a quiet NaN (#866, #870)
- [fix] A structural edit to a 16- or 32-bit document -- ``remove()``,
  ``pop()``, ``clear()``, ``create_group()``, a cross-document move -- is no
  longer discarded on save: the rebuilt layer list now goes to the
  ``Lr16``/``Lr32`` block the reader takes it from (#861, #865)
- [fix] Adding, removing or reordering layers no longer drops the flag marking
  the merged image data's first alpha channel as the composite's transparency,
  so a reopened document keeps its alpha instead of coming back opaque. Saving
  an emptied document and reopening it still drops it, since a zero layer
  count on disk has no sign (#861, #865)
- [api] ``UnitFloat.unit``, ``UnitFloats.unit``, ``AlphaChannel.mode`` and
  ``SectionDividerSetting.blend_mode`` now convert and validate like the other
  enum-typed fields, so a wrong value raises ``ValueError`` where it was set
  rather than ``AttributeError`` at ``save()``, a ``struct`` error, or nothing.
  Backwards-incompatible: ``AlphaChannel(mode=99)`` used to write, and
  ``UnitFloat.unit`` is now annotated ``Unit | Enum`` (#852, #863)
- [fix] A layer taken out of a document by ``extend()``, ``append()`` or
  ``insert()`` is no longer written back into that document's file, so it
  stops appearing in two files at once (#841, #860)
- [fix] A vector path is filled with the exact area it covers instead of
  aggdraw's quarter-pixel dilation of it, and a combined path is filled by the
  even-odd rule PSD uses rather than a subpath at a time, so a subpath inside
  another cuts a hole instead of being swallowed. A ``force=True`` vector
  render loses half a pixel of width it never had, and holes reappear
  (#844, #856)
- [fix] A stroke effect is now measured from the mask's coverage rather than
  its half-opacity contour, as Photoshop does. A soft-edged layer -- feathered
  mask, gradient mask, soft brush -- takes the stroke across its whole body
  rather than a ring inside it. Hard-edged masks are unchanged, and only a
  pattern fill still needs scikit-image (#799, #849)
- [api] ``PSDImage.mark_updated()`` is now public and the private
  ``_mark_updated()`` is gone, so an edit this API cannot see -- through an
  effect's ``descriptor`` or any other low-level record -- can still tell the
  document to regenerate its preview on ``save()``, re-render on
  ``composite()``, and redraw vectors on ``Layer.composite()``, which moves
  pixels of its own (#831, #851)
- [api] An effect's reporting-only enums -- ``type``, ``position``,
  ``fill_type``, ``glow_type``, ``glow_source``, ``bevel_type``,
  ``bevel_style``, ``direction`` -- now return ``None`` where the descriptor
  does not say, instead of a fabricated default. ``blend_mode`` and
  ``opacity`` keep their defaults. Backwards-incompatible: a solid-colour
  ``Stroke.type`` answered ``b'Lnr '`` and now answers ``None`` (#831, #851)
- [api] ``Effects.scale`` returns 100.0 for a layer with no readable effects
  block, where it used to raise ``ValueError``. Backwards-incompatible for a
  caller that caught the raise to detect the block (#831, #851)
- [api] An effect's deprecated ``value`` property now warns with
  ``DeprecationWarning`` rather than logging at DEBUG, where no user saw it.
  Use ``descriptor`` instead. Backwards-incompatible for anyone running
  warnings as errors, where reading it now raises (#831, #851)
- [api] ``Layer.has_effects(enabled=False)`` now reports what the Photoshop
  fx list shows -- the same answer as ``len(layer.effects) > 0`` -- not
  whether an effects tagged block exists. Backwards-incompatible: it turns
  False on a layer whose block lists nothing (#318, #830, #831, #845)
- [api] ``Layer.effects`` is a live view, re-read on every access instead of
  frozen on the first. Backwards-incompatible: ``Effects.items`` hands out a
  fresh list, and two accesses no longer yield the same effect objects, so an
  effect held from one stops comparing equal to a later one (#831, #845)
- [docs] Document ``GroupMixin`` and the ``psd_tools.api.protocols``
  interfaces, which had no Sphinx anchor, so the annotations naming them --
  the return type of ``Layer.parent`` among them -- now render as links
  instead of plain text (#840, #848)
- [fix] ``GroupMixin.extend()`` now walks its argument once. A generator added
  nothing; ``dest.extend(src)`` kept only every other layer of ``src`` and lost
  the rest; ``g.extend(g)`` never terminated; and a layer mentioned twice in
  one call was added at two indices and saved that way. Such a layer now lands
  once, at the position of its last mention (#820, #839)
- [fix] ``PSDImage.create_group()`` no longer truth-tests ``layer_list``, which
  rejected an iterable that refuses a truth test, such as a multi-element NumPy
  array of layers (#820, #839)
- [api] ``NumericElement`` now delegates ``as_integer_ratio()`` and
  ``is_integer()`` to its value, so the ``statistics`` module works over
  float-valued descriptor values such as ``UnitFloat`` where it used to raise
  ``TypeError``, and ``Fraction()`` accepts one on Python 3.14. Neither member
  is part of the ``numbers`` protocol (#837, #838)
- [api] ``NumericElement`` and ``IntegerElement``, and so every descriptor
  value built on them, now register as ``numbers.Real`` / ``numbers.Integral``
  and implement the whole of that protocol. This is for runtime ``isinstance``
  only; it buys nothing for type annotations (#834, #835)
- [fix] Arithmetic between two elements, or with a non-float left operand, no
  longer raises ``TypeError``. ``UnitFloat`` coerces its ``value`` to ``float``
  again, and ``PixelAspectRatio`` compares equal to the value it holds and is
  hashable (#834, #835)
- [fix] Stop seeding a path-less layer's raster as fully covered when only a
  pen (stroke) is requested. The reveal-all fill-rule seed describes a fill,
  so a stroke over zero paths now comes back empty instead of covering the
  whole layer. **Rendering change**, only reachable where a stroke sits on a
  path-less reveal-all mask, which Photoshop does not author (#823, #832)
- [fix] Skip an effect psd-tools cannot read out of a layer's effects block --
  one whose effect class this version has no handler for, or a block that did
  not parse at all -- rather than raising. Such a file renders without that
  effect instead of not at all, where ``layer.effects`` and everything reached
  through it, ``repr(layer)`` included, used to raise (#828, #829)
- [fix] ``repr(layer)`` no longer raises when a layer's bounding box or
  effects block cannot be read, and the compositor no longer builds a debug
  message for every layer it visits when debug logging is off (#828, #829)
- [fix] Skip a stroke or overlay effect whose descriptor cannot be read
  instead of aborting the composite, and draw one whose position or paint type
  is missing as the unrecognised value it cannot be told apart from. Only
  reachable on files psd-tools did not write (#826, #827)
- [fix] Composite a layer whose bounding box falls outside the viewport when a
  stroke effect on it reaches back inside, instead of culling the layer and
  losing the stroke with it. **Rendering change** wherever a layer sits off
  the canvas, or off the box being composited, while its stroke does not
  (#815, #825)
- [fix] Stop a layer with no transparency channel from covering a viewport its
  own bounding box does not reach, which painted every pixel of that viewport
  opaque. Only reachable together with the stroke fix above, which is what
  lets such a layer be composited on a viewport it misses (#815, #825)
- [fix] Place a layer's vector stroke on the box being composited rather than
  on the document canvas, where it could land away from the shape it outlines
  or be clipped at the canvas edge. **Rendering change** for
  ``layer.composite()`` and ``composite(viewport=...)``; ``psd.composite()``
  is unaffected (#807, #822)
- [api] ``composite.vector.draw_stroke()`` takes a ``viewport`` to rasterize
  onto, defaulting to the document canvas as before (#807, #822)
- [fix] Hiding or showing a group now invalidates the cached bounding box of
  every group beneath it, not only of those above it. A nested group read
  before an ancestor was hidden kept the box it had while visible, so both its
  ``bbox`` and the viewport ``layer.composite()`` renders it on depended on the
  order they were first read. ``psd.composite()`` was not affected (#819, #821)
- [fix] Adding, moving or removing a layer now invalidates the cached bounding
  box of every group above it, and of the document. A group edited through
  ``append()``, ``extend()``, ``insert()``, ``remove()``, ``clear()``, ``pop()``
  or item assignment kept reporting the ``bbox`` it had before the edit, as did
  the group a layer was moved *out* of (#814, #818)
- [fix] Moving a layer between documents, or reparenting a group, now
  invalidates the cached bounding boxes *beneath* it as well as above: a
  vector-mask-only shape rescales its bounds to the destination canvas, and a
  reparented group's descendants no longer report the boxes they had under
  their old parent (#814, #818)
- [fix] Trace a stroke effect on a group from the group's own coverage,
  composited again on the box the stroke draws on, rather than from the
  compositor's clipped copy. **Rendering change** for a stroke on a group
  whose contents reach past the viewport being composited on, where the
  stroke followed that viewport's edge; the trace clips exactly as the
  composite does, artboards included (#808, #817)
- [fix] Composite a non-pass-through group on the box its contents paint
  rather than on the union of their bounding boxes, so a child's outset or
  centered stroke effect is no longer clipped away at the group's edge.
  **Rendering change** for such a group; an artboard still clips its contents
  to its frame, and ``group.composite()`` is unaffected, which is #797
  (#808, #816)
- [fix] Assigning to ``psd[i]`` or ``group[i]`` now replaces the layer at
  that index instead of inserting the new one and keeping both.
  **Behaviour change**; call ``insert()`` for the old behaviour. An
  out-of-range index raises ``IndexError`` instead of appending, and a slice
  raises ``TypeError`` on both assignment and deletion (#811)
- [fix] Trace a stroke effect from the layer's own coverage, not from the
  compositor's clipped copy of it. **Rendering change** for a layer that
  reaches off the canvas and for a ``composite(viewport=...)`` narrower than
  the layer, where the stroke followed the viewport edge; a vector mask now
  rasterizes on the box asked for, shifting anti-aliasing by up to 1/255
  (#804, #806)
- [api] ``composite.vector.draw_vector_mask()`` takes a ``viewport`` to
  rasterize onto, defaulting to the document canvas as before (#804, #806)
- [fix] Draw nothing for a stroke effect of size 0 rather than raising. Only
  a descriptor can carry one -- Photoshop's own UI will not author it (#805)
- [fix] Draw an inset stroke effect as a band too, anchored where Photoshop
  anchors it, and grant it the pixel of canvas it needs to find the layer's
  edge -- on a layer whose pixels filled its bounding box it drew nothing at
  all. **Rendering change** for any layer carrying an inset stroke (#799, #805)
- [fix] Draw outset and centered stroke effects as a band in the layer's
  distance field rather than a dilated edge, placing them where Photoshop does
  on a hard-edged layer and no longer quantizing the width to whole pixels.
  **Rendering change** for any layer carrying an outset or centered stroke; a
  soft-edged one may land slightly further from Photoshop than before
  (#799, #802)
- [fix] Draw any stroke effect Photoshop can author without scikit-image
  installed, as long as the fill is solid or a gradient. Pattern fills still
  need it (#799, #802, #803, #805)
- [fix] Trace every stroke effect from the layer. The second stroke on a layer
  outlined the first stroke instead of the layer, which left its own ring
  unpainted and painted over the first. **Rendering change** for a layer
  carrying more than one stroke effect (#798, #801)
- [fix] Draw a centered stroke effect at its full width. Every odd stroke size
  fell one pixel short on each side of the layer edge, because the dilation
  radius was truncated rather than rounded up. **Rendering change** for a layer
  carrying a centered stroke of odd size (#792, #796)
- [fix] Draw the part of an outset or centered stroke effect that falls outside
  the layer, rather than clipping it to the layer's bounding box -- on a layer
  whose pixels reach that box, the whole stroke was lost. **Rendering change**
  for any layer carrying an outset or centered stroke (#792, #795)
- [fix] Keep the 36 bytes Photoshop writes after a Hue/Saturation layer's six
  range records instead of dropping them on write. Affects you if you re-save a
  file whose Hue/Saturation layers were made by a recent Photoshop; without this
  fix the saved block would shrink from 136 bytes to 100 (#645, #794)
- [chore] Contributor tooling: ``CLAUDE.md`` is now the single source for the
  changelog categories, and the release skill's milestone sweep is bounded by
  the tag's timestamp rather than its date (#791, #800, #877, #878)
- [chore] Bump dependencies: ruff to 0.16.7, cibuildwheel to 4.2.1
  (#793, #809, #810, #843)

1.19.0 (2026-09-02)
-------------------

- [api] Annotate ``PhotoFilter.xyz`` as ``tuple[int, ...] | None`` rather than
  ``bool``, which it never returned -- a version 3 record holds three
  coordinates and a version 2 record leaves it ``None``. Type-checker output
  only; the runtime value is unchanged (#772, #787)
- [docs] Stop five docstrings rendering interpreted escape sequences. The
  ``psd_tools.compression.rle`` module docstring shipped a literal NUL byte and
  a mojibake ``ÿ`` where its example wrote ``\x00`` and ``\xff``, which
  ``help()`` rendered as such (#772, #787)
- [fix] Correct ``Soft Light``, ``Vivid Light`` and ``Hard Mix``, which
  disagreed with Photoshop in every colour mode, not only in CMYK where #189
  reported it. **Rendering change** wherever those three are used (#189, #784)
- [fix] Blend the six non-separable modes on a CMYK document the way Photoshop
  does, instead of collapsing every one of them to a constant. **Rendering
  change** for a CMYK document using ``Hue``, ``Saturation``, ``Color``,
  ``Luminosity``, ``Darker Color`` or ``Lighter Color`` (#781)
- [fix] Degrade those same six modes to ``Normal`` with a debug log on the
  documents Photoshop does not offer them on -- grayscale, duotone,
  multichannel, and any other width -- instead of raising or misreading the
  channels. The six functions in ``psd_tools.composite.blend`` gain an
  optional colour-mode argument from the new ``get_blend_func()``
  (#735, #746)
- [fix] Convert a single-channel *source* to the document's colour mode instead
  of replicating it, as #722 already did for a backdrop. Affects a one-channel
  source in a CMYK or Lab document (#749, #776, #777)
- [security] Size the ``max_alloc_bytes`` guard against what ``numpy()`` and
  ``topil()`` peak at rather than the array they return -- up to 3.7x the old
  estimate. Re-check a tuned budget -- ``max_alloc_bytes`` or
  ``$PSD_TOOLS_MAX_ALLOC_BYTES`` -- since it admits and rejects different
  documents in both directions (#767)
- [fix] Read and write a 1-bit (Bitmap mode) document at the row stride the
  format uses. ``numpy()`` and ``composite(ignore_preview=True)`` raised
  ``ValueError`` at most widths, and re-encoding sheared the image by a byte a
  row (#768)
- [fix] Return a 1-bit document the right way round; a set bit is black in
  Bitmap mode, so ``numpy()`` and ``composite()`` rendered every such document
  as its own negative (#768)
- [fix] Replace an undecodable 1-bit channel with black rather than raising
  ``RuntimeError``, as every other depth already did (#768)
- [fix] Give the ``max_alloc_bytes`` estimate a depth term, so a 1-bit document
  can no longer allocate eight times its budget (GHSA-8q6g-vjhf-jp8m).
  ``_safe_zlib_decompress()`` now enforces the ceiling it documents, and
  :py:func:`psd_tools.compression.decompressed_size_bound` is public. The
  depth-1 arithmetic itself is superseded later in this release, at source by
  #768 and on both image-data paths by #767 (#737, #769)
- [fix] Replace a failed channel with exactly the byte count it declares. The
  substituted black fill picked its PIL mode from the depth, so a 16-bit
  channel came back double-width (#737, #769)
- [fix] Split a pattern's alpha off by its slot layout rather than by its
  colour mode, so a multichannel-mode pattern composites instead of raising
  ``AssertionError`` -- as does any pattern storing fewer colour planes than
  its mode implies. Rendering is unchanged for every pattern layout in the
  corpus and in the patterns Photoshop ships (#741)
- [fix] Convert a CMYK fill descriptor through ink space, so it no longer
  renders black on every non-CMYK document. A CMYK document was unaffected
  (#763, #765)
- [fix] Clamp a fill descriptor's colour components, so an out-of-range value
  saturates instead of corrupting anything that blends it first -- a layer
  effect, a partial alpha, an anti-aliased edge. Hue still wraps, being an
  angle, and :py:func:`psd_tools.color_convert.hsb_to_rgb` is now total
  (#757, #764)
- [fix] Read a 32-bit document with transparency through
  :py:meth:`~psd_tools.PSDImage.numpy` and
  :py:func:`psd_tools.composite.composite`, which raised ``ValueError:
  assignment destination is read-only``. Costs one extra array on 32-bit
  documents, matching the other depths; ``topil()`` was unaffected (#738)
- [fix] Convert a scalar backdrop to the document's colour mode instead of
  broadcasting it; a per-channel sequence is still passed through as given. On
  a Lab document this was the default backdrop, and on CMYK any scalar but
  ``1.0`` was an over-inked build (#753)
- [fix] Stop ``composite()`` shifting both chroma planes of a Lab document by
  128, which affected every Lab document and disagreed with ``topil()`` on the
  same file. ``numpy()`` was never affected (#759)
- [fix] Size and interpret a colour-noise gradient from the document rather
  than its descriptor. It raised ``AssertionError`` on any document that is not
  three channels, and rendered an HSB or Lab gradient's colours wrongly
  everywhere. No gradient that rendered correctly changed value (#730, #758)
- [fix] Read an HSB fill colour's hue as degrees rather than dividing by 300,
  so every non-zero hue is no longer rotated and hue 360 no longer renders
  white (#754)
- [fix] Convert a Lab fill colour across colour modes instead of passing the
  numbers through, in both directions. ``psd_tools.color_convert`` gains
  :py:func:`~psd_tools.color_convert.lab_to_rgb` and
  :py:func:`~psd_tools.color_convert.rgb_to_lab` (D50, Bradford-adapted sRGB)
  and a reference page. **Backwards incompatible** in what it renders, for two
  cases no Photoshop file can contain (#743, #752)
- [fix] Read a Lab fill colour with the right divisor for each component --
  all three were divided by 255 -- which was out by up to 155/255. Affects
  fills authored with a Lab colour on a Lab document, which is how Pantone and
  other book colours arise (#743)
- [fix] Convert rather than replicate when a single-channel canvas is widened
  to a CMYK or Lab document. CMYK now transforms through the document's
  embedded ICC profile, falling back to the K-only formula when there is none;
  RGB is unchanged and multichannel keeps replicating. Reachable through a
  grayscale pattern fill (#722)
- [fix] Stop cross-mode fills writing ink-space CMYK into an inverted canvas: a
  white fill on a CMYK document composited to solid black. Affects fills
  authored from an RGB, grayscale, HSB or Lab descriptor.
  ``psd_tools.color_convert`` is unchanged, its ink-space contract being public
  API (#747)
- [fix] Let a per-channel colour be set on a multichannel document, and make
  ``PSDImage.new("MULTICHANNEL", ...)`` satisfiable; the validator demanded 64
  components (#731, #742)
- [fix] Size a fill from the document rather than its descriptor, so a colour
  class that does not match the document's mode no longer fires the
  compositor's width assertion -- or, for HSB, raises ``ValueError`` on every
  mode but RGB and CMYK. No colour that already rendered changed value
  (#730, #742)
- [fix] Stop ``composite_pil()`` declaring a PIL mode its pixel array does not
  match. Multichannel and bitmap documents came back garbled, and bitmap, CMYK
  and Lab raised under ``force`` -- ``force=True`` on CMYK now returns the same
  ``"RGBA"`` as ``force=False``. Dropped channels are now warned about; use
  :py:func:`psd_tools.composite.composite` to keep them. Also removes the
  ``Image.fromarray()`` spelling Pillow removes in 13 (#729)
- [fix] Correct pass-through group compositing when the group opacity is below
  255. The group's contribution was blended against the backdrop twice, so the
  output varied with nesting depth (#703, #706)
- [fix] Detect the real user mask header from the channel list rather than by
  record length alone, so ``user_mask_density``, ``user_mask_feather``,
  ``vector_mask_density`` and ``vector_mask_feather`` no longer return ``None``
  for affected files (#693, #704)
- [fix] Report ``(0, 0)`` from ``LayerRecord.channel_sizes()`` for a mask
  channel whose record carries no mask block, instead of raising
  ``AttributeError`` -- reachable only from a malformed record.
  ``LayerRecord.mask_data`` is annotated ``MaskData | None``, not ``object``
  (#705)
- [fix] Accept every scalar spelling of the composite backdrop; ``color=1`` and
  ``color=np.float32(1.0)`` raised ``TypeError`` (#708, #709)
- [fix] Recognise a transparent backdrop given as a NumPy scalar, a 0-d array,
  or a per-pixel array of zeros, which was treated as opaque and whitened every
  uncovered pixel (#708)
- [fix] Reject a multi-channel backdrop ``alpha``, which reached
  ``composite_pil()`` and built an image of the wrong width (#708)
- [fix] Composite over a single-channel backdrop array in a multi-channel
  document; one with no source layer to apply kept a one-channel canvas and
  raised (#710)
- [fix] Reject a backdrop whose channel count is neither 1 nor the document's,
  rather than surfacing a NumPy broadcast error from inside the blend
  arithmetic (#710)
- [fix] Composite a multichannel document, with layers or without.
  ``EXPECTED_CHANNELS`` reports 64 -- the format's maximum, not the file's
  count -- so the canvas was built 64 wide and raised. ``PSDImage.composite()``
  still keeps only the first spot channel (#708, #720)
- [fix] Never let the ``max_alloc_bytes`` estimate in ``composite()`` fall
  below the canvas it guards; an indexed document's was under-counted
  threefold. May reject a document a very tight budget previously admitted
  (#720, #732)
- [fix] Never let the ``max_alloc_bytes`` estimate in ``numpy()`` fall below
  the array it guards, for the same indexed-palette reason, and stop it
  over-estimating ``numpy("mask")`` and ``numpy("shape")``. May reject an
  8-bit indexed document a very tight budget previously admitted (#732)
- [fix] Composite duotone documents at their stored single grayscale channel
  rather than the ``EXPECTED_CHANNELS`` ink count of 2. ``composite()``
  returned a channel of copied backdrop, ``composite(force=True)`` returned
  wrong pixels, and seven blend modes raised ``IndexError`` (#733)
- [fix] Read the alpha channel of a duotone document as alpha; it was returned
  as colour data from ``numpy("color")`` while ``has_transparency()`` reported
  ``False``. No fixture has this shape (#733)
- [api] ``PSDImage.new("DUOTONE", ...)`` now accepts a colour, having rejected
  every sequence. **Backwards incompatible**: a per-channel
  ``background_color`` on a duotone document takes one component instead of
  two -- pass ``(0.5,)`` or a scalar. The second was inert (#733)
- [api] Widen the ``color`` parameter of ``composite()``, ``composite_pil()``,
  ``Layer/Group/Artboard/PSDImage.composite()``, ``LayerProtocol`` and
  ``PSDProtocol`` from ``tuple[float, ...]`` to ``Sequence[float]``, matching
  what is accepted at runtime. **Backwards incompatible**: a per-channel
  backdrop whose length disagrees with the colour mode now raises
  ``ValueError`` instead of being silently reduced to its first channel (#708)
- [fix] Apply a pattern overlay effect to a single-channel layer in a
  multi-channel document, which was rejected with ``AssertionError:
  Inconsistent pattern channels.`` (#711)
- [fix] Apply a stroke layer effect to a layer that has no mask, which raised
  ``AttributeError: 'float' object has no attribute 'shape'``. Reachable for a
  fill layer with no vector mask (#711)
- [fix] Implement Knockout compositing, previously rendered as if the setting
  were absent, and distinguish shallow from deep via the new
  ``psd_tools.constants.Knockout`` enum. **Backwards incompatible**: documents
  combining Knockout with a fill opacity below 100% render differently (#707)
- [chore] Bump dependencies: ruff to 0.16.4, mypy to 2.3.1, pre-commit to
  4.6.2, cibuildwheel to 4.2.0, tornado to 6.5.8; relock scikit-image to
  0.26.0 for Python 3.11+ (#696, #698, #699, #700, #701, #702, #780)

1.18.0 (2026-08-07)
-------------------

- [security] Confine external smart object reads to a directory by default; add ``trust_full_path`` opt-in to restore the previous behaviour (GHSA-r6c8-3pw3-m54g)
- [chore] Bump dependencies: ruff to 0.16.0, mypy to 2.3.0, pillow to 12.3.0, typing-extensions to 4.16.0, pre-commit to 4.6.1, cibuildwheel to 4.1.1, actions/stale to 11

1.17.4 (2026-06-24)
-------------------


- [security] Guard against oversized memory allocation from failed channel
  decompression (CWE-789, related to GHSA-8q6g-vjhf-jp8m)
- [api] Add ``max_alloc_bytes`` parameter to ``PSDImage.open()`` for an
  opt-in per-document allocation budget cap

1.17.3 (2026-06-22)
-------------------

- [security] Guard against uncontrolled memory allocation via crafted PSD canvas dimensions (GHSA-8q6g-vjhf-jp8m, #676)
- [fix] Fix VirtualMemoryArray dimension computation for patterns (#672)
- [fix] Fix smart object blank filetype field handling (#663)
- [chore] Bump ruff to 0.15.18, pytest to 9.1.1, actions/checkout to v7

1.17.2 (2026-06-04)
-------------------

- [fix] Disable Limited API for Windows Cython extension (#661)
- [chore] Bump ruff from 0.15.14 to 0.15.15 (#659)

1.17.1 (2026-05-27)
-------------------

- [security] Fix path traversal in ``SmartObject.save()`` and ``open()`` (GHSA-2rmg-vrx8-9j2f, #657)
- [chore] Bump ruff to 0.15.14, mypy to 2.1.0

1.17.0 (2026-05-11)
-------------------

- [composite] Add Hue/Saturation adjustment layer composite algorithm (#646)
- [fix] Fix float32 safety in Hue/Saturation composite algorithm (#646)
- [refactor] Use ``IO[bytes]`` instead of ``BinaryIO`` throughout the codebase (#647)
- [fix] Fix mypy 2.0 strict-bytes errors in ``rle.py``
- [ci] Migrate pre-commit hooks to uv-local runners; expand ruff and mypy scope (#650)
- [chore] Bump mypy to 2.0.0, ruff to 0.15.12, pre-commit to 4.6.0

1.16.0 (2026-04-24)
-------------------

- [composite] Add adjustment layer compositing support and fix pass-through compositing logic (#628)
- [fix] Fix fallback logic and density computation for user masks
- [refactor] Refactor composite subpackage for type safety and stability (#640)
- [docs] Update README and usage docs to reflect adjustment layer compositing support
- [chore] Bump ruff to 0.15.11, mypy to 1.20.1

1.15.0.post1 (2026-04-14)
--------------------------

- [ci] Fix release packaging: version.py was not bumped in the v1.15.0 release PR, causing wheels to be built with the wrong version

1.15.0 (2026-04-14)
-------------------

- [api] Add ``layer_sized`` option to ``Mask.topil()`` for correct rendering of inverted masks (#622, fixes #389)
- [fix] Graceful fallback for zero-length channel data (#621, fixes #398)
- [fix] Make artboard background color color-mode aware (#620, fixes #395)
- [fix] Normalize color space in composite paint to fix mixed-colorspace stroke error (#618, fixes #397)
- [fix] Compute ``VectorMask.bbox`` from full Bézier curve extent, not just anchors (#613)
- [refactor] Extract color conversion math into ``psd_tools.color_convert`` module (#630)
- [docs] Fix misleading ``ImageResource`` signature docstring (#624, fixes #375)
- [ci] Add Python 3.14 free-threaded (cp314t) wheel support (#633)
- [ci] Automate release tagging via ``pull_request`` closed event (#611)
- [ci] Add stale issue/PR workflow (#615)
- [chore] Bump pytest to 9.0.3, ruff to 0.15.10, actions/checkout to v6 (#625, #626, #627)

1.14.3 (2026-04-10)
-------------------

- [security] Upgrade Pygments to 2.20.0 to resolve ReDoS vulnerability (#609)
- [fix] Don't add ``USER_LAYER_MASK`` when PSD mode already carries transparency (#608)
- [chore] Bump Pillow from 12.1.1 to 12.2.0, mypy to 1.20.0, ruff to 0.15.9

1.14.2 (2026-03-19)
-------------------

- [fix] Detect transparency from negative ``layer_count`` in preview path (#595)

1.14.1 (2026-03-17)
-------------------

- [fix] Preserve alpha channel when compositing from layers (#593, fixes #592)
- [chore] Bump ruff from 0.15.4 to 0.15.6, pypa/cibuildwheel from 3.3.1 to 3.4.0

1.14.0 (2026-03-03)
-------------------

- [api] Add ``PSDImage.background_color`` property for reading and writing document background color (#586)
- [api] Add high-level typesetting API for ``TypeLayer`` text manipulation (#579)
- [fix] Update contributing link from master to main branch (#580)
- [chore] Bump sphinx-rtd-theme from 3.0.2 to 3.1.0, ruff from 0.15.2 to 0.15.4
- [ci] Bump actions/upload-artifact from 6 to 7, actions/download-artifact from 7 to 8

1.13.1 (2026-02-27)
-------------------

- [psd] Fix ``TransferFunction`` curve values parsed as unsigned instead of signed shorts (#577)
- [psd] Handle truncated ``MaskParameters`` data gracefully (#574, fixes #573)
- [refactor] Drop Python <3.11 typing compatibility guards (#575)
- [docs] Improve mask module documentation and index layout (#576)

1.13.0 (2026-02-26)
-------------------

- [api] Add ``Layer.sheet_color`` property for reading and writing Photoshop layer color labels (#546)
- [api] Add ``Layer.create_mask()``, ``remove_mask()``, and ``update_mask()`` for pixel mask CRUD operations (#568)
- [api] Auto-create layer masks from alpha channel in ``PixelLayer.frompil()`` (#568)
- [api] Add ``Mask.disabled`` setter for toggling layer mask visibility (#568)

1.12.2 (2026-02-24)
-------------------

- [api] Fix bbox to exclude clipping layers by default; add ``include_clipping`` parameter to ``Group.extract_bbox()`` (#566, fixes #547)
- [api] Fix UTF-16 surrogate pair handling for emoji in text layers (#551)
- [security] Fix compression security issues (GHSA-24p2-j2jr-386w) (#549)
- [ci] Fix least-privilege permissions in CI workflows (#550)
- [ci] Add pre-commit hooks for linting, formatting, and type checking (#552)
- [ci] Add Dependabot configuration for automated dependency updates (#555)
- [dev] Extend mypy and ruff coverage to the tests directory (#554)
- [docs] Clean up developer setup documentation (#553)
- [chore] Bump Pillow from 11.3.0 to 12.1.1 (#563)
- [chore] Bump attrs, ipykernel, mypy, pytest, and various GitHub Actions

1.12.1 (2025-12-05)
-------------------

- [api] Fix preview image mode when saving PSD files (#542)
- [packaging] Upgrade aggdraw to >=1.4.1 for Python 3.14 Windows support (#543)

1.12.0 (2025-11-17)
-------------------

- [packaging] Make composite dependencies optional via ``psd-tools[composite]`` extra (#525)
- [api] Lazy-load advanced composite features (vector masks, gradients, effects) to avoid importing optional dependencies unless needed
- [api] Basic numpy-based compositing works without ``scipy``, ``scikit-image``, or ``aggdraw``
- [api] Composite functionality raises ``ImportError`` with installation instructions only when advanced features are used
- [api] Handle missing composite dependencies gracefully in ``PSDImage.save()`` (#532)
- [packaging] Move ``aggdraw``, ``scipy``, and ``scikit-image`` to optional dependencies
- [packaging] Keep ``numpy`` as core dependency for raw pixel data access
- [refactor] Move ``PSD`` class to dedicated ``document`` module (#530)
- [refactor] Reorganize composite module structure and add type safety (#524)
- [refactor] Split utils module into registry and bin_utils (#537)
- [refactor] Create shared API utils module (#538)
- [refactor] Improve type annotations and standardize imports (#539)
- [api] Add comprehensive type annotations to psd_tools package (#536)
- [tests] Add comprehensive type annotations to test suite (#534, #535)
- [tests] Add CI testing without composite dependencies (#533)
- [docs] Enhance package and module docstrings with comprehensive documentation (#531)
- [docs] Update installation instructions for optional composite support (#527)
- [docs] Convert README to Markdown (#527)
- [ci] Fix CI status badge in README (#523)
- [ci] Fix ReadTheDocs build by adding Self import fallback
- [ci] Fix Python 3.10 mypy compatibility (#526)
- [chore] Remove unused deprecated decorator (#529)
- [chore] Remove redundant MANIFEST.in file (#528)

**Breaking change**: Users who rely on advanced composite features (vector masks, gradient fills,
pattern fills, stroke effects) must now install with ``pip install 'psd-tools[composite]'`` or
install the optional dependencies separately. Basic pixel layer compositing continues to work
with just numpy. This change enables support for Python 3.14 on Windows and other platforms
where composite dependencies may not be available.

1.11.1 (2025-11-17)
-------------------

- [ci] Disable Python 3.14 on Windows due to aggdraw unavailability (#521)

1.11.0 (2025-11-09)
-------------------

- [api] Add public APIs for layer and group creation (#517)
- [api] Type safety improvements (#516)
- [api] Refactor ``psd_tools.api`` import dependencies (#515)
- [api] Fix group blend mode returning None (#514)
- [dev] Add Claude Code support (#511)
- [api] Add type annotation to more APIs (#509, #510, #512)
- [api] Add ``fill_opacity`` and ``reference_point`` attributes (#507, #508)
- [psd] Improve pretty print of Subpath (#506)

1.10.13 (2025-10-02)
--------------------

- [docs] Fix incorrect method name in the usage (#504)
- [api] Fix updated status flag (#503)
- [api] Add tree traversal API (#502)
- [psd] Fix crash when reading malformed Levels record (#501)

1.10.12 (2025-09-25)
--------------------

- [api] Drop docopt dependency (#498)
- [api] Remove unused imports (#497)
- [api] Fix stacked clip layer handling (#496)

1.10.11 (2025-09-24)
--------------------

- [tests] Drop python2 compatibility code (#494)
- [api] Fix clip layer handling (#493)
- [psd] Workaround CAI tagged block reconstruction (#492)

1.10.10 (2025-09-18)
--------------------

- [api] Fix clipping with stroke composite (#489)
- [ci] Fix documentation build (#486, #487)
- [ci] Introduce ABI3 wheels (#483, #485)
- [api] Fix PyCMSError in composite (#484)
- [api] Fix ImageMath deprecation warning (#482)

1.10.9 (2025-08-07)
-------------------

- [psd] Allow linked layer version 8 (#476)

1.10.8 (2025-06-06)
-------------------

- [ci] Update CI configuration (#471)
- [psd] Workaround levels adjustment layer parsing (#470)
- [psd] Support CAI, GenI, OCIO tagged blocks (#469)

1.10.7 (2025-02-25)
-------------------

- [psd] Fix missing gradient method (#465)

1.10.6 (2025-02-18)
-------------------

- [security] Update pillow dependency (#462)

1.10.5 (2025-02-18)
-------------------

- [security] Update pillow dependency (#461)

1.10.4 (2024-11-25)
-------------------

- [api] Allow Path objects for PSDImage open (#452)

1.10.3 (2024-11-20)
-------------------

- [psd] Fix data corruption by irregular OSType (#449)
- [api] Add type annotation to the high-level APIs (#448)


1.10.2 (2024-10-23)
-------------------

- [api] Add channel info via DisplayInfo (#443)
- [api] Support layer locking (#442)


1.10.1 (2024-10-10)
-------------------

- [api] Fix artboard creation (#438)
- [api] Fix layer conversion issue (#435)

1.10.0 (2024-09-26)
-------------------

- [api] Support basic layer structure editing (#428)
- [api] Drop deprecated compose module (#432)

1.9.34 (2024-07-01)
-------------------

- [api] Support text type property (#419)
- [psd] Improve RLE decoding error handling (#417)

1.9.33 (2024-06-14)
-------------------

- [psd] Raise IO error instead of assertion (#413)
- [api] Add a new property to SmartObject: transform_box (#412)
- [ci] Migrate code formatter to ruff (#408)

1.9.32 (2024-05-01)
-------------------

- [psd] Fix incorrect group divider handling (#399)

1.9.31 (2024-02-26)
-------------------

- [psd] Reworked packbits/rle algorithms (#392)

1.9.30 (2024-01-06)
-------------------

- [ci] Fix missing pyx file in sdist (#386)

1.9.29 (2024-01-04)
-------------------

- [ci] Update CI configuration (#383)
- [dev] Migrate the builder to pyproject.toml
- [dev] Update linter and formatter to pysen
- [dev] Deprecate tox
- [psd] Add new color sheet (#380)
- [psd] Fix transparency check (#370)

1.9.28 (2023-07-04)
-------------------

- [psd] Add alternate 8ELE signiture for 8BIM tagged block (#367)

1.9.27 (2023-06-27)
-------------------

- [composite] Fix regression by #361 (#364)

1.9.26 (2023-06-21)
-------------------

- [composite] Read HSB colors in RGB and CMYK color modes (#361)
- [ci] Update CI configuration (#362)

1.9.25 (2023-06-19)
-------------------

- [composite] Fix hue, sat, and vivid light (#359)

1.9.24 (2023-01-17)
-------------------

- [psd] Support float RGB values (#350)
- [psd] Workaround stroke class ID (#346)
- [ci] Update CI configuration (#347)
- [composite] Fix group clipping (#336)

1.9.23 (2022-09-26)
-------------------

- [api] Add bbox invalidation when toggling layer visibility (#334)

1.9.22 (2022-09-09)
-------------------

- [psd] Add support for v3 gradient map adjustment layer (#330)


1.9.21 (2022-06-18)
-------------------

- [api] Fix incorrect has_effects behavior (#322)
- [composite] Improve blending numerical stability (#321)
- [composite] Improve non-RGB modes and transparency (#319, @Etienne-Gautier)
- [psd] Workaround assertion error in broken file (#320)

1.9.20 (2022-05-16)
-------------------

- [ci] Update CI configuration (#313 #314)
- [composite] Fix composite errors (#312)
- [psd] Suppress vowv tagged blocks (#306)

1.9.19 (2022-04-15)
-------------------

- [composite] Fix rasterized shape composite (#301 #302)

1.9.18 (2021-08-20)
-------------------

- [api] Fix missing effect attributes (#284)
- [package] Support additional platforms (i686, aarch64, universal2, win32)
- [package] Drop py36 support

1.9.17 (2021-01-15)
-------------------

- [api] Fix incorrect fill layer parse (fix #254)

1.9.16 (2020-09-24)
-------------------

- [package] Drop py27 and py35 support
- [psd] Workaround Enum bug (fix #241)
- [composite] Fix transparency issue (fix #242)
- [composite] Fix mask disable flag (fix #243)
- [api] Add workaround for creating PSB (fix #246)
- [api] Fix incorrect adjustment parse (fix #247)

1.9.15 (2020-07-17)
-------------------

- [composite] Fix ignored clip layers for groups.
- [composite] Fix out-of-viewport stroke effect.

1.9.14 (2020-07-10)
-------------------

- [api] Bugfix for PSDImage composite layer_filter option.
- [api] Bugfix for transparency and alpha distinction.
- [psd] Rename COMPOSITOR_INFO.
- [composite] Fix stroke effect target shape.

1.9.13 (2020-05-25)
-------------------

- [api] Bugfix for PSDImage init internal.

1.9.12 (2020-05-20)
-------------------

- [psd] Bugfix for CurvesExtraMarker read.

1.9.11 (2020-05-01)
-------------------

- [composite] Fix layer check.

1.9.10 (2020-04-21)
-------------------

- [psd] Fix engine data parser.

1.9.9 (2020-03-30)
------------------

- [composite] Fix stroke effect argument.

1.9.8 (2020-03-18)
------------------

- [composite] Fix incorrect fill opacity handling in compositing.
- [composite] Fix incorrect alpha for patterns.

1.9.7 (2020-03-17)
------------------

- [composite] Fix path operation for merged components.
- [composite] Fix vector mask compositing condition.

1.9.6 (2020-03-16)
------------------

- [composite] Fix incorrect alpha channel handling in composite.

1.9.5 (2020-03-11)
------------------

- [api] Add ignore_preview option to `PSDImage.composite`.
- [composite] Improve stroke effect composition for vector masks.
- [composite] Avoid crash when there is an erroneous subpath.
- [composite] Workaround possible divide-by-zero warn in stroke composition.
- [composite] Fix incorrect pattern transparency handling.
- [composite] Fix ignored effects in direct group composition.
- [composite] Fix incorrect opacity handling for clip layers.

1.9.4 (2020-03-11)
------------------

- [compression] Security fix, affected versions are 1.8.37 - 1.9.3.

1.9.3 (2020-03-10)
------------------

- [composite] Fix memory corruption crash for pattern data in PSB files.
- [psd] Add image data pretty printing.

1.9.2 (2020-03-03)
------------------

- [psd] Add missing resource ID.
- [psd] Fix pretty printing regression.
- [psd] Fix big tag key for linked layers.
- [psd] Support frgb tag.
- [psd] Support sgrp metadata key.
- [psd] Support patt tag.
- [psd] Workaround unknown engine data.

1.9.1 (2020-02-28)
------------------

- [psd] Minor bugfix.

1.9.0 (2020-02-26)
------------------

- [composite] Implement NumPy-based compositing functionality.
- [composite] Support blending modes other than dissolve.
- [composite] Support blending in RGB, CMYK, Grayscale.
- [api] Introduce NumPy array export method.
- [api] Drop deprecated methods from v1.7.x such as `as_PIL`.
- [api] Deprecate `compose` method.
- [compression] Rename packbits to rle.
- [compression] Improve RLE decode efficiency.
- [tests] Additional compositing tests.

1.8.38 (2020-02-12)
-------------------

- [composer] fix crash when gradient fill is in stroke.

1.8.37 (2020-02-07)
-------------------

- [compression] Remove packbits dependency and introduce cython implementation.
- [deploy] Move CI provider from Travis-CI to Github Actions.
- [deploy] Start distributing binary wheels.

1.8.36 (2019-12-26)
-------------------

- [psd] add safeguard for malformed global layer mask info parser.

1.8.35 (2019-12-26)
-------------------

- [api] remove duplicate `has_mask()` definition.
- [composer] fix empty effects check.

1.8.34 (2019-11-28)
-------------------

- [api] fix `compose()` arguments.
- [psd] fix attrs version dependency.

1.8.33 (2019-11-28)
-------------------

- [api] add `include_invisible` option to `Group.extract_bbox`.
- [psd] fix deprecated attrs api.


1.8.32 (2019-11-28)
-------------------

- [psd] fix 16/32 bit file parsing bug introduced in 1.8.17.

1.8.31 (2019-11-27)
-------------------

- [psd] bugfix reading psb.
- [psd] bugfix reading slices resource.
- [security] update dependency to pillow >= 6.2.0.

1.8.30 (2019-09-24)
-------------------

- [psd] workaround for reading less-than-4-byte int in malformed psd files.

1.8.29 (2019-09-10)
-------------------

- [composer] fix vector mask bbox in composition.

1.8.28 (2019-09-09)
-------------------

- [api] fix `Effects.__repr__()` when data is empty.

1.8.27 (2019-08-29)
-------------------

- [api] accept encoding param in `PSDImage.open` and `PSDImage.save`.
- [deploy] bugfix travis deployment condition.


1.8.26 (2019-08-28)
-------------------

- [composer] support group mask.

1.8.25 (2019-08-07)
-------------------

- [api] change return type of `PSDImage.color_mode` to enum.
- [api] support reading of bitmap color mode.
- [api] support channel option in `topil()` method.

1.8.24 (2019-07-25)
-------------------

- [composer] experimental support of commutative blending modes.

1.8.23 (2019-06-24)
-------------------

- [composer] fix clipping on alpha-less image;
- [composer] fix stroke effect for flat plane;
- [composer] workaround for insufficient knots;
- [composer] fix for custom color space.

1.8.22 (2019-06-19)
-------------------

- fix pass-through composing bug;
- fix alpha blending in effect;
- fix vector mask composition;
- experimental support for shape stroke;
- experimental support for stroke effect.

1.8.21 (2019-06-18)
-------------------

- change effect property return type from str to enum;
- improve gradient quality;
- support fill opacity and layer opacity;
- add tmln key in metadata setting.

1.8.20 (2019-06-13)
-------------------

- support gradient styles.

1.8.19 (2019-06-11)
-------------------

- fix broken `psd_tools.composer.vector` module in 1.8.17;
- experimental support for color noise gradient;
- bugfix for clip masks;
- bugfix for CMYK composing.

1.8.17 (2019-06-05)
-------------------

- move `psd_tools.api.composer` module to `psd_tools.composer` package;
- support 19 blending modes in composer;
- support fill opacity;
- fix image size when composing with masks;
- rename `TaggedBlockID` to `Tag`;
- rename `ImageResourceID` to `Resource`;
- add `bytes` mixin to `Enum` constants;
- replace `Enum` keys with raw values in `psd_tools.psd.base.Dict` classes.

1.8.16 (2019-05-24)
-------------------

- fix broken group compose in 1.8.15;
- fix missing pattern / gradient composition in vector stroke content.

1.8.15 (2019-05-23)
-------------------

- coding style fix;
- fix `compose()` bbox option.

1.8.14 (2019-04-12)
-------------------

- add dependency to aggdraw;
- support bezier curves in vector masks;
- support path operations;
- fix `compose(force=True)` behavior;
- fix default background color in composer;
- improve pattern overlay parameters support;
- fix gradient map generation for a single stop.

1.8.13 (2019-04-05)
-------------------

- fix engine_data unknown tag format;
- fix compose for extra alpha channels;
- workaround for pillow 6.0.0 bug.

1.8.12 (2019-03-25)
-------------------

- add apply_icc option in pil io.

1.8.11 (2019-03-14)
-------------------

- introduce terminology module;
- reduce memory use in read;
- add main testing.

1.8.10 (2019-02-27)
-------------------

- fix PSB extn key size bug.

1.8.9 (2019-02-21)
------------------

- documentation updates;
- introduce `Artboard` class.

1.8.8 (2019-02-20)
------------------

- revert package name to `psd_tools`;
- prepare merging to the main repo.

1.8.7 (2019-02-15)
------------------

- minor bugfix.

1.8.6 (2019-02-14)
------------------

- change _psd pointer in PSDImage;
- add version property;
- support fill effects in composer.

1.8.5 (2019-02-05)
------------------

- change tagged block/image resource singleton accessor in user API;
- add documentation on iterator order;
- fix export setting 1 big key config;
- fix computer info big key config.

1.8.3 (2019-02-01)
------------------

- add channel size checking in topil;
- add mlst metadata decoding;
- fix key collision issue in descriptor;
- performance improvement for packbit encoding/decoding;
- drop cython dependency in travis config;
- implement thumbnail, is_group, and parent methods in PSDImage.

1.8.0 (2019-01-24)
------------------

- major API changes;
- package name changed to `psd_tools2`;
- completely rewritten decoding subpackage `psd_tools2.psd`;
- improved composer functionality;
- file write support;
- drop cython compression module and makes the package pure-python;
- drop pymaging support.

1.7.30 (2019-01-15)
-------------------

- composer alpha blending fix;
- documentation fix.

1.7.28 (2019-01-09)
-------------------

- support cinf tagged block.

1.7.27 (2018-12-06)
-------------------

- add missing extra image resource block signatures.

1.7.26 (2018-12-03)
-------------------

- move psd_tools tests under tests/psd_tools.

1.7.25 (2018-11-27)
-------------------

- fix alpha channel visibility of composed image.

1.7.24 (2018-11-21)
-------------------

- fix unit rectangle drawing size.


1.7.23 (2018-11-20)
-------------------

- fix ignored visibility in bbox calculation.

1.7.22 (2018-10-12)
-------------------

- drop py34 support;
- fix tobytes deprecation warning.

1.7.21 (2018-10-10)
-------------------

- fix gradient descriptor bug.

1.7.20 (2018-10-09)
-------------------

- fix coloroverlay bug;
- fix gradient angle bug;
- fix curves decoder bug.

1.7.19 (2018-10-02)
-------------------

- fix descriptor decoder.

1.7.18 (2018-09-26)
-------------------

- add shape rendering in `compose()`;
- add grayscale support.

1.7.17 (2018-09-21)
-------------------

- fix `has_pixel()` condition.

1.7.16 (2018-08-29)
-------------------

- fix fill opacity in `compose()`;
- workaround for broken `PrintFlags`.

1.7.15 (2018-08-28)
-------------------

- fix color overlay issue in `compose()`.

1.7.14 (2018-08-24)
-------------------

- fix `verbose` arg for python 3.7 compatibility.

1.7.13 (2018-08-10)
-------------------

- fix `has_pixel()` for partial channels;
- support color overlay in `compose()`.

1.7.12 (2018-06-25)
-------------------

- fix mask rendering in compose (Thanks @andrey-hider and @nkato).

1.7.11 (2018-06-11)
-------------------

- unicode bugfixes.

1.7.10 (2018-06-06)
-------------------

- fix descriptor decoding errors;
- minor bugfixes.

1.7.9 (2018-06-05)
------------------

- fix UnicodeError in exif;
- workaround for irregular descriptor name;
- add undocumented `extn` tagged block decoding;
- move duplicated icc module to subpackage;
- support PIL rendering with extra alpha channels.

1.7.8 (2018-05-29)
------------------

- update documentation;
- fix PEP8 compliance;
- rename merge_layers to compose.

1.7.7 (2018-05-02)
------------------

- fix white background issue in `as_PIL()`.

1.7.6 (2018-04-27)
------------------

- add quality testing;
- fix disabled mask.

1.7.5 (2018-04-25)
------------------

- fix `has_mask()` condition;
- add mask composition in `merge_layers()`;
- fix mask display.

1.7.4 (2018-03-06)
------------------

- fix infinity loop in `print_tree()`.

1.7.3 (2018-02-27)
------------------

- add vector origination API;
- fix shape and vector mask identification;
- change enum name conversion;
- update docs.

1.7.2 (2018-02-14)
------------------

- add adjustments API;
- add mask API;
- bugfix for tagged_blocks decoders.

1.7.1 (2018-02-08)
------------------

- add mask user API;
- add layer coordinate user API;
- add vector mask and vector stroke API;
- cleanup user API;
- add automatic descriptor conversion.


1.7.0 (2018-01-25)
------------------

- cleanup user API organization;
- remove json encoder api;
- make cli a package main.

1.6.7 (2018-01-17)
------------------

- workaround for anaconda 2.7 pillow;
- bbox existence checkf.

1.6.6 (2018-01-10)
------------------

- experimental clipping support in `merge_layer()`;
- revert `as_PIL()` in `AdjustmentLayer`.

1.6.5 (2017-12-22)
------------------

- Small fix for erroneous unicode path name

1.6.4 (2017-12-20)
------------------

- Add `all_layers()` method;
- Add `_image_resource_blocks` property;
- Add `thumbnail()` method.

1.6.3 (2017-09-27)
------------------

- documentation updates;
- github repository renamed to psd-tools2;
- AdjustmentLayer fix.

1.6.2 (2017-09-13)
------------------

- layer class structure reorganization;
- add Effects API;
- add TypeLayer API methods.

1.6 (2017-09-08)
----------------

- PSDImage user API update;
- user API adds distinct layer types;
- Sphinx documentation.

1.5 (2017-07-13)
----------------

- implemented many decodings of image resources and tagged blocks;
- implemented EngineData text information;
- user API for getting mask and patterns;
- user API to calculate bbox for shape layers;

1.4 (2017-01-02)
----------------

- Fixed reading of layer mask data (thanks Evgeny Kopylov);
- Python 2.6 support is dropped;
- Python 3.6 support is added (thanks Leendert Brouwer);
- extension is rebuilt with Cython 0.25.2.

1.3 (2016-01-25)
----------------

- fixed references decoding (thanks Josh Drake);
- fixed PIL support for CMYK files (thanks Michael Wu);
- optional C extension is rebuilt with Cython 0.23.4;
- Python 3.2 support is dropped; the package still works in Python 3.2,
  but the compatibility is no longer checked by tests, and so it can break
  in future.
- declare Python 3.5 as supported.

1.2 (2015-01-27)
----------------

- implemented extraction of embedded files (embedded smart objects) -
  thanks Volker Braun;
- optional C extension is rebuilt with Cython 0.21.2.
- hg mirror on bitbucket is dropped, sorry!

1.1 (2014-11-17)
----------------

- improved METADATA_SETTING decoding (thanks Evgeny Kopylov);
- layer comps decoding (thanks Evgeny Kopylov);
- improved smart objects decoding (thanks Joey Gentry);
- user API for getting layer transforms and placed layer size
  (thanks Joey Gentry);
- IPython import is deferred to speedup ``psd-tools.py`` command-line utility;
- ``_RootGroup.__repr__`` is fixed;
- warning message building is more robust;
- optional C extension is rebuilt with Cython 0.21.1.

1.0 (2014-07-24)
----------------

- Fixed reading of images with layer masks (thanks Evgeny Kopylov);
- improved mask data decoding (thanks Evgeny Kopylov);
- fixed synchronization in case of ``8B64`` signatures (thanks Evgeny Kopylov);
- fixed reading of layers with zero length (thanks Evgeny Kopylov);
- fixed Descriptor parsing (thanks Evgeny Kopylov);
- some of the descriptor structures and tagged block constants are renamed (thanks Evgeny Kopylov);
- PATH_SELECTION_STATE decoding (thanks Evgeny Kopylov);
- the library is switched to setuptools; docopt is now installed automatically.

0.10 (2014-06-15)
-----------------

- Layer effects parsing (thanks Evgeny Kopylov);
- trailing null bytes are stripped from descriptor strings
  (thanks Evgeny Kopylov);
- "Reference" and "List" descriptor parsing is fixed
  (thanks Evgeny Kopylov);
- scalar descriptor values (doubles, floats, booleans) are now returned
  as scalars, not as lists of size 1 (thanks Evgeny Kopylov);
- fixed reading of EngineData past declared length
  (thanks Carlton P. Taylor);
- "background color" Image Resource parsing (thanks Evgeny Kopylov);
- `psd_tools.decoder.actions.Enum.enum` field is renamed to
  `psd_tools.decoder.actions.Enum.value` (thanks Evgeny Kopylov);
- code simplification - constants are now bytestrings as they should be
  (thanks Evgeny Kopylov);
- Python 3.4 is supported.

0.9.1 (2014-03-26)
------------------

- Improved merging of transparent layers (thanks Vladimir Timofeev);
- fixed layer merging and bounding box calculations for empty layers
  (thanks Vladimir Timofeev);
- C extension is rebuilt with Cython 0.20.1.

0.9 (2013-12-03)
----------------

- `psd-tools.py` command-line interface is changed, 'debug' command is added;
- pretty-printing of internal structures;
- pymaging support is fixed;
- allow 'MeSa' to be a signature for image resource blocks
  (thanks Alexey Buzanov);
- `psd_tools.debug.debug_view` utility function is fixed;
- Photoshop CC constants are added;
- Photoshop CC vector origination data is decoded;
- binary data is preserved if descriptor parsing fails;
- more verbose logging for PSD reader;
- channel data reader became more robust - now it doesn't read past
  declared channel length;
- `psd-tools.py --version` command is fixed;
- `lsdk` tagged blocks parsing: this fixes some issues with layer grouping
  (thanks Ivan Maradzhyiski for the bug report and the patch);
- CMYK images support is added (thanks Alexey Buzanov, Guillermo Rauch and
  https://github.com/a-e-m for the help);
- Grayscale images support is added (thanks https://github.com/a-e-m);
- LittleCMS is now optional (but it is still required to get proper colors).

0.8.4 (2013-06-12)
------------------

- Point and Millimeter types are added to UnitFloatType (thanks Doug Ellwanger).

0.8.3 (2013-06-01)
------------------

- Some issues with descriptor parsing are fixed (thanks Luke Petre).

0.8.2 (2013-04-12)
------------------

- Python 2.x: reading data from file-like objects is fixed
  (thanks Pavel Zinovkin).

0.8.1 (2013-03-02)
------------------

- Fixed parsing of layer groups without explicit OPEN_FOLDER mark;
- Cython extension is rebuilt with Cython 0.18.

0.8 (2013-02-26)
----------------

- Descriptor parsing (thanks Oliver Zheng);
- text (as string) is extracted from text layers (thanks Oliver Zheng);
- improved support for optional building of Cython extension.

0.7.1 (2012-12-27)
------------------

- Typo is fixed: ``LayerRecord.cilpping`` should be ``LayerRecord.clipping``.
  Thanks Oliver Zheng.

0.7 (2012-11-08)
----------------

- Highly experimental: basic layer merging is implemented
  (e.g. it is now possible to export layer group to a PIL image);
- ``Layer.visible`` no longer takes group visibility in account;
- ``Layer.visible_global`` is the old ``Layer.visible``;
- ``psd_tools.user_api.combined_bbox`` made public;
- ``Layer.width`` and ``Layer.height`` are removed (use ``layer.bbox.width``
  and ``layer.bbox.height`` instead);
- ``pil_support.composite_image_to_PIL`` is renamed to ``pil_support.extract_composite_image`` and
  ``pil_support.layer_to_PIL`` is renamed to ``pil_support.extract_layer_image``
  in order to have the same API for ``pil_support`` and ``pymaging_support``.

0.6 (2012-11-06)
----------------

- ``psd.composite_image()`` is renamed to ``psd.as_PIL()``;
- Pymaging support: ``psd.as_pymaging()`` and ``layer.as_pymaging()`` methods.


0.5 (2012-11-05)
----------------

- Support for zip and zip-with-prediction compression methods is added;
- support for 16/32bit layers is added;
- optional Cython extension for faster zip-with-prediction decompression;
- other speed improvements.

0.2 (2012-11-04)
----------------

- Initial support for 16bit and 32bit PSD files: ``psd-tools`` v0.2 can
  read composite (merged) images for such files and extract information
  (names, dimensions, hierarchy, etc.) about layers and groups of 16/32bit PSD;
  extracting image data for distinct layers in 16/32bit PSD files is not
  suported yet;
- better ``Layer.__repr__``;
- ``bbox`` property for ``Group``.

0.1.4 (2012-11-01)
------------------

Packaging is fixed in this release.

0.1.3 (2012-11-01)
------------------

- Better support for 32bit images (still incomplete);
- reader is able to handle "global" tagged layer info blocks that
  was previously discarded.

0.1.2 (2012-10-30)
------------------

- warn about 32bit images;
- transparency support for composite images.

0.1.1 (2012-10-29)
------------------

Initial release (v0.1 had packaging issues).
