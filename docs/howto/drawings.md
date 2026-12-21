# Drafting & layouts

Blackbyrd3D has two spaces, like Rhino:

- **Model space** — one 3D world in real units.
- **Layouts** — paper sheets, shown as tabs, in millimetres in a metric
  document and in inches in an inch or feet one. Each sheet holds *detail
  views* (windows into the model), plus annotations that live on the paper.

The tab strip along the bottom switches workspaces. **Model** holds the
panes you model in; a sheet opens as the sheet, filling the viewport area.
Each tab remembers the arrangement of panes you left it in, splitters
included, and Properties, Layers and Display stay where you put them
throughout.

A space belongs to each pane as well, so a pane's own title menu lists
Model and every sheet in the drawing. Point one pane at a sheet and leave
the others on the model when you want the drawing and the thing it draws
side by side. Rhino makes you leave model space to look at a sheet.

<figure markdown="span">
  ![A drawing sheet with dimensioned detail views](../assets/img/drawing-sheet.png){ width="720" }
  <figcaption>A sheet with plan / elevation / perspective details, dimensions
  and hidden-line linework — all live windows into the 3D model.</figcaption>
</figure>

## Layouts

| Command | Does |
|---|---|
| `layout` | create/list/rename/delete sheets (A4–A0, Letter, Tabloid) |
| `detail` | drag a new detail view onto the sheet |
| `detailscale` | set the scale (accepts `1:50`, `2:1`, `1/4" = 1'-0"`, `1" = 20'`) |
| `detailmode` | wireframe / shaded / hidden / technical linework |
| `detaillock` | lock or unlock a detail's view and scale |
| `detailsection` | live section cut with hatching |

Run `detail` and click two opposite corners on the sheet. The model appears
inside the frame while you choose the second corner. The first detail uses
**Top, 1:100**; later details reuse the last successfully placed view and scale
for the current window.

The **View** and **Scale** command options are available at either corner.
Changing a setting returns you to placement without losing the first corner.
The scale stays fixed as you resize the frame. Choose **Fit** to fit the model
automatically as the rectangle changes; choose **Scale** to return to a fixed
scale. Escape cancels placement. The finished detail stays selected so you can
adjust its view and scale in **Properties**.

A scale is a ratio of real lengths, so 1:4 is a quarter of real size in any
units: an 18" part draws 114.3 mm (4 1/2") wide. In inch and feet documents
the scale list also offers architectural and engineering scales by name, such
as `1/4" = 1'-0"` and `1" = 20'`. Changing the document's units keeps every
detail at its scale.

Double-click a detail to *enter* it (pan/zoom acts on the model);
click outside to leave. Selected details show corner grips for
resizing; drag the body to move it. A dragged corner or frame lands on
object snaps, marked as a picked point is, so frames line up exactly with
each other and with the page.

Inside a detail, `top`, `front`, `isometric`, `perspective` and the other
views turn the detail, as do the views in the pane's title menu. On bare
paper they turn the one detail you have picked. A detail whose view is
locked keeps it.

**Locking a detail's view** keeps its view and scale: panning, zooming, named
views and scale changes leave it as it is, so you can step in to fix a line
without nudging the drawing. Tick **Lock** in the detail's Properties, or run
`detaillock` inside it. The frame is not locked: it still moves, resizes and
deletes like anything on the sheet, and cropping it shows more or less of the
model without shifting what is already drawn.

**Locking sheet items** works as it does in the model: pick a frame, a
border, a note, a dimension, a leader or a hatch on the sheet and run `lock`
(++ctrl+l++). It stays drawn and you can still snap to it, but a click or a
band no longer picks it, so it cannot be moved or deleted by accident. On
screen it is drawn faded; it prints as it always did. A locked detail can
still be double-clicked into. `lockother` locks the rest of the sheet, and
`unlockall` (++ctrl+shift+l++) unlocks everything, in the model and on every
sheet, though not a detail's view lock.

