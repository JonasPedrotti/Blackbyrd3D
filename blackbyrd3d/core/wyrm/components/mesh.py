"""Delaunay, Mesh Edges, and a mesh made into flat triangles for the model."""

from __future__ import annotations

import numpy as np

from ... import geometry as g
from ...mesh import MeshShape
from . import COMPONENTS, Component
from ..kinds import WyrmError, Port, coordinates


def _delaunay(P, Outline=None):
    from ...delaunay import (DelaunayError, inside_outline, triangulate,
                           unique_points)
    points = unique_points([coordinates(p) for p in P])
    try:
        faces = triangulate(points[:, :2])
    except DelaunayError as exc:
        raise WyrmError(str(exc)) from exc
    if Outline is not None:
        if not g.is_closed_curve(Outline):
            raise WyrmError("Outline must be a closed curve")
        from ...tessellate import tessellate
        rim = tessellate(Outline).edge_segments.reshape(-1, 2, 3)[:, :, :2]
        # a face stays when its middle, seen from above, is inside
        middles = points[faces][:, :, :2].mean(axis=1)
        faces = faces[inside_outline(middles, rim)]
        if not len(faces):
            raise WyrmError("No face of the mesh is inside the outline")
        used, faces = np.unique(faces, return_inverse=True)
        points, faces = points[used], faces.reshape(-1, 3)
    return MeshShape(points, faces, faceted=True)


COMPONENTS["delaunay"] = Component(
    "delaunay", "Delaunay Mesh", "Mesh",
    inputs=(Port("P", "point", access="list", label="Points",
                 description="The points to mesh"),
            Port("Outline", "curve", optional=True, label="Closed curve",
                 description="Faces outside it are left out")),
    outputs=(Port("M", "mesh", label="Mesh",
                  description="The triangles between them"),),
    icon="delaunay", solve=_delaunay,
    description="A mesh of triangles through the points, seen from above: "
                "Delaunay, as Grasshopper's, in the XY plane, the points "
                "keeping their heights; with an Outline, only the faces "
                "inside it")


MOST_EDGES = 50000          # the most lines Mesh Edges hands on


def _mesh_edges(M):
    if not isinstance(M, MeshShape):
        raise WyrmError("Mesh Edges takes a mesh")
    # corners at one place are one, however the mesh keeps them
    _same, at = np.unique(np.round(M.vertices, 9), axis=0,
                          return_inverse=True)
    tris = at.reshape(-1)[M.triangles.astype(np.int64)]
    edges = np.sort(np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]],
                                    tris[:, [2, 0]]]), axis=1)
    edges = edges[edges[:, 0] != edges[:, 1]]
    edges, faces = np.unique(edges, axis=0, return_counts=True)
    if len(edges) > MOST_EDGES:
        raise WyrmError(f"The mesh has more than {MOST_EDGES:,} edges")
    first = {}
    for i, v in enumerate(at.reshape(-1)):
        first.setdefault(int(v), i)
    corner = M.vertices[[first[v] for v in range(len(first))]]

    def lines(which):
        return [g.make_line(tuple(corner[a]), tuple(corner[b]))
                for a, b in edges[which]]
    return lines(faces == 1), lines(faces == 2), lines(faces > 2)


COMPONENTS["mesh_edges"] = Component(
    "mesh_edges", "Mesh Edges", "Mesh",
    inputs=(Port("M", "mesh", label="Mesh",
                 description="The mesh whose edges are wanted"),),
    outputs=(Port("N", "curve", access="list", label="Naked",
                  description="The edges with one face: the mesh's rim and "
                              "the rims of its holes"),
             Port("I", "curve", access="list", label="Interior",
                  description="The edges between two faces"),
             Port("X", "curve", access="list", label="Non-manifold",
                  description="The edges more than two faces share")),
    icon="meshedges", solve=_mesh_edges,
    description="The edges of M as lines: naked ones at its rim, interior "
                "ones between two faces, and non-manifold ones shared by "
                "more")


def faceted(mesh):
    """The mesh to be drawn in the model as flat triangles with every edge
    shown, as a terrain is, and as the graph's preview shows it."""
    return MeshShape(mesh.vertices.copy(), mesh.triangles.copy(),
                     faceted=True)
