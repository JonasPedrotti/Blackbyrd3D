# Changelog

## Unreleased

- **Guides meet edges.** Int snaps where the line running level from a
  guide crosses an edge.
- **Snapping no longer stalls in cut drawings and big scans.** Clipping
  planes and scans of many million points hold up the cursor far less, and
  a hidden scan costs nothing. Mid on a cut edge is its true middle.
- **SetPt and ProjectToCPlane take every joined curve.** Polylines from
  Rhino files and curves with arcs in them were refused.
- **SetPt keeps its axes.** X, Y and Z stay as last chosen until the
  program closes.
- **Vertical nodes in Wyrm.** View > Vertical Nodes runs the graph from top
  to bottom instead of left to right, and turns the one that is open.
- **Line in Wyrm.** A straight line between two points.

## 0.24.0

- **DraftAngle on single faces.** Faces held with Ctrl+Shift are drafted
  alone. Neutral=Plane keeps the faces' size at a plane through a picked
  point.
- **Pull direction drawn as an arrow.** DraftAngle and DraftAnalysis have a
  Pull option that draws another pull direction than the CPlane's Z.
- **DraftAnalysis with a parting plane.** Its Parting option takes a point:
  faces on the other mould half no longer show as undercuts.
- **TweenCurves takes edges.** Edges held with Ctrl+Shift, or clicked at
  its prompts, work like curves. A typed count shows the curves at once
  as thin grey lines; they land on the current layer, and Group puts them
  in one group. Count and Group are kept until the program closes.
- **SelSrf skips clipping planes.**
- **Move Vertical on held points goes up.** A base point clicked on a face
  no longer turns the CPlane to that face.
- **Delete from the part list.** Pressing Delete on a row of the Face or
  Whole object list deletes that face or object right away.
- **Cap closes untidy openings.** Borders a hair out of plane, slivers and
  gaps an old Join stretched shut are closed within up to 10x the
  tolerance; the command line says how far it went.
- **BooleanUnion caps open polysurfaces first.** No more bare "Boolean
  union failed" when one of them is open.
- **No command leaves broken geometry.** A result with zero-length or
  stretched edges or a flat solid is undone with a message, Join included.
- **Big Rhino files open faster.** Hatches and turned blocks take less
  work, and the computer stays usable meanwhile.
- **Lighter meshes for dense freeform parts.** Smaller files that open
  faster, with fewer lines on such faces. Older files are meshed again
  the first time they open.
- **Safer clean-up in the background.** Closed panels and windows are
  cleared away between two actions only, which rules out one kind of
  sudden crash.
- **Smaller .byrd files.** Drawings take a quarter to almost half less
  space. One with a lot of geometry needs 0.24.0 or newer to open; smaller
  ones still open in older versions.
- **Big plans run smoother, above all while they are dragged.** Picking,
  moving and copying thousands of curves answers sooner, an Alt drag
  starts at once, and every frame is drawn faster.
- **No object replaces another by chance.** In drawings of tens of
  thousands of objects a new one could take the place of an old one.

## 0.23.0

- **Export remembers where it went.** Folder and format of the last export
  are offered again until the app closes.
- **Mesh quality on a slider.** STL, OBJ, 3MF and FBX exports pick Draft to
  Ultra, each step showing its file size.
- **Live mesh preview on export.** While the quality is chosen, the objects
  show the exported mesh with its triangle edges.
- **Draft meshes coarser.** An export no longer reuses a finer mesh left
  from the screen, so each quality really differs.
- **Gumball leaves a ghost.** While dragging, faint outlines show where
  the objects started.
- **Gumball remembers a typed move distance.** Clicking a move arrow offers
  it again until the app closes, Enter takes it.
- **CloseCurve keeps the selection.** The closed curves stay picked.
- **No drawing on a face from a shared corner or edge.** Where other faces
  meet it, the first point keeps the CPlane.
- **Alt copies a held curve segment.** Dragging it with the gumball and Alt
  copies it off as a line, the curve stays as it was.
- **AppInt only in parallel views.** In perspective edges of stacked solids
  seemed to cross almost everywhere.
- **Band with curve parts keeps the whole gumball.** Segments and points of
  curves caught with faces or edges of solids move and stretch along.
- **Chamfer and fillet on edges meeting at a corner.** Where picking them
  together broke the corner, they are worked one after another.
- **Shift and Ortho follow the cursor on screen.** The axis or diagonal
  is the one drawn toward the cursor, so a line from a raised corner runs
  where you point in perspective too.
- **3Point rectangle follows its axis.** The width point runs along the line
  square to the first edge; Ctrl+click still stands it upright.
- **Guide lines snap to edges.** The line through two guides snaps where it
  crosses an edge, ahead of Near; a guide tapped on a face stays on it.
- **Simulate.** Runs the robot along its paths with a timeline to play,
  pause and click through; red marks show points it can't reach and parts
  in the way.
- **Tool centre point.** Tool marks the tool on the robot and the point it
  works at, its axis read off the nozzle; it moves along when posed.
- **Tool paths with a tool angle.** Path picks edges, takes drawn curves or
  finds where parts meet, such as weld seams; ToolAngle stands the tool half
  way between the faces, tipped and leant, with a live preview.
- **MergeAllCoplanarFaces no longer crashes.** A flat sliver with an edge
  of no length merges into its neighbour instead of closing the app.
- **Pose: live collisions, chain on right-click, faster.** Parts turn red
  while dragged, in milliseconds; right-click on Pose pulls the whole chain;
  Home and grabbing again are quick, and files save without meshes inside.

- **Motors and Shift+drag in Pose.** A joint can run at a speed or follow a
  function, started with Play; Shift+drag in Pose pulls the whole chain.
- **Gears and racks.** Gear lets one joint drive another at a ratio, read
  off the parts and changed in the Joints panel; either joint moves the
  other. Older releases open such files without the coupling.
- **Collisions in Pose.** Parts that run into others turn red and are
  named, without stopping the motion.
- **SplitFace and InsetFace.** Split a face with curves or drawn lines, or
  inset it into a smaller copy with trapezoids round it, and the object
  stays one piece. A held face shows the extrude box on the Gumball again:
  the box extrudes, the arrow only moves.
- **Draw on a face.** The first point of a drawing command, picked over a
  flat face, lands on it, and the rest of the command draws on the face's
  plane. The grid and the CPlane stay as they were.
