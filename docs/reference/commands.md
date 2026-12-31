# Command reference

Every command is typed on the command line (Tab completes,
F1 opens this list inside the app). Aliases in parentheses.
Commands that need a file open a filtered chooser by default. Append
`--headless` to keep the typed path prompt for scripts and automation.

## Booleans

| Command | Does |
|---|---|
| `booleandifference` (`difference`, `bd`) | Subtract solids from solids, in place. DeleteInput=No, the default, keeps what they were cut with; Yes removes it too. |
| `booleanintersection` (`intersection`, `bi`) | Keep only the volume two or more solids share. |
| `booleanunion` (`union`, `bu`) | Merge two or more solids into one. Open polysurfaces are capped first, as Cap would. |
| `booleanunionmerge` (`unionmerge`) | Boolean union, then MergeAllCoplanarFaces on the result. |
| `curveboolean` (`curvebool`) | Closed curves around the regions of overlapping planar curves. |

## Camera

| Command | Does |
|---|---|
| `camera` (`cam`) | Set the view's camera: Lens (focal length), Sensor, Place, Position, Target, or Frame guides for an aspect ratio. |

## Capture

| Command | Does |
|---|---|
| `turntable` | Orbit the camera once around the work and write a video clip; orbits the selection if there is one, at the pane's own elevation. |
| `turntableui` | Record a portrait turntable of the current shot and application UI. |
| `viewcapture` (`screenshot`, `viewcapturetofile`, `vcf`, `viewcapturetoclipboard`, `vcc`) | Capture the active viewport as an image: copy it or save it, at the pane's own pixels or scaled up or down. A script gives the file to save to instead. |

## Curves

| Command | Does |
|---|---|
| `arc` (`a`) | Arc from its center, start and end; or EndsFirst (both ends, then a point on the arc), or Through (start, a point on the arc, end). |
| `circle` (`c`, `ci`) | Circle from center and radius; or 2Point across, or 3Point through. |
| `closecrv` (`cc`, `closecurve`) | Close open curves with a straight segment between their ends. |
| `curve` (`cv`) | NURBS curve by control points, as Rhino's Curve does. |
| `divide` | Place points that divide curves into equal segments. |
| `ellipse` (`el`) | Ellipse from its center and the ends of its two axes; Diameter takes the first axis whole. |
| `interpcrv` (`interpcurve`) | NURBS curve through picked points; Close joins it back smoothly. StartTangent after the first point and EndTangent at the end set the directions it leaves and arrives in. |
| `line` (`l`) | Straight line; BothSides grows it evenly out of its middle. |
| `point` (`pt`) | Place one point object. |
| `points` | Place point objects one after another until Enter. Undo (Ctrl+Z) takes back the last one while the command runs. |
| `polyline` (`pl`, `pline`) | Polyline through picked points; Close or a click back on the start closes it, Enter finishes it open. |
| `rectangle` (`rect`, `rec`) | Rectangle corner to corner; or Center out, or 3Point to lean it. |
| `tweencurves` (`tween`) | Curves in even steps between two curves or edges. Curves selected and edges Ctrl+Shift-picked beforehand are taken as they are. |

## Deformation

| Command | Does |
|---|---|
| `bend` | Bend objects along a spine by an angle. |
| `curvaturegraph` (`combs`) | Toggle curvature combs on selected curves. |
| `draftanalysis` (`draft`) | Colour faces by draft angle to the pull direction, the CPlane's Z: green has enough draft, blue stands too steep, red is an undercut. Pull draws another pull direction as an arrow from two points. Parting asks for a point on the parting plane, square to the pull: below it the other mould half pulls the other way, so its faces show green rather than as undercuts. Run it again to switch the colours off. |
| `extend` | Lengthen curves at the end, the start or both, by dragging or typing a length. |
| `flow` (`flowalongcrv`) | Flow objects from a base line onto a target curve. |
| `matchcrv` (`match`) | Change a curve's end so it meets another curve with Position or Tangent continuity. |
| `taper` | Taper objects along an axis, scaling the far end by a factor. |
| `twist` | Twist objects around an axis by a total angle. |

## Display & views

