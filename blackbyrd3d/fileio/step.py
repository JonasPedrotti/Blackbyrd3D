"""STEP import/export via OCCT."""

from __future__ import annotations

import os
import re
import uuid

import numpy as np

from ..core import blocks, geometry, occ
from ..core.occ import (
    IFSelect_ReturnStatus, STEPControl_Reader, STEPControl_StepModelType,
    STEPControl_Writer, TopExp_Explorer,
)
from ..core.scene import GROUP_SEP
from ..utils.units import TO_MM, converted_note
from .progress import Progress

# The unit a STEP file is written in, by document unit; OCCT's own names.
_WRITE_UNIT = {"mm": "MM", "cm": "CM", "m": "M", "in": "INCH", "ft": "FT"}

# What a file says its lengths are in, as OCCT reads it back: SI units by
# their full name, the rest by the name the file gives them.
_FILE_UNIT = {"millimetre": "mm", "centimetre": "cm", "metre": "m",
              "inch": "in", "foot": "ft", "feet": "ft"}


def export_step(shapes: list, path: str, units: str = "mm") -> int:
    """Write `shapes` as STEP; returns how many meshes it had to leave out.

    The file is written in the drawing's unit and says so. Writing an inch
    drawing's numbers under the default millimetre label made a 1 in cube a
    1 mm one everywhere else (#101).

    STEP carries BREP and nothing else, so an imported mesh cannot go
    in one. Handing the writer a mesh anyway raised a pybind overload
    TypeError, which reached the user as a wall of OCP signatures.
    """
    from OCP.Interface import Interface_Static
    from ..core.mesh import MeshShape
    writer = STEPControl_Writer()
    writer.Model().SetLocalLengthUnit(TO_MM[units])
    # The unit the file is written in is a session setting in OCCT, not the
    # writer's, so it is put back for whatever writes next.
    before = Interface_Static.CVal_s("write.step.unit")
    Interface_Static.SetCVal_s("write.step.unit", _WRITE_UNIT[units])
    try:
        skipped = 0
        for shape in shapes:
            if isinstance(shape, MeshShape):
                skipped += 1
                continue
            status = writer.Transfer(
                shape, STEPControl_StepModelType.STEPControl_AsIs)
            if status != IFSelect_ReturnStatus.IFSelect_RetDone:
                raise IOError("STEP transfer failed for a shape")
        if skipped == len(shapes):
            raise ValueError(
                "STEP cannot carry mesh objects, and every object here is "
                "one. Export to OBJ, STL or 3MF instead.")
        if writer.Write(path) != IFSelect_ReturnStatus.IFSelect_RetDone:
            raise IOError(f"Could not write STEP file: {path}")
    finally:
        Interface_Static.SetCVal_s("write.step.unit", before or "MM")
    return skipped


def _file_unit(reader) -> str | None:
    """The unit the file's lengths are in, as one of ours where it is one."""
    from OCP.TColStd import TColStd_SequenceOfAsciiString
    lengths = TColStd_SequenceOfAsciiString()
    reader.FileUnits(lengths, TColStd_SequenceOfAsciiString(),
                     TColStd_SequenceOfAsciiString())
    if not lengths.Length():
        return None
    name = lengths.Value(1).ToCString().strip().lower()
    return _FILE_UNIT.get(name, name)


def import_step(path: str, units: str = "mm",
                notes: list | None = None, progress=None) -> list:
    """Returns a list of top-level TopoDS_Shapes from the file, in `units`.

    OCCT converts from whatever unit the file declares; `notes` hears when
    that was not the drawing's own."""
    report = progress or Progress()
    reader = STEPControl_Reader()
    report(0.02, "Reading the file…")
    if reader.ReadFile(path) != IFSelect_ReturnStatus.IFSelect_RetDone:
        raise IOError(f"Could not read STEP file: {path}")
    # After ReadFile, which sets it back to the session's millimetres.
    reader.SetSystemLengthUnit(TO_MM[units])
    source = _file_unit(reader)
    if notes is not None and source and source != units:
        notes.append(converted_note(source, units))
    report(0.4, "Converting the shapes…")
    reader.TransferRoots()
    return _top_level_shapes(reader)


