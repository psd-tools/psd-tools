Handling untrusted files
========================

A PSD file can declare far more pixels than it contains, so a small file can
ask for gigabytes when it is rendered. Structural parsing has read and object
limits; rendering checks the estimated size of
the allocations listed below against an *allocation budget* before making
them. One over the budget raises :class:`ValueError`, or skips the layer effect
that needed it.

Parsing limits
--------------

:py:class:`~psd_tools.ParseLimits` defaults to 1,000,000 parsed objects and
64 levels of nested layer groups or descriptor/text-engine containers. Byte limits are disabled
by default to support large embedded Smart Objects. Enable individual-read
and cumulative-byte limits when opening an untrusted document::

    from psd_tools import ParseLimits, PSDImage

    psd = PSDImage.open('untrusted.psd', parse_limits=ParseLimits(
        max_read_bytes=64 * 1024**2,
        max_total_bytes=256 * 1024**2,
        max_objects=100_000,
        max_nesting_depth=32,
    ))

Each setting is a positive integer; ``None`` disables that limit.
``parse_limits=None`` uses the defaults. Limits also apply to low-level
``PSD.read()`` and ``frombytes()`` entry points. Recursive descriptor and
text-engine ``read()`` calls also establish a budget; other component
``read()`` calls use limits only within a budgeted parse.

Nested parsers share the root budget. Read bytes and inputs to ``frombytes()``
count cumulatively, including bytes copied or parsed again. Objects count
low-level element instances, unpacked scalar values, and array entries.
Peeking at available bytes does not consume the budget. Exceeding a limit
raises :py:class:`~psd_tools.ParseLimitError`; recovery does not suppress it.
Nesting counts active descriptor bodies, descriptor lists, and text-engine
dictionary/list parsers, including containers parsed from embedded bytes.
:py:class:`~psd_tools.PSDImage` applies the same limit, separately, to how deep
layer groups nest. A value far above the default, or ``None``, lets a deeply
nested file raise :class:`RecursionError` when it is traversed, rendered or
saved. ``PSDImage(psd)`` takes its own ``parse_limits``. Layers added through
the API are not checked, so pass a higher limit to reopen a document nested
deeper than this.
These counters bound parsing work, not total process memory,
tokenizer runtime, or later pixel decompression. Rendering uses its separate
allocation budget below.

Low-level decompression
-----------------------

:py:func:`~psd_tools.compression.decompress` and
:py:func:`~psd_tools.compression.decode_rle` accept ``max_output_bytes``,
a positive output-byte ceiling or ``None`` (the default) to disable it.
The low-level image, channel, and pattern ``get_data()`` methods accept it too;
for merged images it covers all channels together. Exceeding the ceiling raises
:py:class:`~psd_tools.compression.DecompressionLimitError` before decoding.
Intermediate buffers and channel splitting can use additional memory.

RLE output and failed-decode black fills also raise this error when output is
both over 16 MiB and over 1,000 times the input size. This rejects excessive
zero-padding while preserving complete valid PackBits streams. Set
``psd_tools.compression.MAX_DEGRADED_BYTES = None`` to disable this expansion
guard independently of ``max_output_bytes``.

The allocation budget
---------------------

The budget is a byte ceiling on each estimated allocation. It is not a cap on
the memory of the process. The default is 4 GiB
(``psd_tools.api.utils.DEFAULT_MAX_ALLOC_BYTES``).

Set it per document, when opening or at any time afterwards::

    psd = PSDImage.open('untrusted.psd', max_alloc_bytes=512 * 1024**2)
    psd.max_alloc_bytes = 256 * 1024**2

or for the whole process, through the environment or the module::

    export PSD_TOOLS_MAX_ALLOC_BYTES=536870912

    import psd_tools.api.utils
    psd_tools.api.utils.MAX_ALLOC_BYTES = 512 * 1024**2

