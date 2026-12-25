Type layers and smart objects
=============================

Type layers
-----------

:py:class:`~psd_tools.api.layers.TypeLayer` is read-only: its text and styling
can be inspected, not edited.

::

    layer.text            # the text
    layer.text_type       # TextType.POINT or TextType.PARAGRAPH
    layer.transform       # (xx, xy, yx, yy, tx, ty)
    layer.font_names      # PostScript names of the fonts used

:py:attr:`~psd_tools.api.layers.TypeLayer.typesetting` groups the text into
paragraphs, and each paragraph into runs that share one character style::

    for paragraph in layer.typesetting:
        print(paragraph.style.justification)
        for run in paragraph:
            print(run.text, run.style.font_name, run.style.font_size)

A paragraph has ``text``, ``start``, ``end``, ``style`` and ``runs``. A run has
``text``, ``start``, ``end``, ``length`` and ``style``, where ``start`` and
``end`` are character indices. ``typesetting.runs`` lists every run of the layer
without the paragraph level.

:py:class:`~psd_tools.api.typesetting.CharacterStyle` carries the font, size,
fill and stroke colour, tracking, kerning, leading, scaling and the faux-bold,
faux-italic, underline and strikethrough flags.
:py:class:`~psd_tools.api.typesetting.ParagraphStyle` carries justification,
indents, spacing and hyphenation. ``typesetting.default_style`` and
``typesetting.default_paragraph_style`` hold the defaults a run or paragraph
falls back to, and ``typesetting.fonts`` lists the fonts the layer uses.

The raw engine data behind these objects is available as
:py:attr:`~psd_tools.api.layers.TypeLayer.engine_dict` and
:py:attr:`~psd_tools.api.layers.TypeLayer.resource_dict`. An unreadable block
gives an empty dict.

Text is not rendered when compositing; a type layer draws the pixels Photoshop
stored with it. See :doc:`compositing`.

Smart objects
-------------

:py:class:`~psd_tools.api.layers.SmartObjectLayer` embeds or links a file.
``layer.smart_object`` returns a :py:class:`~psd_tools.api.smart_object.SmartObject`::

    so = layer.smart_object
    print(so.kind, so.filename, so.detected_filetype)

``kind`` is ``'data'`` for a file embedded in the PSD, ``'external'`` for a
linked file on disk, or ``'alias'``. Alias objects cannot be read.

``filetype`` is the type the PSD records, and can be ``None``.
``detected_filetype`` falls back to the file extension and then, for an
embedded file, to its leading bytes; it is a guess, not a basis for trusting the
content. ``is_psd()`` tells an embedded PSD or PSB apart from other files.

Read the content as bytes, open it as a file, or save it::

    data = so.data
    with so.open() as f:
        image = Image.open(f)
    so.save(directory='out')

An embedded file is read from the PSD. A linked file is read from disk, and the
read is confined to one directory: the current working directory by default. A
``fullPath`` stored in the PSD that lies outside it is ignored, and a
``relPath`` that leaves it raises ``ValueError``. Point ``external_dir`` at the
folder that holds the linked files::

    with so.open(external_dir='assets') as f:
        ...

Pass ``trust_full_path=True`` to follow the stored path unconfined, for files
you trust. When processing untrusted files, always set ``external_dir``; see
:doc:`/untrusted`.

``resolution`` is the file's resolution in pixels per inch, and
``transform_box`` holds the four corners of the placed object as
``(x1, y1, x2, y2, x3, y3, x4, y4)``, starting at the top left and going
clockwise.

An embedded PSD can be opened as a document::

    from psd_tools import PSDImage

    if so.is_psd():
        with so.open() as f:
            embedded = PSDImage.open(f)
