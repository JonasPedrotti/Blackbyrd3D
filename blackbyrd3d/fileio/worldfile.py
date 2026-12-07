"""World files (.jgw, .pgw, .wld ...): where a georeferenced image lies.

Six numbers map a pixel's column and row to map coordinates, measured at
the pixel's centre:  x = A*col + B*row + C,  y = D*col + E*row + F,
stored in the order A, D, B, E, C, F.
"""

from __future__ import annotations

import os


def sidecar_names(image_path: str) -> list[str]:
    """The world file names GIS software writes next to an image."""
    stem, ext = os.path.splitext(image_path)
    ext = ext.lstrip(".")
    if not ext:
        return [stem + ".wld"]
    short = ext[0] + ext[-1] + "w"
    names = [f"{stem}.{short}", f"{stem}.{ext}w", f"{stem}.wld"]
    return list(dict.fromkeys(names))


def find_world_file(image_path: str) -> str | None:
    """The world file beside an image, whatever the case of its suffix."""
    folder = os.path.dirname(os.path.abspath(image_path))
    try:
        entries = {name.lower(): name for name in os.listdir(folder)}
    except OSError:
        return None
    for candidate in sidecar_names(os.path.basename(image_path)):
        found = entries.get(candidate.lower())
        if found is not None and os.path.isfile(os.path.join(folder, found)):
            return os.path.join(folder, found)
    return None


def read_world_file(path: str) -> tuple[float, ...]:
    """A, D, B, E, C, F as written in the file."""
    with open(path, encoding="utf-8", errors="replace") as handle:
        lines = [line.strip() for line in handle if line.strip()]
    try:
        values = tuple(float(line.replace(",", ".")) for line in lines[:6])
    except ValueError as exc:
        raise ValueError(f"Not a world file: {os.path.basename(path)}") from exc
    if len(values) < 6:
        raise ValueError(f"Not a world file: {os.path.basename(path)}")
    a, d, b, e = values[:4]
    if abs(a * e - b * d) < 1e-24:
        raise ValueError(f"The world file maps the image to a line: "
                         f"{os.path.basename(path)}")
    return values


def image_frame(values, width: int, height: int, scale: float = 1.0,
                elevation: float = 0.0):
    """Origin, u and v of the image's outer edge: origin at the lower left
    corner, u along the bottom edge, v up the left one."""
    a, d, b, e, c, f = values

    def corner(col, row):
        return (scale * (a * col + b * row + c),
                scale * (d * col + e * row + f), elevation)

    origin = corner(-0.5, height - 0.5)
    right = corner(width - 0.5, height - 0.5)
    top = corner(-0.5, -0.5)
    u = tuple(p - o for p, o in zip(right, origin))
    v = tuple(p - o for p, o in zip(top, origin))
    return origin, u, v