A setting is a positive integer, or ``"unlimited"`` to disable the budget;
``None`` in ``MAX_ALLOC_BYTES`` also disables it, and the environment variable
accepts ``unlimited`` in any case. The document's setting wins. A document whose setting is ``None``, the default,
uses ``psd_tools.api.utils.MAX_ALLOC_BYTES`` as it is when each check
runs, so changing it affects documents that are already open. That variable is
read from ``$PSD_TOOLS_MAX_ALLOC_BYTES`` at import, and is the built-in default
when the variable is unset. An invalid environment or ``MAX_ALLOC_BYTES`` value
warns and gives the built-in default. An invalid API value raises :class:`TypeError` or
:class:`ValueError`, and :py:meth:`~psd_tools.PSDImage.open`
checks it before reading the file.

What it bounds
--------------

- :py:meth:`~psd_tools.PSDImage.numpy` and
  :py:meth:`~psd_tools.PSDImage.topil`. The estimate is the
  peak of the call, including its intermediates, so it depends on the colour
  mode, depth and compression and is larger than the array returned.
- :py:meth:`~psd_tools.PSDImage.thumbnail`, at the size of the
  decoded image, or twice that for an RGB JPEG saved by Photoshop 4; the JPEG
  decoder's own intermediates are not counted.
- Each layer's ``numpy()`` and ``topil()``, at the layer's own size, including
  the reads that :py:meth:`~psd_tools.PSDImage.composite` makes.
- The canvas that ``composite()`` builds, and each canvas that a stroke size,
  vector stroke width or pattern scale grows. A layer effect over the budget is
  skipped; a vector stroke or fill layer over it raises.
- Solid and gradient fills drawn at a layer's own box.

What it does not bound
----------------------

- Parsing, which uses the separate limits above.
- The total of a composite. Each allocation is checked on its own, and
  compositing holds several at once, in numbers that grow with the layer count.

Other limits
------------

These apply whatever the budget:

- Each image axis is limited to 30,000 px for a PSD file and 300,000 px for a
  PSB file (``psd_tools.api.utils.MAX_DIMENSION_PSD`` and ``MAX_DIMENSION_PSB``).
  Patterns and thumbnails use the PSD limit.
- A canvas grown from a descriptor value, such as a stroke width or a pattern
  scale, may not grow far out of proportion to what it grows from.

Error handling
--------------

Malformed data in a file is meant to raise only :py:class:`ValueError`, including
:py:class:`~psd_tools.ParseLimitError` and
:py:class:`~psd_tools.compression.DecompressionLimitError`, or
:py:class:`OSError`, from any call that reads a document, such as
:py:meth:`~psd_tools.PSDImage.open`, ``numpy()``, ``topil()``,
``composite()`` and ``thumbnail()``. Any other exception type from these calls
on a malformed file is a bug; please report it, privately if the
`security policy <https://github.com/psd-tools/psd-tools/blob/main/SECURITY.md>`_
lists it. The two types are not guaranteed, because the format is large and the
libraries underneath raise their own, so also catch
:py:class:`Exception` when a file is untrusted::

    try:
        psd = PSDImage.open(path, parse_limits=limits)
        image = psd.composite()
    except (ValueError, OSError):
        ...  # reject the file
    except (MemoryError, ImportError):
        raise  # not a verdict on the file
    except Exception:
        logger.exception('unexpected error')  # reject the file

``TypeError``, ``IndexError`` and ``KeyError`` are meant for wrong arguments
from the caller, not for file data.

A damaged part is handled by what depends on it:

- Data that other parts need to be interpreted is rejected: the header, layer
  records, ``Lr16`` and ``Lr32`` blocks, section dividers, channel sizes and the
  color table of an indexed document.
- Ancillary data is degraded: a damaged tagged block stays as raw bytes, and a
  property backed by a damaged descriptor returns its default or ``None``.
  A lossy result is stated in the docstring.
- A parsing limit and a decompression limit are never degraded; they raise
  whatever the damaged part is. The allocation budget raises too, except that a
  layer effect over it is skipped, as described above.

Recommendations
---------------

For files from an untrusted source, set finite parsing byte limits and a
rendering allocation budget, and process each
file in a separate process with an operating-system memory limit and a
timeout, since the budgets do not cap total process memory or CPU time.
On Linux, for example::

    import resource

    limit = 4 * 1024**3
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))

A container's memory limit serves the same purpose.