- **MeshToBrep makes spline walls and their fillets exact.** Walls extruded
  from a curve, such as gear flanks, become one spline face each, and so
  does a fillet along such a wall's edge, also where it meets other
  fillets in a mitre.
- **Section hatches hold together zoomed in close.** A cap far from its
  plane origin no longer turns to noise, hatch lines keep a minimum
  spacing and stay hairlines, ambient occlusion fades where its depth
  runs out, and zooming in stops where the picture still holds.
- **Top views band and snap what stands above them.** Upright edges are
  held by a Ctrl+Shift band and snap, Ctrl+Shift on such an edge asks
  point or edge, and stacked snaps show the same names every time.
- **Zoom Selected frames picked points.** Points held with Ctrl+Shift and
  points picked out of a scan are framed instead of "Nothing selected".

## 0.22.0

- **MergeAllCoplanarFaces takes caps on twisted faces.** A cap over a notch
  in a slightly twisted face merges with it when it follows the face
  within the tolerance.
- **End faces of arches from Rhino move and scale.** Move, Scale1D and the
  gumball stretch the vault along instead of refusing or adding a block.
- **Big groups move, scale, mirror and copy fluidly.** Floor plans of
  thousands of curves follow the cursor at once, without the wait of
  several seconds on picking, starting and letting go.
- **Alt copies of big groups come faster.** Copying a floor plan with the
  gumball takes about half as long, and stretching it one way is quicker.
- **Long edges are picked zoomed in.** An edge running past the camera
  takes the click and Near snaps to it, and edges beside curved faces or
  from Rhino files move.
- **BooleanUnionMerge no longer crashes on squashed round faces.** Flat
  faces left over from a flattened rounding merge like any other.
- **Edges ending partway along a side move further.** The face below folds
  at that corner instead of refusing the move.
- **Corners of some extruded and imported solids move again.** Polylines
  with arcs take fillets after a move as well.
- **BooleanUnion closes gaps and steps within the tolerance.**
  BooleanUnionMerge no longer leaves a bad surface across them.
- **Closing a view or window while it is still working no longer crashes.**
  Meshing, measuring and the update check end quietly.
- **Ctrl+Shift in a group lights the part its list points at.** Face, edge
  or segment, as the whole object already did.
- **The gumball's scale box stands at a clipping plane's slab.** Along the
  normal it sits on the slab's face and follows it while you drag.
- **Curves of two points bend.** Curve and InterpCrv put control points
  between the two ends, ready to be pulled.
- **Control points on screen snap.** With the Point snap on, picks and
  drags land on every control point that is showing, and a control point
  dragged with the mouse takes every snap itself.
- **No more segments without length.** A curve's point dropped exactly on
  its neighbour is refused with a message, by gumball, mouse and commands.
- **Sections and elevations have tabs of their own (prototype).** This is
  a first version and may still change. SectionView: draw a line in plan,
  click the side to look toward, and the cut opens square on.
  Lines, text and dimensions drawn there stay in it and move with it, and
  the line in plan carries its letters and arrows, in three styles.
  In 3D it shows the same way, and cuts the model while it is picked.
- **Sections go on a sheet as they are.** Place on Sheet, or View in Detail,
  puts one in at scale, locked, titled and following its section, with the
  marks on the plans, in PDF, SVG and DXF too.
- **Dimensions read right from every side.** Drawn in Back, Left, Bottom or
  a section looking that way, their figures are no longer mirrored.
- **Dimension figures print clean.** Dimensions and level marks in a detail
  have their figures filled, not traced in thick lines, and text in a detail
  goes out in the sheet's DXF.

## 0.21.1

- **Meshes show in Technical details.** Their edges and outlines are drawn
  on the sheet, in PDF and in DXF, hide what stands behind them, are cut
  by sections and plot finer than other lines unless given a print width.
- **Int snaps where edges go through faces.** Solids, surfaces and curves
  that run into each other snap at the points where an edge passes
  through a face, without a boolean first.
- **The city quarter has an underground garage.** The example's section
  now cuts through a hall on columns below the building.
- **A maximised window works again after minimising.** With a second
  monitor on the left it came back frozen and took no clicks.
- **Double-click or Alt+click a curve to add a control point.** On a
  curve showing its points, a marker follows the cursor with the distance
  to the nearer neighbour and the snap it keeps to.
- **Merge coplanar faces works beside round ones.** Flat faces a hair
  out of line stayed split when the solid also had a curved face.
- **Extrude goes out of standing curves.** A flat curve extrudes along
  its own normal, sideways when it stands; the new Direction option sets
  another way by two points or an axis.
- **Turned solids stay true far from home.** At survey coordinates a
  rotated solid was drawn a few millimetres beside itself; files saved
  that way are drawn right again when opened.

## 0.21.0

- **Crashes are easy to report.** After a crash, the next start shows
  what went wrong, with a button to copy it and open a GitHub issue.
- **The gumball sets a clipping plane's slab.** Its scale box along the
  plane's normal scales the slab thickness, or drags out a new slab.
- **Black cuts get a white hatch background.** A cut whose hatch lines
  and background would both be black, as on a black layer, lies on white.
- **Snap guides stay true far from home.** With Project on, the line down
  from a snap no longer leans sideways at survey coordinates, nor do the
  tracking guides.
- **Intersect makes lean curves.** Where free-form surfaces meet, the
  curve has a few control points or is a line, not hundreds of points.
  Selected objects are intersected at once, every pair, and the curves
  come back selected.
- **Trim leaves no slivers.** A cutter grazing an object no longer leaves
  hair thin pieces behind, and an object it only grazes is left alone.
- **Twisted flat surfaces are drawn true.** A large surface bent a few
  centimetres out of flat is shown within the tolerance, so what meets it
  no longer seems to pass through or stop short.
- **Trim with faces, crossing windows and intersection curves.** Held faces
  cut, a right to left window trims every part it crosses, curves lying on
  an object cut it there, and a polysurface comes apart only where it was
  cut. A column trimmed flush with a slab is clicked by its outline.
- **SetPt keeps the selection.** Picked objects stay picked, held faces,
  edges and points stay held where they went.
- **Show selected picks whole groups.** A click brings back the whole
  hidden group, Ctrl+Shift+click one object of it.
- **MeshToBrep finds more round faces.** Fillets cut by slanted faces,
  mitred inner fillets, blends between rounds and corner balls become exact
  cylinders, tori and spheres, and a large mesh no longer freezes the window.
