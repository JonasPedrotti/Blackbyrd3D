"""Cap closes openings whose border is not quite clean.

A model traced from a scan or a photo leaves borders a hair out of their
plane, edges a millimetre long, slivers narrower than the tolerance and
leaves of surface hanging off a wall. Cap took the borders exactly as
drawn, so it found "no closable planar openings" on a tower that was all
but closed. Now it tries exactly first and then gives way, a few times
the tolerance at most, and says how far it went. What it takes off that
is more than a sliver is handed back, never lost.
"""

from __future__ import annotations

import pytest

from blackbyrd3d.core import geometry as g


def _face(*points):
    return g.planar_face(g.make_polyline(list(points), closed=True))


def _open_box(lift: float = 0.0, notch: float = 0.0):
    """A 1 x 1 x 1 box without its top. `lift` raises one top corner, so
    the opening is no exact plane; `notch` puts a corner that short
    beside another one on the rim."""
    top = (1, 1, 1 + lift)
    faces = [
        _face((0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)),
        _face((0, 1, 0), (0, 0, 0), (0, 0, 1), (0, 1, 1)),
        g.corner_surface([(1, 0, 0), (1, 1, 0), top, (1, 0, 1)]),
        g.corner_surface([(1, 1, 0), (0, 1, 0), (0, 1, 1), top]),
    ]
    front = [(0, 0, 0), (1, 0, 0), (1, 0, 1)]
    if notch:
        front.append((notch, 0, 1))
    faces.append(_face(*front, (0, 0, 1)))
    return g.join_surfaces(faces)


def test_an_opening_a_hair_out_of_plane_is_closed_within_the_tolerance():
    report = {}
    capped = g.cap_holes(_open_box(lift=0.0008, notch=0.0004), report)

    assert g.shape_kind(capped) == "solid"
    assert g.defect(capped) is None
    assert g.volume(capped) == pytest.approx(1.0, rel=1e-3)
    assert report["within"] == pytest.approx(g.tol())


def test_a_clean_opening_is_closed_exactly():
    report = {}
    capped = g.cap_holes(_open_box(), report)

    assert g.shape_kind(capped) == "solid"
    assert report["within"] == 0
    assert report["loose"] == []


def test_a_leaf_hanging_off_a_wall_is_handed_back_not_lost():
    box = _open_box()
    leaf = _face((1, 0, 0.5), (1.2, 0, 0.5), (1.2, 1, 0.5), (1, 1, 0.5))
    report = {}
    capped = g.cap_holes(g.join_surfaces([box, leaf]), report)

    assert g.shape_kind(capped) == "solid"
    assert g.defect(capped) is None
    assert g.volume(capped) == pytest.approx(1.0, rel=1e-3)
    assert len(report["loose"]) == 1
    assert g.surface_area(report["loose"][0]) == pytest.approx(0.2)


def test_slivers_and_faces_lying_on_others_are_tidied_away():
    big = _face((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))
    sliver = _face((0, 0, 0), (0, 0, 1), (0, 0.0004, 1), (0, 0.0004, 0))
    doubled = _face((0.2, 0.2, 0), (0.3, 0.2, 0), (0.3, 0.3, 0))
    wall = _face((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1))

    kept = g._tidy_faces([big, sliver, doubled, wall], g.tol())

    assert {id(f) for f in kept} == {id(big), id(wall)}


def test_trying_does_not_widen_the_objects_own_tolerances():
    from OCP.BRep import BRep_Tool
    box = _open_box(lift=0.0008, notch=0.0004)
    before = max(BRep_Tool.Tolerance_s(e) for e in g.edges_of(box))

    g.cap_holes(box)

    assert max(BRep_Tool.Tolerance_s(e) for e in g.edges_of(box)) == before


def test_an_opening_far_out_of_plane_is_closed_with_flat_pieces():
    report = {}
    capped = g.cap_holes(_open_box(lift=0.2), report)

    assert g.shape_kind(capped) == "solid"
    assert g.defect(capped) is None
    assert report["caps"] > 1
    assert report["curved"] == 0


def test_a_crown_of_gables_is_closed_with_the_ring_and_its_gables():
    # a spire on a square whose sides rise to a gable each: the rim zigzags
    # and lies in no plane, but its low corners do, and each gable on its own
    rim = [(0, 0, 0), (0.5, 0, 0.3), (1, 0, 0), (1, 0.5, 0.3),
           (1, 1, 0), (0.5, 1, 0.3), (0, 1, 0), (0, 0.5, 0.3)]
    apex = (0.5, 0.5, 2)
    sides = [_face(apex, rim[i], rim[(i + 1) % 8]) for i in range(8)]
    report = {}
    capped = g.cap_holes(g.join_surfaces(sides), report)

    assert g.shape_kind(capped) == "solid"
    assert g.defect(capped) is None
    assert report["caps"] == 5
    assert report["curved"] == 0
    assert g.volume(capped) > 2 / 3


def test_what_no_plane_holds_gets_a_curved_patch_along_its_edges():
    corners = [(0, 0, 0), (1, 0, 0.3), (1, 1, 0), (0, 1, 0.3)]
    edges = [g.make_line(corners[i], corners[(i + 1) % 4]) for i in range(4)]

    patch = g._patch_face(edges, g.tol())

    assert patch is not None
    assert g.defect(patch) is None
    assert not g._is_plane(patch)


def _box_with_a_short_front():
    """A closed 1 x 1 x 1 box but for its front, which stops at 0.7."""
    return [
        _face((0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)),
        _face((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)),
        _face((0, 1, 0), (0, 0, 0), (0, 0, 1), (0, 1, 1)),
        _face((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)),
        _face((1, 1, 0), (0, 1, 0), (0, 1, 1), (1, 1, 1)),
        _face((0, 0, 0), (1, 0, 0), (1, 0, 0.7), (0, 0, 0.7)),
    ]


def test_a_gap_sewn_shut_by_an_old_join_is_found_and_capped():
    # an old Join sewed without bound: the front's edges took the corners
    # of the box and spanned the 0.3 gap at a tolerance just as wide
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
    sew = BRepBuilderAPI_Sewing(0.5)
    for f in _box_with_a_short_front():
        sew.Add(f)
    sew.Perform()
    stretched = sew.SewedShape()
    assert not g.free_boundaries(stretched)

    report = {}
    capped = g.cap_holes(stretched, report)

    assert g.shape_kind(capped) == "solid"
    assert g.defect(capped) is None
    assert g.volume(capped) == pytest.approx(1.0, rel=1e-3)
    assert report["caps"] == 1


def test_join_never_stretches_an_edge_across_a_gap():
    from OCP.BRep import BRep_Tool
    joined = g.join_surfaces(_box_with_a_short_front(), 0.5)

    assert g.defect(joined) is None
    assert max(BRep_Tool.Tolerance_s(e) for e in g.edges_of(joined)) \
        <= g.tol() * g._MOST_GIVE
    assert len(g.free_boundaries(joined)) == 1