def _top_level_shapes(reader) -> list:
    shapes = []
    for i in range(1, reader.NbShapes() + 1):
        shape = reader.Shape(i)
        if shape.IsNull():
            continue
        # unpack top-level compounds into individual objects
        if shape.ShapeType() == occ.COMPOUND:
            it = TopExp_Explorer(shape, occ.SOLID)
            found = False
            while it.More():
                shapes.append(it.Current())
                found = True
                it.Next()
            if not found:
                shapes.append(shape)
        else:
            shapes.append(shape)
    return shapes


# ------------------------------------------------------------ assemblies

# What some exporters, OCCT among them, call every instance: no name at all
_NO_NAME = re.compile(r"^(NAUO\d*|SOLID|COMPOUND|=>\[[\d:]*\]|)$",
                      re.IGNORECASE)


def import_step_items(path: str, units: str = "mm",
                      notes: list | None = None,
                      progress=None) -> list | None:
    """The file's parts as [(name, shape, meta)] for `_add_items`, the way
    the CAD program built it, or None when it holds no assembly.

    Each assembly becomes a block, named as in the CAD tree, holding the
    parts placed directly in it; every placed assembly is a group, its
    sub-assemblies groups inside it, so a click picks the whole assembly
    and ungrouping opens it a level. A part keeps its name and colour.
    An assembly placed twice shares its geometry between both.
    """
    from OCP.STEPCAFControl import STEPCAFControl_Reader
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDF import TDF_LabelSequence
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFApp import XCAFApp_Application
    from OCP.XCAFDoc import XCAFDoc_DocumentTool

    app = XCAFApp_Application.GetApplication_s()
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    app.InitDocument(doc)
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, TO_MM[units] / 1000.0)
    report = progress or Progress()
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(True)
    report(0.02, "Reading the file…")
    if reader.ReadFile(path) != IFSelect_ReturnStatus.IFSelect_RetDone:
        raise IOError(f"Could not read STEP file: {path}")
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    report(0.4, "Converting the shapes…")
    if not reader.Transfer(doc):
        return None
    roots = TDF_LabelSequence()
    tool.GetFreeShapes(roots)
    roots = [roots.Value(i) for i in range(1, roots.Length() + 1)]
    if not any(tool.IsAssembly_s(label) for label in roots):
        return None
    source = _file_unit(reader.ChangeReader())
    if notes is not None and source and source != units:
        notes.append(converted_note(source, units))
    report(0.9, "Building the assemblies…")
    return _Tree(tool).items(roots)


def _label_name(label) -> str:
    from OCP.TDataStd import TDataStd_Name
    found = TDataStd_Name()
    if not label.FindAttribute(TDataStd_Name.GetID_s(), found):
        return ""
    return found.Get().ToExtString().strip()


def _matrix(location) -> np.ndarray:
    trsf = location.Transformation()
    m = np.eye(4)
    for r in range(3):
        for c in range(4):
            m[r, c] = trsf.Value(r + 1, c + 1)
    return m