- **Move and Rotate show the objects live again.** They follow the cursor
  before the click, and grey lines mark where they were picked up.
- **Offset works on lines and curves above the CPlane.** A single line
  offsets in the CPlane, the pick lands under the cursor on the curve's own
  height, small circles no longer crash, and polyline corners stay sharp
  past a short leg.
- **The Linux dock shows Blackbyrd3D.** On Wayland desktops such as COSMIC
  the AppImage appeared as "py" with a gear icon.
- **Solids reach Rhino as polysurfaces.** Some trimmed solids were saved to
  .3dm as broken meshes because Rhino refused one of their trims.
- **Copied clipping planes open where Rhino shows them.** Moved or flipped
  copies of a clipping plane came in from .3dm as the original.
- **Clipping planes with a thickness.** Thickness in Properties keeps a slab
  around the plane; while a plane is moved its cut follows live, and a slab
  shows where its middle meets the model.
- **Attach files by link.** Attach, or a drop on the window, places a model
  or point cloud whose geometry stays in its own file, so a scan keeps the
  drawing small. Drawings with attached files need this version to open.
- **Point clouds open faster.** Attached files are cached after their first
  read, and a scan of millions of points opens in about a third of the time.
- **Relink and reload attached files.** A drawing tells which attached files
  are missing and lets you point them at their new place; Relink and Reload
  swap or refresh a file while every copy stays where it stands.
- **Insert a file as a block.** Insert offers FromFile, which places a model
  or scan at a point, embedded or linked; Embed keeps an attached file in the
  drawing.
- **View keys keep the command running.** F1 to F4 turn the view in the
  middle of a command without ending it, like the display keys already did.
- **Mirror keeps the original.** Copy is on when Mirror starts; turned off,
  it stays off until the program is closed.
- **Copied groups stay groups.** Copy, paste, Alt with the gumball and the
  arrays make a group of its own instead of loose objects, and the list of
  stacked objects names a group as one row.
- **A held move snaps onto faces.** Move along a held line or Vertical
  offers Int where that line passes through a face, so a part lands on a
  slab's top.
- **A clipping plane's cut snaps.** The outline it cuts through a solid or
  surface offers Mid, Center, Quad and Near like any curve.

## 0.20.0

- **Examples in the Help menu.** Help > Examples opens the example models and
  the Wyrm graph at any time, as copies.
- **Layout tools on the toolbar.** While a layout is open the toolbar has
  DetailMove, ScaleBar, NorthArrow, SaveLayout and LoadLayout; in model space
  they stay away.
- **North arrows.** NorthArrow places one on a layout, in five styles. It
  turns with the view of its detail.
- **Scale bars can be edited.** A scale bar is picked, moved and copied like
  anything on a sheet, follows the scale of its detail, and has seven styles,
  its lengths, units, labels and colour in Properties.
- **Save a layout and load it elsewhere.** SaveLayout writes a sheet to a
  `.prynt` file, LoadLayout adds it to any drawing.
- **The app icon matches a monochrome icon theme.** On COSMIC and KDE,
  with a theme such as YAMIS, the dock and app menu get a one-colour
  Blackbyrd3D icon. Settings > Display > App icon picks it by hand.
- **Fillet and Chamfer have an All option.** It rounds or bevels every edge
  of a solid, or every corner of a polyline, at once. After a click on a
  single line it takes the whole outline the line belongs to.
- **Fillet and Chamfer remember the last size.** The radius or distance
  used last, on curves or solids, is offered again until the program is
  closed.
- **Fillet and Chamfer light up curves too.** The line or side of a
  polyline a click would take lights up first, as edges do, and with All
  the whole object.
- **Fillet and Chamfer keep to the edges you pick.** A corner beside an
  earlier fillet no longer takes the next side along; SelectChain still
  picks the whole run.
- **FilletCorners and ChamferCorners reach every corner.** Outlines joined
  from lines drawn one by one, or made of a line and an arc, no longer
  keep sharp corners or fail.

## 0.19.0

- **The AppImage puts itself in the app menu.** Its first start adds
  Blackbyrd3D with its icon, without asking about file types first.
- **Panels dock on any side again.** Docking Properties or Layers left, top
  or bottom, or stacking them as tabs, no longer grows the window without
  end, also not when the window is resized, and a layout saved that way
  opens normally again.
- **MergeAllCoplanarFaces works on geometry from Rhino.** Flat faces that
  came in as NURBS merge too.
- **Saving Rhino geometry as .3dm no longer crashes.** Solids with small
  gaps at their corners are written, and read, as closed solids instead of
  meshes or open surfaces.
- **Polysurfaces extrude into one clean solid.** The gumball leaves the far
  faces held, SetPt levels them even across steps, and extrusions and
  unions that would come out flat, broken or incomplete are refused.
- **See what you are about to pick.** Where a command asks for a face or an
  edge, such as Mate, PushPull or FilletEdge, the one under the cursor
  lights up in every view, and the click takes exactly that one. Zoomed in
  on a tall part in Top or Front, it is no longer the face on the far side.
  Holding Ctrl+Shift does the same: the face, edge or corner a click would
  pick lights up first.
- **Mate works on geometry from Rhino.** Flat and round faces that came in
  as NURBS are taken, only faces Mate can use light up, and a click on
  another one asks again instead of ending the command.
- **Mate does screws, corners and copies.** Round edges seat a part centred
  and flush, as a screw in its hole, corners and the ends or middle of an
  edge go to a point. Angle turns the part, Copy=Yes puts a copy in every
  hole you click, and a locked part can be the target.
- **Parts turn and slide on joints.** Hinge and Slider join two parts, Pose
  drags them in the model, and the Joints panel has a slider, a home and
  limits for each. Closed mechanisms move as one: pull an excavator's boom
  and its cylinders follow, or push a cylinder and the boom lifts. In Pose
  a SpaceMouse moves the part you click. Joints are optional and hold
  nothing back.
  Files with joints need this version. A right-click on the toolbar shows
  Mate, Hinge, Slider and Pose there, as Assembly.
- **New example: an excavator arm.** It opens from the welcome screen in
  place of the stool, with joints to move and a workshop sheet.
- **A dropped drawing opens at once when nothing is open.** The question
  whether to open or import it only comes with a drawing already there.
- **Byrdie shows how to pick parts.** A new tip after the display modes:
  Ctrl+Shift+click takes a single face, edge or corner, with the cube there
  to try it on.