| Command | Does |
|---|---|
| `1view` (`oneview`, `singleview`) | Show one viewport instead of four. |
| `4view` (`fourview`, `quadview`) | Split the model area into Top / Front / Right / Perspective. |
| `ai` (`assistant`) | Open the AI assistant panel — model by describing what you want. |
| `angle` | Angle at a vertex point between two directions. |
| `area` | Measure the area of surfaces or solids. |
| `back` | Look at the model from the back. |
| `bottom` | Look at the model from below. |
| `centroid` (`areacentroid`, `volumecentroid`) | Place a point at each object's centroid: the volume centroid of a solid, the area centroid of a surface or a closed planar curve. |
| `clippingplane` (`clip`) | Place a rectangular clipping plane parallel to the CPlane through the first corner. It cuts away the side toward the view it is drawn in, as Rhino 8 does: drawn in Top it takes what is above and keeps what is below, the way you are looking. Move or rotate the plane object to move the cut; Flip reverses the kept side. The purple arrow points toward the visible side, following Rhino's convention. |
| `cplane` | Reposition the construction plane (drawing plane + grid). |
| `curvature` | Curvature and radius of a curve at a point. |
| `curvatureanalysis` (`curvmap`) | Color surfaces by curvature (run again to turn off). |
| `disableclippinginview` (`dcv`) | Switch clipping planes off in the view you are in (the pane, or the detail you are inside) and leave them cutting every other view. |
| `disableclippingplane` (`dcc`) | Pause clipping planes (they stay in the scene, the cut stops). |
| `distance` (`dist`) | Measure the distance between two points. |
| `enableclippinginview` (`ecv`) | Switch clipping planes back on in the view you are in (the pane, or the detail you are inside). A paused one resumes, and so cuts its other views again as well. |
| `enableclippingplane` (`ecc`) | Re-enable paused clipping planes. |
| `floatviewport` (`floatvp`) | Open a floating viewport window (drag it to another monitor). |
| `front` | Look at the model from the front. |
| `ghosted` (`gh`) | Ghosted display, shaded and see-through. |
| `grid` | Show or hide the grid. |
| `gridsnap` | Turn snapping to the grid on or off. |
| `gumball` | Turn the gumball on or off. |
| `gumballalignment` | Choose what the gumball's axes follow: the CPlane, the object, the world or the view. |
| `isocurves` (`showisocurves`) | Show or hide the wires across surfaces in this viewport. |
| `isometric` (`iso`) | Isometric view. |
| `left` | Look at the model from the left. |
| `length` (`len`) | Measure the length of curves. |
| `maxviewport` (`max`, `maximizeviewport`) | Give the pane you are in the whole window; again puts it back. |
| `namedview` (`nv`) | Save, restore, list or delete named views. |
| `newviewport` (`newvp`, `splitview`) | Open an extra live viewport in a dockable panel — drag its title bar to rearrange or tear it off to float; a pane's own title menu picks what it shows, so a paper sheet can sit beside the model. |
| `ortho` | Toggle ortho: picked points lock to CPlane axes from the last point (hold Shift for the momentary opposite). |
| `osnap` | Toggle one object-snap type (or All = the master switch) — scriptable, e.g. bind a key to 'osnap mid toggle'. |
| `perspective` (`persp`) | Perspective view. |
| `pictureframe` (`picture`) | Choose and place an embedded reference image for tracing. An image with a world file beside it (.jgw, .pgw, .wld) can go straight to its map position as a Picture, its Frame or Both, at a chosen Elevation. |
| `plaster` (`clay`, `arctic`) | Every surface in matte white under soft light, like a plaster model. |
| `plastercolor` (`claycolor`) | Plaster's soft light, with every object in its own colour. |
| `pointsoff` (`pf`) | Hide all control points. |
| `pointson` (`po`) | Show control points for selected curves, surfaces and meshes (F10); a mesh's are its corners. |
| `printcheck` (`printinfo`) | Check selected objects for 3D-print readiness: watertight, manifold, degenerate facets, thin walls, overhangs and print size. |
| `radius` | Radius of curvature of a curve at a picked point. |
| `redoview` | Go forward again through the views `undoview` stepped back through. |
| `rendered` (`render`) | Environment-lit display with materials and a ground shadow. |
| `right` | Look at the model from the right. |
| `sectionview` (`sv`, `elevation`) | Draw a section line across the plan, then click the side to look toward: it becomes a section with a view of its own, cut along the line and drawn square on. In front of the model it is an elevation. Move or turn the section and its view follows. Each has a tab beside Model, and what is drawn there in lines, text, dimensions and hatches stays in it. |
| `selclippingplane` | Select every clipping plane object. |
| `shaded` (`sh`) | Shaded display. |
| `showedges` | Highlight all edges or only the naked edges of objects. |
| `showedgesadd` | Add objects to the ones ShowEdges is highlighting. |
| `showedgesremove` | Take objects out of the ones ShowEdges is highlighting. |
| `snap` | Turn object snaps on or off. |
| `spacemouse` (`3dmouse`) | SpaceMouse status, on/off toggle, and a live axis readout for checking the motion mapping. |
| `spacemousemode` (`3dmousemode`) | Switch whether the SpaceMouse moves the selection: on, a selection is moved and turned by the puck and the view only when nothing is selected; off, the puck always moves the view. Can be put on a SpaceMouse button. |
| `surfaceedges` | Show or hide the outlines of faces. Curves and text are unaffected. |
| `technical` (`tech`) | Hidden-line technical display (parallel projection linework). |
| `tolerance` | Show or set the document's absolute modelling tolerance. |
| `top` | Look at the model from the top. |
| `undoview` | Put the view back where it was before the last view change. |
| `units` | Set document units; optionally rescale the model to keep real size. |
| `volume` (`vol`) | Measure the volume of solids. |
| `wireframe` (`wf`) | Wireframe display. |
| `wyrm` (`nodes`) | Open Wyrm, the visual graph editor: wire components together to make geometry, watch it preview in the model, then Bake it in. |
| `wyrmset` | Pick the model objects a Wyrm component holds. Wyrm starts this from a component's Set Crv... (or Pt, Brep, Mesh), filtered to its kind. |
| `wyrmvector` | Pick the two points a Wyrm Vector runs between: where it starts, then where its arrow points. Wyrm starts this from Set Vector... |
| `zebra` | Zebra stripes to check surface continuity (run again to turn off). |
| `zoom` (`z`) | Zoom the active view: Selected, Extents, a picked Window, In, Out. |
| `zoomextents` (`ze`, `zea`) | Zoom to fit everything in the view. |
| `zoomselected` (`zs`) | Frame the current selection in the active view. |
| `zoomwindow` (`zw`) | Zoom into a window picked with two corner points. |