class _Tree:
    """Walks an XCAF document into Blackbyrd's blocks and groups."""

    def __init__(self, tool):
        self.tool = tool
        self.blocks: dict = {}       # assembly label entry -> block entry
        self.out: list = []
        self.count = 0

    def items(self, roots) -> list:
        for label in roots:
            name = _label_name(label) or "Assembly"
            if self.tool.IsAssembly_s(label):
                self._place(label, name, np.eye(4), [], None)
            else:
                self._loose(label, name, np.eye(4), [], None)
        return self.out

    def _key(self) -> str:
        self.count += 1
        return f"step-{uuid.uuid4().hex[:8]}-{self.count}"

    def _color(self, *labels):
        from OCP.Quantity import Quantity_Color
        from OCP.XCAFDoc import XCAFDoc_ColorTool, XCAFDoc_ColorType
        found = Quantity_Color()
        for label in labels:
            if label is None:
                continue
            for kind in (XCAFDoc_ColorType.XCAFDoc_ColorSurf,
                         XCAFDoc_ColorType.XCAFDoc_ColorGen):
                if XCAFDoc_ColorTool.GetColor_s(label, kind, found):
                    return (found.Red(), found.Green(), found.Blue())
        return None

    def _face_color(self, part):
        """A part coloured face by face rather than as a whole takes the
        colour of its first coloured face."""
        from OCP.TDF import TDF_LabelSequence
        subs = TDF_LabelSequence()
        self.tool.GetSubShapes_s(part, subs)
        for i in range(1, subs.Length() + 1):
            color = self._color(subs.Value(i))
            if color is not None:
                return color
        return None

    def _components(self, assembly) -> list:
        """(component label, what it places, its location) per child."""
        from OCP.TDF import TDF_Label, TDF_LabelSequence
        comps = TDF_LabelSequence()
        self.tool.GetComponents_s(assembly, comps, False)
        out = []
        for i in range(1, comps.Length() + 1):
            comp = comps.Value(i)
            ref = TDF_Label()
            if not self.tool.GetReferredShape_s(comp, ref):
                continue
            out.append((comp, ref, self.tool.GetLocation_s(comp)))
        return out

    def _block(self, assembly, name: str) -> dict:
        """The block an assembly is: its own parts, each in the assembly's
        own coordinates, and where each lands among the block's shapes."""
        from OCP.TCollection import TCollection_AsciiString
        from OCP.TDF import TDF_Tool
        entry_text = TCollection_AsciiString()
        TDF_Tool.Entry_s(assembly, entry_text)
        key = entry_text.ToCString()
        found = self.blocks.get(key)
        if found is not None:
            return found
        shapes, at, names, colors = [], {}, [], []
        for index, (comp, ref, location) in enumerate(
                self._components(assembly)):
            if self.tool.IsAssembly_s(ref):
                continue
            part = self.tool.GetShape_s(ref)
            if part.IsNull():
                continue
            at[index] = []
            bodies = _bodies(part)
            child = _instance_name(comp, ref)
            color = self._color(comp, ref) or self._face_color(ref)
            for n, solid in enumerate(bodies, 1):
                at[index].append(len(shapes))
                shapes.append(blocks.moved(solid, location.Transformation()))
                names.append(child if len(bodies) == 1
                             else f"{child} {n:02d}")
                colors.append(color)
        entry = {"id": uuid.uuid4().hex[:8], "name": name, "shapes": shapes,
                 "at": at, "names": names, "colors": colors}
        self.blocks[key] = entry
        return entry

    def _place(self, assembly, name: str, matrix, groups: list, inherit):
        """One placed assembly: its parts as members of its block, its
        sub-assemblies placed inside its group."""
        groups = [*groups, self._key()]
        entry = self._block(assembly, name)
        own = self._color(assembly) or inherit
        for index, (comp, ref, location) in enumerate(
                self._components(assembly)):
            child = _instance_name(comp, ref)
            color = self._color(comp) or own
            if self.tool.IsAssembly_s(ref):
                self._place(ref, _label_name(ref) or child,
                            matrix @ _matrix(location), groups, color)
                continue
            color = self._color(comp, ref) or self._face_color(ref) or own
            members = entry["at"].get(index, ())
            for n, at in enumerate(members, 1):
                base = entry["shapes"][at]
                placed = blocks.place(base, matrix)
                member = at
                if placed is None:
                    member = None
                    placed = geometry.apply_matrix(base, matrix)
                label = child if len(members) == 1 else f"{child} {n:02d}"
                meta = {"group": GROUP_SEP.join(groups),
                        "block": {"id": entry["id"], "name": entry["name"],
                                  "shapes": entry["shapes"],
                                  "names": entry["names"],
                                  "colors": entry["colors"],
                                  "member": member}}
                if color is not None:
                    meta["color"] = color
                self.out.append((label, placed, meta))

    def _loose(self, label, name: str, matrix, groups, inherit):
        """A part beside the assemblies, at the top of the file."""
        color = self._color(label) or self._face_color(label) or inherit
        bodies = _bodies(self.tool.GetShape_s(label))
        for n, solid in enumerate(bodies, 1):
            meta = {"color": color} if color is not None else {}
            if groups:
                meta["group"] = GROUP_SEP.join(groups)
            self.out.append((name if len(bodies) == 1 else f"{name} {n:02d}",
                             solid, meta))