- **Byrdie explains joints.** A new tip after Structure opens the Joints
  panel, in an empty drawing with a drawer on a slider to pull open. The
  Structure tip shows the same cabinet as a group, unfolded in the tree.
- **Zoom Extents finds models at survey coordinates.** It took them for a
  single point and zoomed into nothing.

## 0.18.1

- **The Linux AppImage starts again.** It stopped right away with
  "python3.12: Not a directory".

## 0.18.0

- **Sheets have their own undo.** Undo on a sheet takes back only what was
  done on the paper, undo in the model only what was done to the model.
  Opening a drawing can no longer be undone, a click on a detail while
  drawing stays on the paper, and a sheet's toolbar leaves out planes,
  surfaces, solids, booleans and CAM.
- **Recent files show more of their path.** The welcome screen names the
  folder above a document's folder too, as Projects/Housing.
- **Detail display, tidied.** Hidden lines are a switch of Technical
  instead of a mode of their own, Ghosted is offered, and on a sheet the
  pane's menu sets the detail's mode. A detail's Properties come in View,
  Label and Visibility sections, with corners picked on a small frame, and
  scales read 1:1.000. Older drawings open unchanged.
- **DXF export fixed.** A drawing with a layer called 0 exports again,
  picking DXF in the chooser writes DXF, texts go out as DXF text, and an
  export of picked objects holds only their layers. The chooser starts on
  .byrd and lists .byrd, .3dm, DXF, STL and STEP first.
- **Move a detail's content exactly.** `detailmove` puts a point of the
  model onto a point of the sheet, a corner of the detail's frame say,
  inside a detail or on one only picked on the sheet.
- **Detail labels.** A line of text over the scale, the scale on or off,
  any of the four corners, an offset from it, a size and a white
  background, all in Properties.
- **Orthophotos in details.** A detail on a sheet shows the model's
  pictures, under the linework of a hidden line view, and prints them too.
- **Smaller .byrd files.** All display meshes, blocks' too, are saved
  together in one compressed part, so a big drawing's file is a third to
  almost half smaller and opens faster. Older versions still open these
  files and mesh them again.
- **Big drawings open ready to work.** A .byrd keeps its display meshes
  across updates and its objects' boxes, opening no longer hangs at 100%,
  and snaps are prepared behind the opening card, so nothing stutters
  afterwards. Older versions still open these files.
- **Export from the project's folder.** The export's file chooser opens
  where the open project lies, and a .byrd exported from a selection has
  a preview of only the exported objects.
- **3dm export keeps every type.** Texts, hatches, dimensions, solids,
  surfaces, lines, arcs, text dots, blocks, pictures and clipping planes
  open in Rhino as Rhino's own objects instead of meshes and outlines.
- **3dm text keeps its justification.** Text from Rhino stands at its top,
  middle or bottom and left, centre or right whatever its font, also where
  that font is not installed.
- **3dm text stays bold.** Bold or italic text in a font not installed
  here keeps its style, so it shows bold again where the font is.

- **Opening card in the middle.** The card shown while a drawing opens
  sits centred over the window and no longer has a black frame around it.

## 0.17.0

- **Byrdie explains Structure.** A new tip points at the Structure tab,
  where blocks and groups are shown as a tree.
- **Selblock.** The new command selects every block instance at once. A
  question with many answers, like the block list of 'insert', no longer
  stretches the window across the screens.
- **Paste 2D geometry onto a sheet.** Curves, points, text and hatches
  copied or cut in the model and pasted on a sheet land there, their lower
  left corner on the paper's. Level text becomes the sheet's own editable
  text, and a sheet full of geometry pans, zooms and picks fast.
- **Mate puts parts together.** Click a face of one part and a face of
  another and the part slides there as if pulled by a magnet: flat faces
  lie on each other, round ones share an axis. Flip and Offset adjust it,
  the gap is dragged or typed, nothing is kept as a relation.
- **Structure panel edits.** Rows show what they hold by icon, drag and
  drop or the arrows move objects, groups and blocks into each other and
  in order, and objects and blocks are renamed in place; Properties
  changes the layer and colour of several objects and renames a block.
  Enter at the block base point takes the origin.
- **Big drawings turn and pick faster.** Orbiting, panning and zooming a
  drawing of forty thousand objects takes an eighth of the time it did per
  frame, and a click selects in a tenth of the time, the first one too.
  Text and hatches are drawn together with their alike neighbours. Big
  files open faster, a box pick, a move and a turn of thousands of objects
  take a fraction of a second where they took seconds or minutes, Move and
  Rotate follow the cursor smoothly, and autosave no longer freezes the
  window. A click on a curve in a group picks the group without showing
  that curve's points.
- **Ctrl+X cuts.** Edit > Cut copies the picked objects and takes them
  away, Ctrl+V puts them back.
- **Rhino files open again in the installed app.** The build had picked
  up rhino3dm 9, which renamed what says an object is on a layout page,
  so opening a .3dm failed.

## 0.16.1

- **Update notes say what is new.** The welcome band lists the new
  release's features that fit and "and N more"; the update popup lists
  the first five.
- **Detail display in Properties.** A picked detail offers every display
  mode (Technical, Hidden, Wireframe, Shaded, Plaster) in a list, and
  switches for its border and scale label.
- **SpaceMouse moves the selection.** With something selected the puck
  moves and turns it about the gumball pivot, as in Solid Edge, and the
  mouse keeps orbiting meanwhile; with nothing selected it moves the view.
  Off in Settings > Mouse or with `spacemousemode`.
- **Structure panel.** A tab between Layers and Sheets shows blocks and
  groups as a tree, assemblies from STEP with their sub-assemblies; a row
  selects, hides or locks what it holds, and `structure` opens it.
- **Sheets as DXF like the print.** The paper edge, title block, scale
  labels, leaders and every dimension go out, lines stop at the detail
  frame, and a shaded or perspective detail is placed as a picture.

## 0.16.0

- **Byrdie's tips, reordered.** F1 to F9 shown as keys (with a cube to try
  the display modes on), plus tips for the view strip, the units and where
  to report a problem; Got it on the last tip turns them off.
- **Fast details.** Zooming and panning a sheet, inside a detail or with
  the gumball no longer works out the hidden lines again on every step.
- **Hidden lines switch.** A detail's properties turn its dashed hidden
  lines on and off; Name and Colour are no longer offered for a detail.
