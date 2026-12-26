"""While a mesh export's quality is chosen, the picked objects are drawn as
the mesh the file will hold, every triangle edge showing and the smooth
surface they come from put away."""

from __future__ import annotations

import numpy as np

from ..core.tessellate import DisplayMesh
from ..fileio.mesh_quality import export_mesh


def triangle_edges_mesh(dm: DisplayMesh) -> DisplayMesh:
    """`dm` with its triangles' edges as its edges and no isocurves."""
    tris = np.asarray(dm.triangles, np.int64)
    out = DisplayMesh()
    verts = np.asarray(dm.vertices, np.float64)
    pairs = np.sort(tris[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    pairs = np.unique(pairs, axis=0)
    out.place(vertices=verts, edge_segments=verts[pairs])
    out.normals = np.asarray(dm.normals, np.float32)
    out.triangles = np.asarray(dm.triangles, np.uint32)
    out.edge_of_segment = np.arange(len(pairs), dtype=np.int32)
    out.face_of_triangle = np.zeros(len(tris), np.int32)
    return out


class MeshPreview:
    def __init__(self, window, objs):
        self.window = window
        self.objs = [o for o in objs if o.kind != "pointcloud"]
        self._own = {o.id: o._mesh for o in self.objs}
        self._meshes: dict[str, dict] = {}
        self._held = None

    def show(self, quality: str):
        meshes = self._meshes.get(quality)
        if meshes is None:
            meshes = self._meshes[quality] = {}
            for o in self.objs:
                dm = export_mesh(o.shape, quality)
                if dm.has_faces:
                    meshes[o.id] = triangle_edges_mesh(dm)
        if self._held is None:
            self._hold()
        for o in self.objs:
            o._mesh = meshes.get(o.id, self._own[o.id])
        self._redraw()

    def close(self):
        if self._held is None:
            return
        for o in self.objs:
            o._mesh = self._own[o.id]
        selected, looks = self._held
        self._held = None
        for vp, (isos, edges) in looks.items():
            vp.set_isocurves(isos)
            vp.set_edges(edges)
        self.window.selection.set(selected)
        self._redraw()

    def _hold(self):
        """Edges on, isocurves off and nothing gold, until close()."""
        looks = {}
        for vp in self.window.all_viewports():
            looks[vp] = (vp._iso_override, vp._edge_override)
            vp.set_isocurves(False)
            vp.set_edges(True)
        self._held = (list(self.window.selection.ids), looks)
        self.window.selection.set([])

    def _redraw(self):
        for vp in self.window.all_viewports():
            vp._on_tess_done()
