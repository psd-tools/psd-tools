Opening and saving
==================

.. note::

    Rendering is bounded by an allocation budget, 4 GiB by default. See
    :doc:`/untrusted` to change it, and for what it does not bound.

:py:mod:`psd_tools.api` package provides the user-friendly API to work
with PSD files.
:py:class:`~psd_tools.PSDImage` represents a PSD file.

Open an image::

    from psd_tools import PSDImage
    psdimage = PSDImage.open('my_image.psd')

Most of the data structure in the ``psd-tools`` supports pretty
printing in IPython environment.

.. code-block:: none

    In [1]: PSDImage.open('example.psd')
    Out[1]:
    PSDImage(mode=RGB size=101x55 depth=8 channels=3)
      [0] PixelLayer('Background' size=101x55)
      [1] PixelLayer('Layer 1' size=85x46)

Internal layers are accessible by iterator or indexing::

    for layer in psdimage:
        print(layer)
        if layer.is_group():
            for child in layer:
                print(child)

    child = psdimage[0][0]

.. note:: The iteration order is from background to foreground, which is
    reversed from version prior to 1.7.x. Use ``reversed(psd)`` to
    iterate from foreground to background.

The opened PSD file can be saved::

    psdimage.save('output.psd')

If the PSD File's layer structure was updated, saving it will update the ImageData section.
However, the rendered image is likely different from the Photoshop's rendering due to the
limited rendering support in psd_tools.