- **Scales 1:500 and 1:1000** are on the metric list.
- **Sheet size in Properties.** With nothing picked on a sheet: the paper
  format, width x height and margin; the margin is a dashed guide that
  snaps, and the sheet has no drop shadow any more.
- **Opens where it was saved.** A drawing saved on a sheet opens on that
  sheet; older versions open it in model space as before.
- **Sheet transforms like the model.** Move, copy, rotate, scale, scale1d
  and mirror on a sheet show the live preview and pick along the axis as
  in the model; cursor, snap and corner points look as in the viewport.
- **Opening shows the saved view at once.** No glimpse of the origin and
  no half drawn model: the loading card stays until the view is complete,
  and undoview no longer leads back to the origin.
- **STEP assemblies as blocks.** Assemblies and sub-assemblies arrive as
  nested blocks with their names and colours, and STEP export writes them
  back as an assembly; big files read without the window freezing.
- **Blocks and ungroup.** Properties says Block or Group; ungroup explodes
  blocks only when nothing else is picked, explodeblock explodes just
  blocks, and block is quick and keeps the name as typed.
- **Rotate in the view plane, on Ctrl+D.** Reference points snapped off
  the plane count by their projection, shown with a drop line, a circle,
  the swept arc and the angle by the cursor, as in Rhino.
- **Curve tangents.** Curve and InterpCrv take StartTangent after the first
  point and EndTangent, which finishes the curve; the direction line is white.

## 0.15.0

- **Edit several dimensions at once.** With more than one dimension
  selected, the properties change them all; a text they do not share
  shows as "(varies)" and is kept until something is typed.
- **Flanged hub example.** A workshop drawing with a section, centre lines
  and every kind of dimension replaces the glazing detail.
- **Centred dashes.** A dashed line is laid out from its middle, so centre
  lines cross on their long dashes, and a dashed circle has no stub at its
  seam, on screen and in the PDF.
- **Dimensions in front.** A dimension lying on a line is drawn over it.
- **Gumball planes slide freely.** Dragging one of the three coloured
  squares no longer snaps to objects.
- **Select a layer's objects.** Right-clicking a layer offers Select
  Objects and Select Sublayer Objects, the latter taking the layers
  underneath too.
- **Held parts on a face with a hole.** Moving an edge or corner of a
  face with a hole in it tilts the face instead of being refused, so parts
  held on several objects move together again.
- **New examples.** A city quarter cut open by a clipping plane, with a
  sheet, and a georeferenced lidar scan of Soglio replace the cabin and
  the urban block; a clipping plane no longer cuts its own frame away.
- **Ghosted shows what is behind.** Faces, edges and isocurves hidden by
  a nearer face are drawn faint, and a clipping plane caps what it cuts
  in ghosted too.
- **Shift only adds, Ctrl takes out.** Shift and a click never drop
  anything from the selection; on an object already selected it takes the
  one behind, or offers a list when there are several. Ctrl and a click
  deselect, in the model, on sheets and for control points.
- **Open or import a dropped drawing.** A `.byrd`, `.serp` or `.3dm`
  dropped on the window asks whether to open it, with its own units,
  views and sheets, or to import its objects into the open drawing.
- **Held parts of grouped bodies.** Faces and edges held on an object
  made of several separate solids, like the buildings in the city quarter
  example, can be moved, set with `setpt` and deformed again.
- **Box 3Point.** `box` builds from an edge, a width and a height, also
  switched to after the first corner or by right-clicking its tool; the
  width of `box` 3Point and `plane3pt` now moves along the axis square to
  the edge, and the base stays visible while the height is picked.
- **SpaceMouse on Windows moves again.** If the 3Dconnexion driver
  signs on but hands over no motion, the device is read directly
  instead, and `spacemouse` says which way the input comes.
- **Snaps beside a held direction.** With Tab held, a snap off the axis
  gets a construction line to the axis, its label stays at the cursor, and
  every snap is marked with a gold-rimmed point.

## 0.14.0

- **Display modes on F5 to F9.** F5 Wireframe, F6 Ghosted, F7 Shaded, F8
  Plaster and F9 Plaster Color, also while a command runs; Isometric, Grid,
  Ortho and Grid Snap keep their menu entries and can get a key in the
  settings.
- **Copies stay independent.** A copied or moved object no longer stays
  linked to its original after a block was deleted.
- **Command cursor.** While a command runs but wants no point, the
  viewport shows the arrowhead without its tail.
- **MoveHole and CopyHole.** Move or copy holes, pockets and bosses of a
  solid, on the same solid or onto others, with the hole's edges shown
  through the material while placing it.
- **Current layer always shown and unlocked.** Making a layer current shows
  and unlocks it, and the current layer has no eye or padlock to switch.
- **Superposed layers.** Ctrl+click on a layer's eye hides its objects but
  keeps them to snap to; files saved with it open fine in older versions,
  where the layer is simply hidden.
- **More selection commands.** SelClosedCrv, SelOpenCrv, SelColor, SelMesh,
  SelClosedSolid, SelOpenSolid and SelBad select by curve state, colour,
  open or closed polysurfaces and invalid geometry; the Rhino names work too.
- **No black window after minimising.** Restoring the window from the
  taskbar draws it again in full; before, it could stay black until
  dragged.
- **Typed values apply on release.** A number typed while dragging a
  gumball handle is applied as soon as the mouse button is let go.
- **Parts and whole objects together.** Shift picking a whole object keeps
  the faces, edges and corners held on other objects, and the gumball moves,
  turns and scales both at once.
- **Axis drags ignore object snaps.** Dragging a gumball arrow moves
  freely along the axis instead of jumping to points on other objects;
  grid snap still rounds the distance.
- **Update notice waits for the download.** A new version is announced
  only once its installer for your system is uploaded, so "Download now"
  no longer lands on the release page while the builds are still running.

## 0.13.2

- **SpaceMouse follows the 3Dconnexion app.** On Windows Blackbyrd3D now
  talks to the 3Dconnexion driver like CAD programs do, so speed,
  directions and buttons set there for it apply; Settings > Mouse keeps
  only the on/off switch then.
- **Draft angle for whole solids.** `draftangle` leans every side that is
  too steep to the angle typed, as ArtCAM's Add Draft does, keeping the
  foot or the top; it sits with `draftanalysis` in a new CAM toolbar
  category, hidden until you tick it on.
