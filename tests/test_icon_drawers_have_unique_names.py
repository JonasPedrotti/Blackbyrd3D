import ast
from collections import Counter
from pathlib import Path

import blackbyrd3d.ui.icons as icons


def test_no_icon_drawer_is_defined_twice():
    """A second def of the same name silently replaces the first, and every
    icon built on the first is drawn with the second (Zoom Extents showed
    the Curve Corners zigzag)."""
    tree = ast.parse(Path(icons.__file__).read_text(encoding="utf-8"))
    names = Counter(n.name for n in tree.body if isinstance(n, ast.FunctionDef))
    assert [n for n, c in names.items() if c > 1] == []