def _instance_name(comp, ref) -> str:
    """What a placed part is called: its instance name, as the CAD tree
    shows it, unless the exporter left only a stand-in there."""
    own = _label_name(comp)
    if _NO_NAME.match(own):
        return _label_name(ref) or "Part"
    return own


def _bodies(shape) -> list:
    """A part's solids, each its own object; a part with none, whole."""
    if shape.IsNull():
        return []
    if shape.ShapeType() != occ.COMPOUND:
        return [shape]
    found = []
    it = TopExp_Explorer(shape, occ.SOLID)
    while it.More():
        found.append(it.Current())
        it.Next()
    return found or [shape]


def export_step_tree(scene, objs: list, path: str) -> int | None:
    """Write `objs` as a STEP assembly, the way import_step_items reads
    one back; None, writing nothing, when none of them is grouped or in a
    block, which export_step writes as it always has.

    Every group is an assembly, named after the block its own pieces
    belong to, or "Group". Placed blocks share one assembly between them,
    as they share their geometry here, and the same part placed twice is
    one part. Each piece keeps its name and its colour.
    """
    if not any(o.group_id or o.block_id for o in objs):
        return None
    from OCP.Interface import Interface_Static
    from OCP.STEPCAFControl import STEPCAFControl_Writer
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFApp import XCAFApp_Application
    from OCP.XCAFDoc import XCAFDoc_DocumentTool
    from ..core.mesh import MeshShape

    units = scene.units
    app = XCAFApp_Application.GetApplication_s()
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    app.InitDocument(doc)
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, TO_MM[units] / 1000.0)
    kept = [o for o in objs if not isinstance(o.shape, MeshShape)
            and blocks.shareable(o.shape)]
    skipped = len(objs) - len(kept)
    if not kept:
        raise ValueError(
            "STEP cannot carry mesh objects, and every object here is "
            "one. Export to OBJ, STL or 3MF instead.")
    _Writer(scene, doc).build(kept, os.path.splitext(os.path.basename(path))[0])

    writer = STEPCAFControl_Writer()
    writer.SetNameMode(True)
    writer.SetColorMode(True)
    before = Interface_Static.CVal_s("write.step.unit")
    Interface_Static.SetCVal_s("write.step.unit", _WRITE_UNIT[units])
    try:
        if not writer.Transfer(doc, STEPControl_StepModelType.STEPControl_AsIs):
            raise IOError("STEP transfer failed")
        if writer.Write(path) != IFSelect_ReturnStatus.IFSelect_RetDone:
            raise IOError(f"Could not write STEP file: {path}")
    finally:
        Interface_Static.SetCVal_s("write.step.unit", before or "MM")
    return skipped


def _location(matrix):
    from OCP.TopLoc import TopLoc_Location
    return TopLoc_Location(blocks._trsf(matrix))


# a piece named as an instance, "Hebel.par:1", is the part "Hebel.par"
_INSTANCE = re.compile(r"^(.*\S):\d+$")