- **Wyrm files look like Byrd files.** A .wyrm file's icon sits on the
  same dark tile as a .byrd one instead of a see-through background.
- **Discard sticks.** Discarding unsaved work at startup also drops older
  sessions left behind, so the prompt does not come back for each one.

## 0.13.1

- **Pictures at their map position.** An image with a world file beside
  it (.jgw, .pgw, .wld) can go straight to where it lies, as a Picture,
  its Frame or Both, at a chosen elevation.
- **Swap a picture's image and opacity.** Properties shows a picked
  picture's image, lets you swap it in its frame and sets how much shows
  through, from 0 to 100 %.
- **Untrim gives a picture its frame back.** The untrim commands work on
  pictures too and bring back the image's full edge and size.
- **Perp snap keeps up on big surveys.** With thousands of contour
  segments the cursor no longer crawls once a first point is set.

## 0.13.0

- **SpaceMouse moves the model, as in CAD.** Slide right and the model
  moves right, push away and it gets smaller. *The puck moves* in
  Settings > Mouse switches to steering the camera; axes you had already
  inverted keep the same feel.
- **Wyrm wire display.** A wired input's menu offers Normal, Faint or
  Hidden for its wires, and ports with a wire are filled white.
- **Tapered extrude.** `extrudetapered` extrudes closed curves or flat
  surfaces with a draft angle for moulded parts; past the point where the
  sides meet it stops there and closes cleanly to a ridge or tip.
- **Gumball snaps only to what you see.** Points and edges hidden behind
  the object you drag no longer catch it.
- **Block instances move quickly.** Dragging them with the gumball no
  longer stutters, and the first snap after a move no longer stalls.
- **Smooth gumball drags.** Whole objects are shown moving and changed
  once on release, the first snap after opening is quick, and an Alt copy
  of a block instance is another instance.
- **Rhino text at Rhino's size and place.** Text with its own height and
  model space scale, as PDF imports leave it, comes in as Rhino shows it,
  Rhino 8 justification is read, and stray control characters are dropped.
  New `seltext` selects all text.
- **Several texts edited at once.** With more than one text picked,
  Properties changes font, size, alignment and background for all of them,
  and only what you touch.
- **Merge and Weave in Wyrm.** Two new list components combine any number
  of streams; a free input appears as soon as the last one is taken. Panels
  now scroll smoothly when their text does not fit.
- **Move all wires at once in Wyrm.** Ctrl+Shift drag from an input or
  output carries every wire on it over to another port in one step.
- **Radius, diameter and angle dimensions in the model.** `dimdiameter`
  (right-click its button for a radius) and `dimangle` measure circles,
  arcs and lines, and Rhino's come in as editable dimensions. Arrowheads
  are filled and wider, picked as tick or arrow by icon in Properties, and
  Rhino views looking almost straight down no longer arrive upside down.
  Files with the new dimensions need Blackbyrd3D 0.13.0 or later.

## 0.12.2

- **Opening, saving and closing no longer stall.** A check after each of
  them measured every solid exactly and took seconds on detailed models;
  it is now quick and skips what has not changed.
- **Rhino blocks stay blocks.** Instances share their definition's
  geometry, so a block placed many times is converted, meshed and saved
  once. A file with shared blocks needs 0.12.2 or newer to open.
- **SpaceMouse at a steady pace.** It no longer races off on Windows, and
  Settings > Mouse sets each axis on its own (on, speed, invert), plus
  Dominant and zoom on push/pull or lift.

## 0.12.1

- **Right-click on a tool stays on the tool.** Only a right-click beside
  the tools opens the toolbar categories now.
- **Tips from Byrdie.** At each start our mascot Byrdie shows a short
  tip and points at the feature. Turn them off with No more tips, bring
  them back under Help > Tips. Tools also has Shortcuts and Aliases
  entries now.
- **Easier shortcuts and aliases.** Set a shortcut by pressing the keys,
  command cells suggest matching commands, Rhino macros read plainly and
  Settings got the popup look.

## 0.12.0

- **Shift snaps to 45°.** Holding Shift while picking points now also
  locks to the diagonals, not only to the axes.
- **Update band shows what's new.** On the welcome screen, a new version
  lists its main changes and has a proper download button.
- **No more crash while orbiting.** Turning the view with the right
  mouse button could crash the app in the grid's Y axis.
- **Shift follows the cursor.** Moving from a raised point with Shift
  held now runs along the axis the cursor points to.
- **Group and Ungroup light up.** The objects flash briefly, as after
  Split, so you see what was grouped or ungrouped.
- **Offset works like Rhino.** The guide follows the curve, a typed
  distance is previewed on the cursor's side, and it is remembered until
  the program restarts.
- **Delete in the object list.** Delete or Backspace in the list of
  stacked objects deletes the highlighted one and closes the list.
- **DupBorder on picked faces.** Faces Ctrl+Shift-picked on a solid or
  polysurface give back the border around them, and the new curves stay
  selected.
- **Typed numbers show before Enter.** A typed length is previewed
  along a Tab lock or the cursor, a rectangle or box side shows at once,
  a 3 point width stands square to the edge, and a typed angle shows the
  rotation.
- **Level node in Wyrm.** Level marks can be placed on points from a
  graph, and many level marks now draw much faster, with their figures
  filled.
- **Choose the toolbar's categories.** A right-click on the tool strip
  shows or hides whole categories. A new Dimension category with Dim and
  Level mark starts hidden.

## 0.11.0

- **A crash loses nothing.** After a crash or a forced quit, the next start
  replays the session journal and brings back every command since the last
  save, not just what the last autosave held. An autosave older than the
  saved file is no longer offered, and the restore prompt matches the
  other popups.
- **Saving a big drawing no longer looks hung.** The progress bar keeps
  moving while the file is written, and Cancel works until the end.
- **A Wyrm mesh on a scan holds steady.** Tilting the view no longer
  changes how much of a preview mesh the point cloud covers.
- **No pause on the first snap to a scan.** A big point cloud is indexed
  in the background once it is loaded, so drawing the first point or
  curve near it no longer stalls for seconds.
- **Wyrm can be minimized.** A new button beside the cross hides Wyrm
  while its preview stays in the model; the Wyrm button brings it back.
- **Wyrm's example makes room.** On the start page the example graph
  comes after your recent graphs and drops off once they fill the page.
- **A too old OpenGL is named.** When the graphics driver refuses the
  shaders, the app says it needs OpenGL 3.3 and what to do, instead of
  quitting after pages of tracebacks.
