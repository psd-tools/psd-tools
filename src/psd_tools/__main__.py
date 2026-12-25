"""Command line interface."""

import argparse
import logging
import os
import re

from psd_tools import PSDImage
from psd_tools.api.layers import Layer
from psd_tools.version import __version__

try:
    from IPython.lib.pretty import pprint
except ImportError:
    from pprint import pprint

logger = logging.getLogger(__name__)

# A trailing layer index, as in "file.psd[0]". A missing or repeated "]" is
# accepted.
_LAYER_INDEX = re.compile(r"\[\s*([-+]?\d+)\s*\]*\Z")


def _split_layer_indices(argument: str) -> tuple[str, list[int]]:
    """Split an export argument into the file path and the layer indices."""
    path = argument
    indices: list[int] = []
    # An existing file is never split, so its name may end like an index.
    while not os.path.isfile(path) and (match := _LAYER_INDEX.search(path)):
        indices.insert(0, int(match[1]))
        path = path[: match.start()]
    return path, indices


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(description="psd-tools command line utility.")
    parser.add_argument("-v", "--verbose", action="store_true", help="Be more verbose.")
    parser.add_argument("--version", action="version", version=__version__)

    subparsers = parser.add_subparsers(dest="command", required=True)

    export_parser = subparsers.add_parser("export", help="Export PSD or layer as PNG")
    export_parser.add_argument(
        "input_file",
        help="Input PSD file (optionally with layer index, e.g. file.psd[0])",
    )
    export_parser.add_argument("output_file", help="Output image file")

    show_parser = subparsers.add_parser("show", help="Show the file content")
    show_parser.add_argument("input_file", help="Input PSD file")

    debug_parser = subparsers.add_parser("debug", help="Show debug info for PSD file")
    debug_parser.add_argument("input_file", help="Input PSD file")

    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int | None:
    """Run the command line interface and return the exit status."""
    args = parse_args(argv)

    logging.basicConfig(level=logging.WARNING)
    if args.verbose:
        logger.setLevel(logging.DEBUG)
    else:
        logger.setLevel(logging.INFO)

    if args.command == "export":
        input_file, indices = _split_layer_indices(args.input_file)
        layer: PSDImage | Layer = PSDImage.open(input_file)
        for index in indices:
            # PSDImage and Group both support indexing
            layer = layer[index]  # type: ignore[index]
        if isinstance(layer, PSDImage) and layer.has_preview():
            image = layer.topil()
        else:
            try:
                image = layer.composite()
            except ImportError as e:
                logger.error(str(e))
                return 1
        if image:
            image.save(args.output_file)

    elif args.command == "show":
        psd = PSDImage.open(args.input_file)
        pprint(psd)

    elif args.command == "debug":
        psd = PSDImage.open(args.input_file)
        pprint(psd.low_level)

    return None


if __name__ == "__main__":
    main()