Anything picked on a sheet also gets a gumball: an X arrow, a Y arrow
and a pad that takes both at once. Drag a handle to move everything
picked, or type a distance to move it exactly that far. Hold Alt while
dragging an arrow or the pad to move a duplicate. Hold Shift while dragging
the pad on selected text to scale it uniformly about its visible centre.
Step into a detail and the gumball goes
back to holding the model objects inside it. There, or in model space,
Shift-drag a plane pad to scale equally along its two coloured axes while
leaving the axis normal to the pad unchanged. Alt+Shift makes and scales a
copy.

## Section views

Section views are a prototype in 0.22.0 and may still change.

`sectionview` turns a line across the plan into a section. Pick the two ends
in Top, then click the side to look toward; arrows show the way before you
click. The section opens on a tab of its own between **Model** and the
sheets, square on, cut along the line and with the construction plane in the
cut, so you can draw right on it.

- **Tabs** keep their own zoom and display mode, and the Model tab stays as
  you left it. **Sections** in a pane's title menu shows a section in that
  pane instead, beside the model.
- **Names** run A-A, B-B and on. A line drawn clear of the model makes an
  elevation, named Elevation 1 and on. Right-click the tab to rename or
  delete it.
- **What you draw there stays there**: lines, text, dimensions and hatches
  belong to the section and show nowhere else. Points land in the cut even
  when they snap to something behind it. Solids and surfaces are parts of
  the model as ever. **Shown in** in Properties sets a drawing free or takes
  it back.
- **Moving the line** moves the section, its view and its drawing. Deleting
  it deletes its drawing.
- **The mark** in plan has the letter at both ends and shows which way the
  section looks. With the section picked, **Mark** in Properties chooses an
  arrow, a filled triangle or a stroke. Hide the section to leave it out.
- **In perspective** the mark lies in the model, faint where something is in
  front of it. Pick a section by its line or letter and it cuts the model
  there, also while you drag it, until you let go of it.

A line drawn level in Front or Right cuts flat, which makes a floor plan.

**On a sheet**: right-click the section's tab and take **Place on Sheet**,
or pick the section under **View** in `detail`. Click a corner and press
Enter, and the frame takes in the whole section at the scale. The detail is
cut and square on, its view and scale are locked, and its label carries the
section's name. It follows when the section is moved, turned or renamed.
Plans on the sheet carry the marks, on screen, in print and in PDF, SVG and
DXF. Hide a section to leave its mark out.

## Reusing a layout

`savelayout` writes the open layout to a `.prynt` file: the paper, its
details, notes, dimensions, scale bars, north arrows and title block. `loadlayout` adds it
to any drawing as a new sheet, converted to that drawing's units. The model
itself is not in the file.

With a layout open, both sit on the toolbar, beside `detailmove`,
`scalebar` and `northarrow`.

## Annotations

`text`, `leader`, `dim`, `dimradius`,
`dimdiameter`, `dimangle`, `hatch` (corner picks or **Mode=Region** to
click inside linework), `scalebar`, `northarrow`, `titleblock`, `sheetindex`,
`revision`.

Everything on a sheet is clickable: drag to move, Delete to remove,
`annotedit` to change text or hatch patterns. All of it is undoable.

**Level marks** (`level`, also `kote`) live in the model and write the
height of the point they are set on, updated whenever the mark moves. In a
top view they are plan marks (a quartered circle on a cross), in a front,
back, left or right view side marks (a triangle under a line). A section
drawn flat on the Top plane takes **Type=Side**: the mark lies flat and
writes y. The reference height, size, suffix, a second line, unit, decimals
and decimal mark are set in Properties, for every selected mark at once.
`levelreference` picks the point that reads ±0, `sellevel` selects every
mark and `levelcast` turns marks into plain curves, hatches and text.

**Scale bars** (`scalebar`) follow the scale of the detail under them, or
the nearest one. Properties has the style (step, blocks, double blocks,
hollow, ticks, ruler or line), the scale, the units, the number and length of the
divisions, the labels and the colour, for every picked bar at once. A step
bar starts with one division and goes on in ever longer round steps: ten
divisions of 10 m are marked 10, 25, 50 and 100.

**North arrows** (`northarrow`) point along the model's Y axis and turn with
the plan detail under them, or the nearest one. Where true north is not Y,
set the angle in Properties, beside the style, size and colour.