- **A locked Default layer stays locked.** Saved locked, it opens locked
  again, like every other layer.

## 0.10.0

- **Dropping a file closes the welcome screen.** A file dragged onto the
  window or onto the welcome screen itself opens and the screen goes away.
- **Thousands of points stay smooth.** Point objects are drawn in one go,
  so a survey with 7000 points turns about 20 times faster.
- **Points hide behind the scan.** A point cloud or surface in front now
  covers point markers; selected points stay visible.
- **Fast delete of many objects.** Deleting thousands of objects takes a
  fraction of a second instead of half a minute.
- **Pick and delete point cloud points.** Ctrl+Shift and a window picks
  the scan points inside it; Delete takes them out of the cloud.
- **Save As starts beside the open file.** The dialog opens in the folder
  of the file you opened, with a .3dm offered as a .byrd of the same name.
- **Tick several pipeline types at once.** The Geometry Pipeline's Types
  menu stays open while you check or uncheck entries.
- **Divide Curve and Curve Corners in Wyrm.** Divide by count, exact or
  evened out length, optionally per segment; Curve Corners (alias
  discontinuity) gives a curve's corner points. Wyrm previews points as
  large as the model's own.
- **Wyrm inputs show their value.** Every input's menu has a field to type
  values into, read only while a wire feeds it; Internalize removes the
  slider or panel it replaces, Externalize brings one back.
- **Wyrm keeps its view and asks before closing.** A graph opens where it
  was saved, and closing Wyrm or Blackbyrd3D offers to save changes.
- **Undo one point at a time in Points.** Ctrl+Z inside the command takes
  back the last point; after it, one undo removes them all.
- **Show Selected and Unlock Selected on the strip.** Right-click Isolate to
  bring back hidden objects you pick; right-click Lock all others to unlock
  only the locked objects you pick. Zoom Extents has its own icon again.
- **Disable components and hide Custom Previews.** Any component can be
  disabled; a hidden Custom Preview hides its geometry, and for meshes it
  sets edge colour and width.
- **Mesh Edges in Wyrm.** Naked, interior and non-manifold edges as lines;
  Wyrm shows meshes faceted, every edge drawn.
- **Scale to a typed length.** After the reference point, Scale, Scale1D
  and Scale2D take the new length instead of a factor, with a live preview
  of the result and the line; `sc` now runs Scale1D, and right-click on
  Scale in the toolbar runs Scale2D.

## 0.9.0

- **Untrim by clicking the trim edge.** Each click removes that loop and
  the command stays open; on solids the hole or boss closes. New
  `untrimholes`, `untrimall` and `untrimborder`, plus `KeepTrimObjects`.
- **Trim keeps its cutters.** They stay selected after the command, and a
  part that only touches a cutter can still be trimmed away.
- **Grid crash guard.** A freed vertex array is skipped and logged to
  `crash.log` instead of crashing the driver.
- **Edge picks just off the face.** A click slightly beside an edge still
  picks that edge, for untrim and the other edge commands.
- **Level marks (`level`).** Click points to mark their height, as a plan
  mark, a side mark in elevations or a flat side mark in 2D sections;
  reference height, size, suffix, second line, unit, decimals and comma in
  Properties. Plus `levelreference`, `levelcast` and `sellevel`. The glazing
  detail example shows one. Files with level marks need 0.9.0 or newer.
- **Circles drawn whole.** A circle seen at a slant no longer comes out
  dotted on the half running away from the eye.
- **Copy to Layer.** Right-clicking a layer offers Copy to Layer next to
  Move to Layer; the icons under the Layers and Sheets lists are larger.
- **Slanted dimensions.** `dim` between two slanted points, across the
  plane or through space, is drawn at once along their line and measures
  the true length.
- **Perp on solids.** The perpendicular snap finds its foot on the edges
  of solids and surfaces too, not only on curves.

## 0.8.0

- **Updates on the welcome screen.** A newer release shows as a band on the
  welcome screen; without it, it stays a popup of its own.
- **Fillet inside a polyline.** Clicking two sides of one rectangle, star
  or polyline rounds that corner in place. Ported from Serpentine3D.
- **Chamfer inside a polyline, `chamfercorners`.** Chamfer bevels a corner
  between two sides of one polyline, previews the typed distance, and has
  a toolbar button. Ported from Serpentine3D.
- **Fillet and Chamfer pick edges by clicking.** Click edges of a solid one
  after another, SelectChain adds their smooth chains, Enter asks for one
  size. No Ctrl+Shift needed; filletedge and chamferedge work the same.
- **Straight start,end fillets.** A fillet from one radius to another
  changes at an even rate instead of in an S.
- **Smoother shading.** Curved faces are lit by their true normals, so a
  variable fillet no longer looks blotchy.
- **Every snap at a point.** The snap readout names all snaps that land on
  the same point, such as "Mid, Perp".
- **Booleans on curves and flat surfaces.** BooleanUnion, Difference,
  Intersection and BooleanSplit also take closed planar curves and flat
  surfaces on one plane; curves come back as curves.

## 0.7.1

- **What's new.** The first launch after an update shows the new
  changelog points on the welcome screen, and Help has them too.
- **Layer list keeps its place.** Changing a layer no longer scrolls the
  layer list back to the top.

## 0.7.0

- **Gumball switch.** A Gumball button beside Ortho turns it on and off;
  the Guides button is gone, a tap of Ctrl always drops a guide.
- **Fewer, clearer isocurves.** Surfaces draw isocurves at their knots, or
  one in the middle of a single span, and a wireframe click on one
  selects the surface.
- **Show keeps the selection.** What was picked while others were hidden
  stays picked after `show`.
- **Meshtobrep rebuilds real geometry.** A closed mesh becomes a solid,
  flat triangles merge into faces, and holes, countersinks, domes and
  fillets come back as exact cylinders, cones, spheres and tori.
- **Stacked objects in the top view.** Clicking where objects lie on top
  of each other opens a list to pick from, also when zoomed in, and each
  row shows the object's kind and layer.
- **Snapping to the selection.** What is selected snaps even where
  another object stands in front of it.

## 0.6.0

- **Faster .byrd saving.** A big Rhino survey saves in seconds instead of
  a minute, and .byrd files open faster too.
- **Curves stay behind faces.** Curves just under a roof or a wall no
  longer show through it when seen from a distance.
