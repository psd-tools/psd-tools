Modifying the layer structure
=============================

A layer has at most one parent. :py:class:`~psd_tools.PSDImage`
and :py:class:`~psd_tools.api.layers.Group` hold their child layers in order,
and adding a layer that already has a parent moves it out of that parent rather
than copying it. The internal model of the layer structure is updated
automatically. To bring a layer in from another document, copy it with
``copy_to()``.

Editing goes through the high-level API; mutating the low-level structures under
it is outside the contract (:doc:`/architecture`).

The following methods are valid for both PSDImage and Group objects. Besides
indexing, iteration, ``reversed()``, ``len()``, ``in`` and ``del group[i]``,
they are the only list operations provided: ``sort()``, ``reverse()``, ``+=``,
``copy()`` and slice assignment or deletion are not supported.

Replace the layer at a given index::

    group[0] = layer

Add a layer or layers to a group. ``extend()`` accepts any iterable, including
another group, whose layers it moves out::

    group.append(layer)
    group.extend(layers)
    group.extend(other_group)

Insert a layer to a specific index in the group::

    group.insert(3, layer)

Adding a layer from another document raises ``ValueError``. Copy it
instead::

    copy = layer.copy_to(other_psdimage)
    copy = layer.copy_to(other_group, index=0)

:py:meth:`~psd_tools.api.layers.Layer.copy_to` copies the layer or group it is
called on, with its whole subtree, and leaves the source in place. ``index`` is
the copy's position in the destination afterwards, ``-1`` being the top; the
default is the top. The copy:

- is converted to the destination's colour mode, depth and file version.
  Narrowing, such as 32 to 8 bit, tone-maps as Photoshop's Image > Mode does, so
  the copy looks like the source's ``topil()``. A layer that cannot be converted
  to the destination's colour mode raises ``ValueError``.
- gets fresh layer IDs.
- carries the linked smart objects and the patterns it uses, as independent
  copies. An ID that clashes with one in the destination is reissued. Patterns
  keep their own colour mode.
- does not bring the layers clipped to it, because clipping depends on position.

A Bitmap, Indexed or Multichannel document cannot hold layers: copying into
one, or creating a layer or group in one, raises ``ValueError``. An
:py:class:`~psd_tools.api.layers.Artboard` can only be copied to the document
root. Within one document, ``copy_to()`` delegates to
:py:meth:`~psd_tools.api.layers.Layer.duplicate`, but defaults to the top of the
destination rather than directly above the source.

Remove a layer from a group::

    group.remove(layer)

Pop a layer from the group::

    layer = group.pop()

Emptying a layer group::

    group.clear()

Get the index of a layer in the group::

    index = group.index(layer)

Check whether a group holds a layer, as 0 or 1::

    count = group.count(layer)

Move layers into a newly created group, placed at the top of the group or
document it is created on. ``layer_list`` is any iterable, and may be omitted
to create an empty group::

    group = psdimage.create_group(layer_list=[layer1, layer2, ...], name="New Group")

Move a layer into another group, or the document root, of the same document. ``index`` is
the layer's position afterwards, ``-1`` being the top, and an index out of range
raises ``IndexError``. The default is the top. Layers clipped to the moved layer
stay behind, because clipping depends on position::

    layer.move_to(group)
    layer.move_to(group, index=0)

An :py:class:`~psd_tools.api.layers.Artboard` can only be moved to the document
root.

Duplicate a layer directly above the original, or into a group in the same
document::

    copied_layer = layer.duplicate(name="Layer copy")
    copied_group = group.duplicate(parent=target_group, index=0)

:py:meth:`~psd_tools.api.layers.Layer.duplicate` copies a group's entire
subtree, retaining layer types, pixel data, masks and layer metadata. The
copy gets fresh layer IDs and can be edited independently. Smart-object
contents and other document resources remain shared. The source stays in
place. ``duplicate()`` does not cross documents; use ``copy_to()``. A detached
source needs an explicit destination parent. ``index`` is the copy's position in the
destination after the call; ``-1`` is the top. An out-of-range index raises
``IndexError``. Without it, a copy goes immediately above its source in the
same parent, or to the top of a different container. A copy placed directly
above its source releases the clipped layers above the source, as Photoshop
does. Artboards can only be duplicated at the document root, and the copy
lands 100 pixels to the right of the source at the same top, as in Photoshop,
whatever else is there; the canvas is not resized to hold it. ``offset=(dx, dy)``
moves the copy, with its descendants, masks, vector paths and smart-object and
text transforms, by that many pixels instead, and applies to any layer;
``offset=(0, 0)`` keeps an artboard on the source's rectangle. Smart-object
copies share the original content but have fresh instance IDs.

A layer can change its order within its group::

    layer.move_up() # Will send the layer upward in the group
    layer.move_down() # Will send the layer downward in the group

A layer removed from its document keeps its properties and pixels, can be
composited, and can be added back. ``move_up()`` and ``move_down()``
raise ``ValueError`` on it, and on any layer inside a removed
group, because they act on the document's layer tree.

Every edit above marks the document as edited, so ``save()`` regenerates the
flattened preview instead of writing the one the file was opened with. An
edit this API cannot see -- reaching past it into a descriptor, a tagged
block or any other low-level record -- does not, and has to say so with
:py:meth:`~psd_tools.PSDImage.mark_updated`::

    psdimage.mark_updated()

Without it the saved file keeps a preview that disagrees with its own layers,
and every reader that trusts the preview, psd-tools included, shows the image
from before the edit. The preview is all it marks, though: a wrapper that
memoised the record you replaced goes on reporting what it read.
