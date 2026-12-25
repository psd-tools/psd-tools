import logging
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from psd_tools.__main__ import main

from .utils import full_name

logger = logging.getLogger(__name__)


@pytest.mark.parametrize(
    "argv",
    [
        ["export", full_name("layers/pixel-layer.psd")],
        ["export", full_name("layers/pixel-layer.psd[0]"), "--verbose"],
        ["show", full_name("layers/pixel-layer.psd")],
        ["debug", full_name("layers/pixel-layer.psd")],
        ["-h"],
        ["--version"],
    ],
)
def test_main(argv: list[str], tmpdir: Any) -> None:
    if argv[0] == "export":
        argv.append(tmpdir.join("output.png").strpath)

    with pytest.raises(SystemExit):
        main(argv)
        sys.exit()


@pytest.mark.parametrize("name", ["design[1].psd", "[v2] design.psd", "design[1]"])
@pytest.mark.parametrize(
    "indices, size",
    [
        ("", (100, 200)),  # the document
        ("[-1][0]", (43, 62)),  # the first layer of the topmost group
        ("[-1]][0", (43, 62)),  # repeated and missing "]"
    ],
)
def test_export_path_with_brackets(
    name: str, indices: str, size: tuple[int, int], tmp_path: Path
) -> None:
    folder = tmp_path / "[client]"
    folder.mkdir()
    source = folder / name
    shutil.copyfile(full_name("hidden-groups.psd"), source)
    output = tmp_path / "output.png"

    main(["export", f"{source}{indices}", str(output)])

    with Image.open(output) as image:
        assert image.size == size