**Associative dimensions**: a `dim` picked fully inside a detail
anchors to model space and re-projects when the detail pans or changes
scale. Hand-moving the dimension breaks the anchor on purpose.

**Paper units**: a dimension over a detail measures the model, in the
document's units. One drawn on bare paper measures the paper, in the units
the sheet is read in: millimetres in a metric document, inches in an inch or
feet document, as Rhino's templates set their layouts. Points and lengths
typed on bare paper are in those units too, so `2,1` on an inch sheet is two
inches across and one up, and `50mm` or `1in` still mean what they say. So
are text heights and arrow sizes, as CAD letters a drawing in its own units.
Print widths and hatch spacing stay in millimetres in any document.

**Print colour**: each layer has a print colour, black unless you change it.
Pick a layer and set it under **Print colour** in Properties. On a layout,
and in a print or PDF of one, the layer's lines, hatches and text show in
that colour; the model keeps showing the layer colour. A face in a shaded
detail keeps its own colour. A Rhino file brings its layers' print colours
with it, and an exported .3dm writes them back.

**Styles**: `dimstyle` creates named text/arrow sizes shared by the
document (`Standard`, `Small`, `Heading` are built in). In a metric document
they letter at 3.2, 2.2 and 6 mm, and in an inch or feet one at 1/8", 0.09"
and 1/4". Lettering keeps its sizes when the document's units change.

## Text and lettering

Use `text`, or the Text tool in the toolbar: on a layout it places a note,
in the model editable lettering. Click the anchor point, then type
directly beside the text in the drawing. Ctrl+Enter starts a new line; Enter,
Escape or a click back in the drawing finishes.
Double-click existing text to edit it in place, or use the live **Content**
field in Properties. Font family and style, letter height and alignment are
available there without opening another window. The alignment buttons set the
lines left, centred or right, and stand the text on its anchor point at the
top of its capitals, in the middle, or on the baseline of its last line, which
is where new text stands. Text edits support Undo and Redo.

Letter height measures capital letters, as drafting standards do: model
lettering uses the document's units, and layout notes use the units the sheet
is read in, inches in an inch or feet document and millimetres in a metric one.
The same goes for dimension and leader text, so 1/8" Standard text prints
capitals 1/8" tall. A drawing saved before this release measured a dimension's,
a leader's and a plain note's height as the font's size, which prints capitals
about 0.71 of it, and it goes on printing as it did. Each line aligns to the
picked baseline origin. Font metrics determine the spacing between lines.

Keep model lettering as **Editable text** to change its words and formatting
later. Place it on the active CPlane, a selected planar face or a plane facing
the current view. **Look at text** temporarily turns the camera square to an
angled text plane while editing and restores the previous view afterward; it
does not move the object. Placement survives moving, rotating, scaling, saving
and Undo, and saved geometry preserves its appearance when reopening the file.
Editable model text snaps cleanly at its baseline insertion point, four
oriented corners, four edge midpoints and centre. These references follow the
text plane when the object moves or rotates; converted curves expose their
ordinary outline snaps instead. Layout notes expose the same references in
paper space, with a high-contrast square marker at the insertion point and
corners. The selection rectangle and snap bounds are identical and follow the
actual font, alignment and named annotation style drawn on the sheet.

Choose **Curves**, **Planar surfaces** or **Solid** under Output in Properties
when you need ordinary modelling geometry, then press the Convert button that
appears beneath it. Curves and surfaces are grouped by default, so
selecting one contour selects the whole string; use `ungroup` to work with
individual pieces. Every output preserves the counters in letters such as B,
O and R. Solid output adds a positive depth along the text plane normal and is
capped. Conversion is one Undo step; geometry output no longer retains editable
words or font settings.

Native documents and PDF output retain the formatted notes. DXF note export
still uses plain text and does not retain the new font, style or alignment settings.

## Output

- `exportpdf` — vector linework, raster shaded views, all sheets or one.
- `exportsvg` — per-sheet vector output.
- `make2d` — flatten the model's hidden-line drawing into model-space
  curves.