- **Hidden selection outlines.** A selected object hidden behind something
  shows its edges through in the selection colour.
- **Rhino layouts as Rhino prints them.** Layout text keeps Rhino's
  height, font and justification, page objects take their print colour and
  width, and layers have a print colour. Text can stand at its top, middle
  or bottom, sheets zoom in much closer, and a click on paper geometry no
  longer nudges it onto a nearby snap.
- **Top looks straight down.** F1 no longer leans a tenth of a degree off
  vertical, so things at different heights stay stacked, on layouts too.
- **Round line ends.** Thick lines meet at a bend in a round join instead
  of a notch, on sheets and in the model.
- **Narrow Properties far from the origin.** Long camera and target
  coordinates are cut short instead of widening the panel.
- **Print sheets as PDF, SVG, DXF, PNG or JPG.** Ctrl+P opens the print
  dialog, which remembers where each project last saved, can open the file
  afterwards and shows a loading card you can cancel.

## 0.5.0

- **Trim keeps its cutters selected.** Objects selected before Trim stay
  lit while you click the parts away.
- **Bigger view strip icons.** The buttons over Properties are larger and
  fill the row, centred in a wider panel.
- **Typed distances and early exits while drawing.** Enter, Space or a
  right-click ends any drawing command early. A typed extrude, box or
  cylinder height goes the way the cursor points (negative the other way),
  and a left-click keeps to the number typed.
- **Paste in another window.** Objects copied in one Blackbyrd3D window
  paste in another, onto layers of the same name, with a progress popup
  for big ones.
- **ViewCapture.** One command for a picture of the viewport, also typed
  as Screenshot: a preview, the size in pixels or as a scale, Copy and Save.
  Spelled out aliases now show up in the command line's completion.
- **Update from inside the app.** On Windows and in an AppImage, Update now
  downloads the new release, checks it against GitHub's checksum, installs
  it and restarts. The installer's progress bar is the app's gold one.

## 0.4.1

- **Updates show the right version.** The Windows installer removes the
  files of the previous install first, so an updated app no longer calls
  itself the old version and keeps offering the update.
- **Update popup.** A newer release found on launch is announced in a
  popup with Download now and Cancel, behind the welcome screen.

## 0.4.0

- **A tidier installer.** Its pages match its title bar, the text sits in
  the middle of each page and the window is lower.
- **`showedges`.** Highlights all or only the naked edges of objects, in
  a popup to add or remove objects and pick the edge color.
- **Smoother curved surfaces.** Round faces are meshed finer, so a shaded
  outline no longer shows corners past its edge when zoomed in.
- **SpaceMouse on Windows and macOS (experimental).** Windows reads the
  device directly, macOS through the 3Dconnexion driver; neither has been
  tried on real hardware yet.
- **Full command list.** The documentation site now describes every
  command, and so do `help` and F1 in the app.
- **Snap names instead of snap icons.** The snap kind (End, Mid, Cen,
  Perp ...) shows above the distance readout, the pick radius is a bit
  larger, Cen's much larger, and Perp reaches every side of a polyline.
- **Smooth lines.** Curves, edges, isocurves and the grid are anti-aliased
  instead of stepped, and no pale fringe shows beside edges anymore.

## 0.3.0

- **Ortho and grid snap in every pane.** The Ortho and Grid buttons and F8
  and F9 now hold in all viewports, not only the first one.
- **Backspace deletes the selection,** so the delete key on a Mac works.
- **Cen on faces and closed curves, and `centroid`.** Cen finds the middle
  of rectangles, surfaces and every face of a solid; `centroid` places a
  point at an area or volume centroid.
- **Relocate the gumball.** Right-click, Ctrl+click or double-click its
  centre to move it anywhere; Ctrl+double-click resets it.
- **Faces on surfaces stay put.** Moving a face of joined surfaces with
  the gumball no longer deletes it; the faces beside it follow.
- **Temporary guides.** Tap Ctrl while picking a point to drop a guide;
  the cursor lines up with it, and the lines through two guides snap,
  with Mid and Perp.
- **Pushpull picks with a plain click.** It always asks for the face, and
  a click on one goes straight to the distance.
- **An installer in the app's colours.** The Windows installer is dark like
  Blackbyrd3D, with the bird on its first and last page.
- **Default app from the installer.** A ticked box makes Blackbyrd3D open
  .byrd and .wyrm files on Windows.
- **The update check says it ran.** After launch the status bar says the
  app is up to date, or that GitHub could not be reached.

## 0.2.1

- **Linux ARM AppImage.** Releases now include `Blackbyrd3D-aarch64.AppImage`
  for 64-bit ARM; E57 import is not available there yet.
- **Linux uninstall leaves Serpentine3D alone.** Removing Blackbyrd3D from
  the desktop no longer deletes a Serpentine3D launcher or AppImage.

## 0.2.0

- **Faster opening.** Display meshes are saved in `.byrd` files and
  viewports share their GPU buffers.
- **macOS app no longer reported as damaged** after the last bundle change.
- **MeshToBrep in seconds** behind a progress card, and picking the result
  no longer freezes the window.
- **MergeAllCoplanarFaces in seconds** on converted meshes, behind a
  progress card. Joined faces now show as open or closed polysurface.
- **Stacked bodies merge cleanly.** MergeAllCoplanarFaces removes the faces
  lying back to back between them, so their seams disappear.
- **Typed coordinates on the gumball.** Typing `0,` while dragging a move
  arrow sends the object or point to zero on that axis, on release.
- **Units button in the status bar.** Click the units to pick new ones;
  with objects in the file it asks whether to scale them along.
- **Space and Enter in the viewport** finish or repeat a command, as in the
  command line.
- **Double-clicked .wyrm files no longer crash** the app on launch.

## 0.1.0

- **Blackbyrd3D**, an open-source NURBS surface modeller for Linux, Windows
  and macOS, built on Serpentine3D by Chisomo Banzi. Drawings are saved as
  `.byrd`, node graphs in Wyrm as `.wyrm`, and Serpentine3D's `.serp` files
  still open. A first launch copies Serpentine3D's settings and plugins over
  and leaves Serpentine3D's own untouched.
- **Welcome screen with examples.** Recent documents and four examples
  (glazing detail, stool, cabin, urban block) as cards with previews; your own files
  take the places of the examples as they come. A new model starts in the
  units chosen there. Examples open as copies, so Save asks where.