## Drafting & layouts

| Command | Does |
|---|---|
| `annotedit` (`editnote`, `edittext`) | Edit the annotation nearest a picked point (text, style). |
| `detail` | Draw a detail on the layout, a window showing the model from a view at a scale. **View** also lists the drawing's sections: a section comes in square on, cut and with its view locked, and Enter at the second corner makes the frame as big as the whole section. |
| `detailborder` | Show or hide the border of the detail you are in. |
| `detaildelete` | Delete the detail you are in. |
| `detaillock` | Lock or unlock a detail's view and scale; its frame still moves. |
| `detailmode` | Set how the detail you are in draws the model: Technical, Wireframe, Shaded, Ghosted, Plaster or PlasterColor. Hidden lines are a switch of their own, in Properties. |
| `detailmove` (`movedetail`) | Move what a detail shows, the one you are inside or the one picked on the sheet: pick a point in the model, then where it goes on the sheet, a corner or the middle of the detail's frame say. The frame stays where it is. |
| `detailscale` | Set the scale of the detail you are in, e.g. 1:20. |
| `detailsection` | Cut the detail you are in with a section plane: what is in front is removed, cut faces are hatched. |
| `dim` (`dimension`, `dimlinear`, `dimaligned`) | Linear dimension between two points, on a layout or in the model. Slanted points in the model, across the plane or through space, are dimensioned at once along their line. |
| `dimangle` (`dimangular`) | Angle dimension, on a layout from a vertex and two directions, in the model between two lines or three points. |
| `dimdiameter` (`dimdia`, `dimd`) | Diameter dimension of a circle or arc, on a layout or in the model. In the model any curve can be picked: where it is not an arc, its circle of curvature at the click is measured. Type switches to a radius. |
| `dimradius` (`dimr`, `dimrad`) | Radius dimension of a circle or arc, on a layout or in the model. In the model any curve can be picked: where it is not an arc, its radius of curvature at the click is measured. Type switches to a diameter. |
| `dimstyle` (`textstyle`) | Create or edit a named annotation style (text height, arrows). |
| `dot` (`annotationdot`) | Model-space annotation dots: a label bubble anchored to a 3D point. Dots keep their size on screen and always face the camera. |
| `exportdxf` | Export the active layout sheet (or the model) to DXF. |
| `exportpdf` (`pdf`) | Export the current layout, or all of them, to a PDF. |
| `exportsvg` | Export the current layout to an SVG file. |
| `hatch` | Fill a region with a pattern: on a sheet, as it always was, and in the model as an object of its own (#33). |
| `hatchpatterns` (`loadpat`, `loadhatchpatterns`) | Hatch patterns from .pat files (#92): Load installs the patterns in one, Delete takes one off again. The app's own are always there. |
| `layout` | Manage paper layouts: New (with paper size), Rename, Delete, Duplicate or List. |
| `leader` | Leader on a layout: an arrow, a bent line and a text. |
| `level` (`kote`, `spotelevation`, `levelmark`) | Level marks (Kote): click points and each gets its height written beside it, kept up to date when it moves. Type=Auto makes a plan mark in a top view and a side mark (triangle under a line) in a front, back, left or right view; Plan and Side force one. Type=Side on the Top plane makes a flat side mark that writes y, for a section drawn flat. Reference height, size, suffix, second line, unit, decimals, decimal mark and symbol are edited in Properties. |
| `levelcast` (`castlevel`) | Cast level marks into ordinary objects: their lines become curves, the filled parts of the symbol solid hatches and the writing editable text, grouped per mark. The height is kept as it reads now and no longer follows the point. |
| `levelreference` (`levelref`) | Set the reference height of level marks by picking a point: that point's height reads ±0 and every selected mark measures from it. |
| `loadlayout` | Add a layout saved with SaveLayout to this drawing as a new sheet, and open it. |
| `make2d` | Project the picked objects (or everything visible) to 2D curves as seen from the current view, hidden lines on their own layer. |
| `northarrow` (`north`) | Place a north arrow on a layout. North is the model's Y axis, and the arrow turns with the plan detail under it, or the nearest one; its style, size, angle and colour are set in Properties. |
| `printsheets` (`print`, `plot`) | Print sheets, or save them as PDF, SVG, DXF, PNG or JPG, choosing them from the set. |
| `revision` | Add a row to this sheet's revision table (drawn by the title block). |
| `savelayout` | Save the open layout to a file of its own (.prynt), with its details, notes, dimensions and title block, to load in other drawings. |
| `scalebar` | Place a scale bar on a layout. It follows the scale of the detail under it, or the nearest one; its style, lengths, units, lettering and colour are set in Properties. |
| `sheetindex` | Place an index of all sheets as a note on the current layout. |
| `text` (`note`, `textobject`, `textcurves`) | Place text: a note on a sheet, editable lettering in the model. |
| `titleblock` | Add or edit the layout's title block: project, title and author; date, sheet and scale fill in themselves. |

## Editing

| Command | Does |
|---|---|
| `boundingbox` (`bb`) | Create the world-aligned bounding box of the selection. |
| `chamfer` | Bevel the corner between two curves, or inside a polyline, with a straight cut-off, or bevel the edges of a solid clicked one by one. All bevels every edge of a solid or every corner of a polyline at once. |
| `chamfercorners` | Bevel every sharp corner of a polyline at once with one distance. |
| `delete` (`del`, `erase`) | Delete the selected objects, or held control points, faces or curve segments; on a sheet, the picked sheet items. |
| `dir` | Show which way curves run and which way surfaces face. |
| `explode` (`x`) | Break objects into their parts: polysurfaces into surfaces, polycurves into segments. |
| `fillet` | Round the corner between two curves, or fillet a solid's edges. All rounds every edge of a solid or every corner of a polyline at once. |
| `filletcorners` | Round every corner of a polyline at once, straight and arc pieces alike. |
| `flip` | Turn curves round and surfaces inside out, as Rhino's Flip does. |
| `hide` | Hide the selected objects. |
| `hideindetail` | Hide the objects you pick in the detail you are inside, and nowhere else: the model and every other detail still show them. |
| `insertknot` (`insertcontrolpoint`) | Add a control point to a curve without moving the curve. |
| `join` (`j`) | Join curves into one curve, or surfaces that share edges into a polysurface. |
| `layer` | Layer actions: New, Current, Show, Hide, Rename, Weight, Linetype or Hatch. |
| `material` (`mat`) | Assign a look (metallic/roughness/opacity) for rendered display and GLB/USD export. |
| `offset` | Offset a curve to the side the cursor is on, by a typed distance or through the clicked point. A typed distance is previewed while it is typed and kept as the Distance option until the program restarts; ThroughPoint=Yes ignores it and offsets through the click instead. |
| `plugins` | List loaded plugins and where they came from. |
| `rebuild` | Rebuild curves with a set point count and degree. |
| `recordhistory` (`history`) | Toggle record history: loft/extrude/revolve outputs rebuild when their input curves are edited. |
| `redo` | Redo the last undone change. |
| `removecontrolpoint` | Delete the control points you are holding, as Delete does. |
| `removeknot` | Take a knot out of a curve and say how far the curve moved. |
| `rename` | Rename an object. |
| `selall` (`sa`) | Select everything. |
| `selnone` (`sn`) | Clear the selection. |
| `show` (`unhide`) | Show every hidden object again. What was selected stays selected. |
| `showindetail` | Show everything the detail you are inside has hidden. |
| `showselected` (`unhideselected`) | Show the hidden objects you pick and leave the rest hidden. A click takes a whole group, Ctrl+Shift+click one object of it. |
| `showselectedindetail` | Show the objects you pick of those the detail you are inside has hidden, and leave the rest hidden there. A click takes a whole group, Ctrl+Shift+click one object of it. |
| `smooth` | Relax a curve's control points toward their neighbours. |
| `split` | Split a curve, surface, hatch or picture with cutting objects, or a curve at Points picked on it. |
| `splitpoints` | Split, cutting a curve at points picked on it rather than by cutters. |
| `trim` (`tr`) | Cut objects with the cutters and take away the part clicked. |
| `undo` | Undo the last change. |

## Files

| Command | Does |
|---|---|
| `attach` (`xref`) | Attach a model file or a point cloud by link: it shows where the file places it, but its geometry stays in its own file and is read from there whenever the drawing opens, so a large scan keeps the drawing small. It is one block in Structure; attaching the same file again adds another copy of it. |
| `embed` (`bindattached`) | Keep an attached file in the drawing: it becomes an ordinary block, saved with the drawing, and its file is no longer read. Every copy stays where it stands. Asks which attached file, the one picked first when an object of it is selected. A large scan makes the drawing as large as the scan. |
| `export` (`exp`) | Export what is picked: picked before, it goes without asking. |
| `import` (`imp`) | Import a model file into the current one, or place an image as a picture, at its map position when it has a world file. |
| `new` | Clear the scene and start a new document. |
| `open` | Open a model, replacing the current one. |
| `relink` | Point an attached file at another file: one that went missing, was moved or renamed, or a newer version of it. Every copy keeps where it stands. Asks which attached file, the one picked first when an object of it is selected, then for the file to read it from. |
| `reload` (`reloadattached`) | Read again every attached file that changed on disk since it was read, keeping each copy where it stands. Files that cannot be found are named; Relink points them at the right file. |
| `save` | Save the model as .byrd, or to another format by its extension (e.g. .3dm). |
| `setdefaultapp` | Make Blackbyrd3D the default application for .byrd files. |

## Help

| Command | Does |
|---|---|
| `help` (`?`) | Describe a command, or list every command by category. |

## Joint

| Command | Does |
|---|---|
| `gear` (`rack`, `couple`) | Let one joint drive another at a ratio, as two gears, a pinion on a rack or a belt. Click the part of the joint that drives, then the part of the one it drives. The ratio is read off the parts: two gears by their sizes, turning the other way unless one runs inside the other, a rack by how far the pinion's rim goes. Type another ratio, for a rack its length per turn, or Reverse for the other way. Either joint then moves the other, in Pose, in the Joints panel and with the SpaceMouse, and each stops where the other is at its limit. A joint has one that drives it. In the Joints panel its row shows the ratio to change, less than 0 for the other way, and Unlink lets it go again. |
| `hinge` (`joint`) | Join two parts so that one turns on the other. Click the axis on the part that moves, then the one it goes on: a round face, a round edge, or a straight edge such as a door's. Parts that are in place already stay where they are, others are brought together as by Mate, with Flip, Offset and Angle. Line takes the axis through two points instead, then the two parts, which stay where they are. A part selected before needs only the axis it goes on, and stays too. Joints may lead round in a circle: the last one brings the parts together. A group moves as one part and a locked part stands still. A joint holds nothing back: everything can still be moved and changed as before. The Joints panel and Pose move the parts. |
| `joints` (`jointspanel`) | Open the Joints panel: a slider for every hinge and slider in the drawing, with its value, its home and its limits. A row under the cursor lights the joint's axis and parts in the model. |
| `play` (`motors`, `animate`) | Run the motors: every hinge or slider whose Motor is set to Speed or Function in the Joints panel, under Home, limits and motor, moves as time goes on, and all that is joined or geared to it follows. At a constant speed a joint swings between its Min and Max, and runs on without them. A Function gives the value at t seconds, angles in degrees, as 30*sin(360*t). Pause stops the clock, a typed number goes to that second, Restart to the start. Enter keeps the pose, Esc puts everything back. Parts that run into others turn red, also while it runs. |
| `pose` | Move parts on their joints: drag a part in the model and it turns or slides as its joint lets it, with everything that hangs on it. In a closed mechanism all the others follow, until one is at its limit. A typed number sets the joint moved last, a name and a number that one, as "Hinge 01=30". Home puts every joint back to its home, 0 unless the Joints panel sets another, Enter keeps the pose, Esc puts everything back. Shift+drag, or every drag after Chain (a right-click on Pose), pulls the part with the whole chain before it, as the bucket of an excavator arm: every joint on the way moves as little as it takes, within its limits, and out of reach the part stops as near as it gets. Joint goes back to one joint at a time. Parts that run into others turn red while they are dragged and are named when let go; two that overlapped as they were made only where they meet anew. With a SpaceMouse, click a part and the puck moves it on its joint: turn the cap for a hinge, push it for a slider. A click beside the parts gives the puck back to the view. |
| `slider` (`slide`) | Join two parts so that one slides along the other, as a drawer or a carriage on its rail. Click the edge or axis on the part that moves, then the one it runs along. Min and Max come from how long that is: a drawer stops at the back and comes out at the front. Between two parallel edges the part stays where it is, otherwise it is brought to the axis as by Mate. Line and everything else is as with Hinge. |

## Mate

| Command | Does |
|---|---|
| `mate` | Bring one part to another by a place on each, without keeping a relation: click a face, an edge or a corner of the part to move, then where it goes, and it slides there as if pulled by a magnet. Flat faces end up lying on each other, round ones (cylinders, cones) on one axis, round edges centred and flush, as a screw in its hole, and a corner, an end or the middle of an edge goes to a point without turning the part. What a click would take lights up. The part moves as little as it takes, so one mate and another after it hold together. Flip turns it the other way round, Offset leaves a gap, Angle turns it about the axis. With Copy=Yes the part stays where it is and every place clicked gets a copy, such as a screw in every hole, until Enter. A locked part can be the target but never moves. The whole group or block instance moves along. |

## Organisation

| Command | Does |
|---|---|
| `audit` | Check every object's geometry for validity. |
| `block` | Turn a selection into a block definition: pick the objects, then the base point, then name it. The objects stay where they are as its first instance, grouped; 'explodeblock' opens it again. The base point is where 'insert' later puts its point; Enter takes the origin. |
| `blocklist` | List the block definitions with their instance counts. |
| `breptomesh` (`meshify`) | Convert BREP objects into lightweight native meshes. |
| `bringforward` (`bringforwards`) | Nudge the selected objects one step towards the front. |
| `bringtofront` (`bf`) | Draw the selected objects on top of overlapping ones. |
| `changelayer` (`tolayer`) | Move objects to a layer by name (created if missing). |
| `count` | Count objects: totals by block, kind and layer (for takeoffs). |
| `explodeblock` | Open the selected blocks one level: their own parts become loose objects, their sub-assemblies blocks of their own. Groups that are not blocks are left as they are. |
| `getusertext` | Report the user text on the selected objects, as Rhino's GetUserText does: one key's value, or with Enter every key. |
| `group` | Group objects so clicking one selects them all. |
| `insert` | Insert a copy of a block at a point: one of the drawing's blocks, or FromFile, which makes a block of a model or point cloud file. That file is either embedded, a copy kept in the drawing, or linked, read from its own file whenever the drawing opens as Attach does; a scan is offered linked, anything else embedded. The file's origin goes to the insertion point. |
| `linetype` (`lt`, `setlinetype`) | Set the dash style of selected objects (Continuous/Dashed/…/ByLayer). |
| `lock` | Lock what is picked: still drawn and snapped to, but not pickable. |
| `lockother` | Lock everything except what you picked, as Rhino's LockOther does. |
| `matchprops` (`matchproperties`) | Copy an object's layer, colour, material, print width and hatch. |
| `meshtobrep` | Convert mesh objects into BREP objects. With MergeFaces=Yes, coplanar triangles become one flat face each, faceted holes, bosses, rounded corners, countersinks, domes and fillets become exact cylinders, cones, spheres and tori, faceted walls extruded from a curve, such as gear flanks, become one spline face each, and so does a fillet along such a wall's edge, also where it meets other fillets in a mitre; a closed mesh becomes a solid. |
| `pointcloud` (`pc`) | Point clouds: `info` says what a scan holds; `subsample` keeps an even fraction of its points, which is the cheap way to make a scan the laptop can orbit. |
| `printwidth` (`plotweight`, `printweight`) | Set the pen width selected objects plot with, or ByLayer. |
| `purge` | Remove empty layers and unused block definitions. |
| `sectionhatch` (`sectionstyle`) | Set how a section cut through selected objects is filled. |
| `sendbackward` (`sendbackwards`) | Nudge the selected objects one step towards the back. |
| `sendtoback` (`sb`) | Draw the selected objects behind overlapping ones. |
| `setusertext` (`setattributeusertext`) | Set a key of user text on the selected objects, as Rhino's SetUserText does. |
| `structure` (`blockmanager`, `blocktree`) | Open the Structure panel: the drawing's blocks and groups as a tree, sub-assemblies inside their assemblies. A click on a row selects it, the eye and the padlock hide and lock it, the row menu zooms, isolates, explodes a block or selects all its copies. |
| `ungroup` | Take the outermost group off the selected objects. Blocks open only when nothing but blocks is selected: picked beside other objects they stay closed, so a block is never exploded by accident. |
| `unlockall` (`unlock`) | Unlock every locked object, and every locked item on every sheet, whichever space it is run from. A detail's view lock is not one of them: that is `detaillock`'s. |
| `unlockselected` | Unlock the locked objects you pick and leave the rest locked. |
| `what` | Report details of the selected objects. |

## Selection

| Command | Does |
|---|---|
| `invert` (`selinv`) | Invert the selection. |
| `isolate` | Hide everything but the selected objects; 'unisolate' brings it back. |
| `selbad` (`selbadobjects`) | Select all objects with invalid geometry. |
| `selblock` (`selblocks`, `selblockinstance`) | Select every block instance. |
| `selclosedcrv` (`selclosedcurves`) | Select all closed curves. |
| `selclosedsolid` (`selclosedpolysrf`, `selclosedsolids`) | Select all closed solids and polysurfaces (no naked edges). |
| `selcolor` (`selcolour`) | Select all objects with the same display colour as the picked (or preselected) objects. |
| `selcrv` (`selcurves`) | Select all curves. |
| `seldup` | Select later duplicates of identical, identically-placed objects. |
| `selfilter` (`selectionfilter`) | Restrict viewport picking to one kind of object (Off = anything). 'selfiltertoggle' (F6-style) pauses/resumes without forgetting. |
| `selfiltertoggle` (`sft`) | Pause/resume the selection filter without changing its kind. |
| `selhatch` (`selhatches`) | Select all hatches. |
| `sellast` | Select the most recently created object. |
| `sellayer` | Select every object on a layer. |
| `sellevel` (`sellevels`, `selkote`) | Select all level marks (Kote). |
| `selmesh` (`selmeshes`) | Select all meshes. |
| `selname` | Select objects whose name contains the given text. |
| `selopencrv` (`selopencurves`) | Select all open curves. |
| `selopensolid` (`selopenpolysrf`, `selopensolids`) | Select all open solids and polysurfaces (with naked edges). |
| `selpointcloud` (`selpc`, `selpointclouds`) | Select all point clouds. |
| `selprev` | Restore the previous selection. |
| `selpt` (`selpoints`) | Select all point objects. |
| `selsolid` (`selsolids`) | Select all solids. |
| `selsrf` (`selsurfaces`) | Select all surfaces (clipping planes excluded). |
| `seltext` (`seltexts`) | Select all text objects. |
| `unisolate` | Show again what 'isolate' hid. |

## Solid editing

| Command | Does |
|---|---|
| `booleansplit` (`bsplit`) | Split solids with cutters, keeping every piece. |
| `cap` | Close the holes of open surfaces to make solids. Openings that are not quite clean, as a traced or scanned model leaves them, are closed within up to ten times the tolerance: slivers and doubled faces are tidied away, and faces hanging off the rest are kept as a separate object. An opening that is no plane, such as the zigzag foot of a spire with gables, is closed with flat pieces, and a curved patch only where no flat one fits. Surfaces that adjoin are joined first. The command line says how far it had to go. |
| `chamferedge` (`che`) | Chamfer edges: click the edges to bevel, Enter, then the distance. All picks every edge of the solid clicked on. Edges Ctrl+Shift-picked beforehand are taken as they are, and a solid picked whole has every edge bevelled. |
| `contour` | Section curves through objects at even spacing along Z, X, Y or the CPlane normal. |
| `copyhole` | Copy holes, bosses or pockets of a solid: click an edge of each, Enter, then the point to copy from and as many points to copy to as wanted, on the same solid or others, Enter when done. |
| `draftangle` (`adddraft`) | Give a whole solid a draft angle in one go, as ArtCAM's Add Draft does: every side standing steeper than the angle to the CPlane's Z leans to exactly that angle, holes widen the same way, so the part comes out of a mould. DraftAngle is set while selecting, a number typed there sets it, and Enter drafts at once. Neutral sets where each side keeps its size: Bottom keeps its foot, so a boss keeps the outline it stands on, Top keeps its top edge and widens the foot, Plane asks for a point the one neutral plane runs through. Pull draws another pull direction than the CPlane's Z as an arrow from two points. With solids selected beforehand the angle is asked instead. Faces picked beforehand with Ctrl+Shift are drafted alone, steep or not. Faces the kernel cannot lean, such as a sphere's, stay as they were. |
| `filletedge` (`fe`) | Fillet edges: click the edges to round, Enter, then the radius. All picks every edge of the solid clicked on. Edges Ctrl+Shift-picked beforehand are taken as they are, and a solid picked whole has every edge rounded. |
| `insetface` (`inset`) | Inset a flat face: a smaller copy of it is cut into the face, its outline the same distance inside all round, holes grown by as much. Straight outlines are joined to it at the corners, so the ring parts into trapezoids and the arrow lifts the inner face into a frustum. Drag inside the face or type the distance. The object stays whole, and pushpull then raises or sinks the inner face. |
| `intersect` (`int`) | Curves where surfaces or solids meet, every pair of them at once. |
| `mergeallcoplanarfaces` (`mergeallfaces`) | Fuse coplanar neighbouring faces of each selected polysurface. |
| `movehole` | Move holes, bosses or pockets of a solid: click an edge of each, Enter, then the point to move from and the point to move to, on the same solid or another. The place they leave is closed. |
| `pushpull` (`pp`, `moveface`) | SketchUp-style push/pull: click a face, then drag or type how far. Positive pushes the face outward, negative carves inward. |
| `section` (`sec`) | Cut the selection with a plane drawn as a line across it. |
| `splitface` (`sf`) | Split one face of a solid or polysurface into several, the object staying whole: click the face, then pick cutting curves, or press Enter and draw a line across it. When one line does not part the face yet, a ring say, draw the next until it does. Curves off the face are projected onto it. A cut must cross the face from edge to edge or close on it. Curves selected beforehand are the cutting curves, so only the face is asked for. |

## Solids

| Command | Does |
|---|---|
| `box` | Box from a base and height; Center spreads the base evenly, 3Point leans it. |
| `cone` | Cone from base center, radius and apex height, standing on the CPlane. |
| `cylinder` (`cyl`) | Cylinder from base center, radius and height, standing on the CPlane. |
| `sphere` (`sph`) | Sphere from center and radius; 2Point spans a diameter instead. |
| `torus` | Torus from center, major radius and tube radius. |

## Surfaces

| Command | Does |
|---|---|
| `blendcrv` (`blend`) | Blend curve between two curve ends, Tangent or Position. |
| `blendsrf` | G1 blend surface between two Ctrl+Shift-picked surface edges. |
| `dupborder` | Copy the open borders of surfaces, or the boundary of hatches, as curves. Faces Ctrl+Shift-picked beforehand give back the border around them. |
| `dupedge` | Duplicate Ctrl+Shift-picked edges as curves. |
| `dupfaceborder` | Duplicate the border wires of Ctrl+Shift-picked faces as curves. |
| `edgesrf` (`srfedges`) | Surface from 2, 3 or 4 connected edge curves. |
| `extendsrf` | Extend a surface past a Ctrl+Shift-picked boundary edge. |
| `extractisocurve` (`isocurve`) | Copy isocurves of a surface at picked points, in U, V or Both. |
| `extractsrf` (`extractsurface`, `extractface`) | Pull Ctrl+Shift-picked faces out of the polysurfaces holding them. |
| `extrude` (`ext`, `extrudecrv`, `extrudesrf`) | Extrude curves or surfaces straight out, by dragging or typing a distance. Flat ones go out along their own normal; Direction sets another way by two points or an axis. Cap, BothSides and KeepOriginal options. |
| `extrudetapered` (`extrudecrvtapered`, `taperext`) | Extrude closed curves or flat surfaces into solids whose sides lean in by a draft angle towards the far end, ready to come out of a mould; holes widen as the outside narrows, a negative angle flares the sides. Asked past the point where the sides meet, it extrudes as far as they still make a solid. DraftAngle changes the angle while picking the distance; KeepOriginal option. |
| `helix` | Helix from base center, radius, pitch and turns. |
| `loft` | Surface through two or more profile curves in order; Style Normal or Ruled. |
| `offsetsrf` | Offset surfaces along their normal, by dragging or typing a distance. |
| `patch` (`networksrf`) | Surface filling a boundary of two or more curves. |
| `pipe` | Pipe of a set radius around rail curves, capped or open. |
| `planarsrf` (`planar`, `planesrf`) | Planar surfaces from closed planar curves. |
| `plane` (`rectsrf`) | A rectangular plane corner to corner; or 3Points from an edge. |
| `plane3pt` (`3ptplane`, `plane3points`) | A rectangular plane from one edge and a width square off it. |
| `project` | Project curves onto a surface along the CPlane normal. |
| `pull` | Pull curves onto a surface, each point to its closest. |
| `revolve` (`rev`) | Revolve a curve around an axis by an angle. |
| `shell` | Hollow a solid, leaving it open at the face(s) you pick. |
| `srfpt` (`cornersrf`, `surfacefrompoints`) | A surface from 3 or 4 corners; Enter after the third makes a triangle. |
| `sweep1` (`sweep`) | Sweep a profile curve along one rail. |
| `sweep2` | Sweep a profile curve along two rails. |
| `unrollsrf` (`unroll`) | Unroll planar, cylindrical or conical faces flat onto an Unrolled layer. |
| `untrim` | Remove trims: click trim edges and each loop they are on goes, a hole or the outer border. On a polysurface or solid the hole, boss or pocket in the loop is closed. Picked whole, it loses its holes; a picture picked whole gets its whole frame back. |
| `untrimall` | Remove every trim from surfaces and pictures, border and holes. |
| `untrimborder` | Reset the outer border of surfaces and pictures, keep the holes. |
| `untrimholes` (`untrimhole`) | Remove every hole from surfaces and pictures, keep the outer border. Polysurfaces and solids get every hole, boss and pocket closed. |

## Toolpath

| Command | Does |
|---|---|
| `path` (`seam`, `weldseam`, `toolpath`) | Paths a tool runs along, such as weld seams. |
| `selpath` (`selpaths`, `selseam`, `selseams`) | Select all paths. |
| `simulate` (`robotsim`, `runpaths`) | Run the robot along paths, to see that it reaches them. |
| `tool` (`tcp`, `toolcenter`) | The tool on the robot and the point it works at, its tool centre point (TCP). |
| `toolangle` (`weldangle`, `headangle`) | How the tool stands along paths. |

## Transforms

| Command | Does |
|---|---|
| `align` | Line up the picked objects on the view's plane, as a layout program does: their edges or middles to the bounds of the pick, or spaced evenly with the first and the last left where they are. |
| `array` | Copies in a grid with set counts and spacing along the CPlane X and Y. |
| `arraypath` (`arraycrv`) | Copies along a curve; Freeform, Roadlike or no rotation. |
| `arraypolar` | Copies in a ring around a center, over a set angle. |
| `copy` (`co`, `cp`) | Copy objects or held parts from one point to others; Vertical copies along the CPlane normal only. |
| `mirror` (`mi`) | Mirror objects across a line picked in the CPlane; Copy keeps the original and is on until you turn it off for the session. |
| `move` (`m`) | Move objects or held parts from one point to another; Vertical moves along the CPlane normal only. |
| `orient` (`o2`) | Remap objects from two reference points to two target points (rotation + translation, Scale=Yes matches the point spacing). |
| `orient3pt` (`o3`) | Remap objects from three reference points to three target points (full 3D reorientation). |
| `projecttocplane` (`flatten`) | Flatten curves/surfaces/points onto the construction plane. |
| `rotate` (`ro`) | Rotate around the CPlane normal: type an angle, or pick a reference direction and drag it to its new heading (live preview). |
| `rotate3d` (`ro3`) | Rotate around an arbitrary axis picked as two points: type an angle, or point at a reference direction and swing it round to where it should end up (live preview). |
| `scale` | Scale about a base point: type a factor, or grab a reference point and drag it to its new position or type the new length it should have (live preview). |
| `scale1d` (`sc`) | Stretch along one direction only: type a factor and it stretches the way the cursor is pointing, or set the axis with a reference point and drag that to where it should end up, or type the new length the reference should have. |
| `scale2d` | Scale in the CPlane only (thickness along the CPlane normal is kept): type a factor, or grab a reference point and drag it or type the new length it should have. |
| `scalenu` | Scale by a different amount along each axis: type the three factors, or grab a reference point and drag it to where it should end up (live preview either way). |
| `setpt` (`setpoints`) | Force chosen coordinates of every control point to one value — the classic way to flatten walls onto a level (Z) or line things up on an axis. The axes chosen are kept until the program closes. |