class _Writer:
    """Builds the XCAF document a scene's groups and blocks make."""

    def __init__(self, scene, doc):
        from OCP.XCAFDoc import XCAFDoc_DocumentTool
        self.scene = scene
        self.tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
        self.colors = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
        self.parts: dict = {}        # (geometry, name) -> part label
        self.assemblies: dict = {}   # block id -> assembly label

    def build(self, objs, name: str):
        root = {"objs": [], "kids": {}}
        for o in objs:
            node = root
            # a block placed without a group of its own is one all the same
            chain = group_chain_of(o) or (
                [f"block-{o.id}"] if o.block_id else [])
            for gid in chain:
                node = node["kids"].setdefault(gid, {"objs": [], "kids": {}})
            node["objs"].append(o)
        if len(root["kids"]) == 1 and not root["objs"]:
            # one assembly is the file's root, standing where it is
            self._assembly(next(iter(root["kids"].values())), shared=False)
        else:
            # several things side by side: a root assembly holds them, so
            # the blocks among them can share theirs, as a CAD file would
            self._name(self._assembly(root, shared=False)[0], name)
        self.tool.UpdateAssemblies()

    def _name(self, label, text):
        from OCP.TCollection import TCollection_ExtendedString
        from OCP.TDataStd import TDataStd_Name
        TDataStd_Name.Set_s(label, TCollection_ExtendedString(text))

    def _paint(self, label, obj):
        from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
        from OCP.XCAFDoc import XCAFDoc_ColorType
        r, g_, b = self.scene.color_of(obj)
        self.colors.SetColor(label, Quantity_Color(r, g_, b, Quantity_TOC_RGB),
                             XCAFDoc_ColorType.XCAFDoc_ColorSurf)

    def _part(self, obj):
        """The part label for obj's geometry, unplaced, made once."""
        from OCP.TopLoc import TopLoc_Location
        bare = obj.shape.Located(TopLoc_Location())
        match = _INSTANCE.match(obj.name or "")
        name = match.group(1) if match else (obj.name or "Part")
        key = (blocks._identity(bare), name)
        found = self.parts.get(key)
        if found is None:
            found = self.tool.AddShape(bare, False)
            self._name(found, name)
            self._paint(found, obj)
            self.parts[key] = found
        return found

    def _placement(self, node):
        """(block id, where the block is placed) when node is one placed
        block whose pieces share its geometry, else (block id, None)."""
        ids = {o.block_id for o in node["objs"]}
        bid = next(iter(ids)) if len(ids) == 1 else None
        if bid is None or bid not in self.scene.block_defs:
            return None, None
        found = [self.scene.instance_base(o) for o in node["objs"]]
        if not found or any(f is None for f in found):
            return bid, None
        first = found[0][1]
        if not all(np.allclose(f[1], first, atol=1e-9) for f in found):
            return bid, None
        return bid, first

    def _assembly(self, node, shared=True):
        """(the assembly label for node, where it is placed or None when
        its pieces are in world coordinates)."""
        bid, at = self._placement(node)
        if shared and at is not None and bid in self.assemblies:
            return self.assemblies[bid], at
        frame = at if shared and at is not None else np.eye(4)
        back = np.linalg.inv(frame)
        label = self.tool.NewShape()
        self._name(label, self.scene.block_defs[bid]["name"]
                   if bid in self.scene.block_defs else "Group")
        for o in node["objs"]:
            own = back @ _matrix(o.shape.Location())
            comp = self.tool.AddComponent(label, self._part(o),
                                          _location(own))
            self._name(comp, o.name or "Part")
        for kid in node["kids"].values():
            sub, sub_at = self._assembly(kid)
            where = back @ (sub_at if sub_at is not None else np.eye(4))
            comp = self.tool.AddComponent(label, sub, _location(where))
            self._name(comp, _label_name(sub))
        if shared and at is not None:
            self.assemblies[bid] = label
        return label, (at if shared else None)


def group_chain_of(obj) -> list:
    return obj.group_id.split(GROUP_SEP) if obj.group_id else []
