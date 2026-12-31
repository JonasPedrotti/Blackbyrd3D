"""3D OpenGL viewport: rendering, navigation, picking."""

from __future__ import annotations

import ctypes
import itertools
import math
import operator
import os
import re
import sys
import time
import traceback
from contextlib import contextmanager
from typing import NamedTuple

import numpy as np
import shiboken6
from OpenGL import GL
from PySide6.QtCore import QObject, QPoint, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QImage, QOpenGLContext, QPixmap
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QApplication, QMessageBox

from ..core import clipping as _clipping
from ..core import linetype as _lt
from ..core import spatial
from ..core.scene import SceneObject, drawn_box, outer_group
from ..core.snaps import lifted, parallel_lift
from ..core.tessellate import box_segments as _bbox_segments
from ..core.tessellate import merged
from ..utils import config as _cfg
from ..utils import units as _units
# Lives in utils so the launcher can set it without importing this
# module (and the kernel behind it); re-exported here for old callers.
from ..utils.glsetup import set_default_gl_format  # noqa: F401
from . import section_caps as _caps
from ..utils.math3d import (ANCHOR_NEAR, normalize,
                            ray_line_parameter, ray_plane, ray_plane_any,
                            ray_triangle_hits)
from ..utils.ui_thread import poster
from . import gpu_share, theme, vao_guard
from .ambient_occlusion import fade as ao_fade
from .camera import (
    STANDARD_VIEWS,
    Camera,
    ViewHistory,
    axis_view_after_swipe,
    drag_action,
    eased,
    pose_between,
    projection_for,
)

PICK_RADIUS_PX = 7.0
JOINT_PART_PX = 2.0
# How nearly a face's plane must run along the sight line before a click
# that misses it may try its edges instead: the sine of about six degrees.
EDGE_ON_SLANT = 0.1


def same_place_tolerance(depth: float) -> float:
    """How near two hits have to be to count as the same place.

    The document's own tolerance, since that is what "the same point"
    means everywhere else in the program, and a hair of the distance
    besides: a model far from the origin is measured in numbers with
    fewer decimals to spare.

    Never as wide as half the nudge that puts a curve in front of the face
    it lies on, a thousandth of the distance: up close, a drawing in metres
    seen from a step back, the document tolerance outgrew it and a click
    on a curve asked about the face behind.
    """
    from ..core import tolerance
    depth = abs(float(depth))
    return max(min(tolerance.tol(), depth * 5e-4), depth * 1e-6)


def ids_in_the_same_place(hits) -> list[str]:
    """The ids at the front of `hits` that are all in the same place.

    `hits` is what pick_hits gives back, nearest first. More than one of
    them means a click cannot say which was meant: they are not one in
    front of the other, they are in the same spot, and no camera angle
    will separate them. One of them means the click has its answer.

    A curve lying on a face is not this: the pick puts a curve a little
    in front of what it lies on so that it can be taken at all, and that
    nudge is bigger than this tolerance. It is an answer, not a question.
    """
    if not hits:
        return []
    first = hits[0][0]
    tol = same_place_tolerance(first)
    return [obj_id for depth, obj_id in hits if depth - first <= tol]


# How long the left button has to sit still before the objects under it are
# offered as a list instead of picked. Long enough that no ordinary click
# ever reaches it, short enough that you do not wonder whether it is coming.
HOLD_TO_CHOOSE_MS = 350
# How long turning to a named view takes, in milliseconds. Long enough to
# see which way the model went, short enough that nobody waits for it.
# Settable as display.view_transition_ms; 0 turns it off.
VIEW_FLIGHT_MS = 180.0

# Two edges this close to each other on screen are both taken to be under the
# cursor, and the one in front wins. Without a band, depth alone would let an
# edge seven pixels away steal a click aimed squarely at one you can see; with
# it, only edges you could plausibly have meant compete, and among those the
# front-most is the one you meant.
PICK_DEPTH_BAND_PX = 4.0

# How far forward an edge is treated as sitting when it is weighed against a
# face. An edge borders the face it lies on, so on depth alone the two are
# level and the face, being the larger target, would take every click. A
# thousandth of the distance is enough to settle that, and far too little to
# reach a face that is genuinely in front.
EDGE_PICK_BIAS = 0.999

# Control points are drawn as squares a few pixels across, so they are aimed
# at rather than pointed at and get a wider reach than an edge does.
CV_PICK_RADIUS_PX = 8.0

# which end of a bounding box each of its eight corners takes per axis
_BOX_CORNERS = np.array([(x, y, z) for x in (False, True)
                         for y in (False, True)
                         for z in (False, True)])

# Half-width of a control point marker, in pixels. A held one is drawn larger
# because the gumball stands on top of it and a marker the size of the rest
# vanishes under the middle of it.
CV_MARK_PX = 4.0
CV_HELD_PX = 5.5
EDGE_PICK_PX = 4.5        # a picked edge, wide enough to call feedback
EDGE_PICK_HALO_PX = 7.0   # the dark rim under it
PART_HOVER_PX = 3.0       # the outline of what a click would take
PART_HOVER_HALO_PX = 5.5


def cv_marker_size(points, eye, width, height, half_px):
    """World half-widths that draw `half_px` pixels either side of each point.

    A marker measured in world units changes size as you move: in perspective
    the far end of a curve gets points you can barely see while the near end
    gets ones the size of the model. What is wanted is a fixed size on the
    glass, so it is worked out per point, from how many pixels one world unit
    across the screen carries there.
    """
    right, _up = eye.right_up()
    pts = np.asarray(points, float).reshape(-1, 3)
    here = eye.project(pts, width, height)
    over = eye.project(pts + right, width, height)
    px = np.hypot(over[:, 0] - here[:, 0], over[:, 1] - here[:, 1])
    return half_px / np.maximum(px, 1e-9)


def arrows_that_fit(points, eye, width, height, gap_px,
                    most: int = 100) -> int:
    """How many arrows go on a curve, evenly spaced about `gap_px` apart on
    the screen, so every curve in sight has them as close together, and at
    least one in the middle. `points` are arrows already on the curve, an
    equal step apart with one step left free at each end."""
    pts = np.asarray(points, float).reshape(-1, 3)
    n = len(pts)
    if n < 2:
        return max(n, 1)
    shown = eye.project(pts, width, height)[:, :2]
    run = float(np.sum(np.hypot(*np.diff(shown, axis=0).T)))
    whole = run * (n + 1) / (n - 1)
    return max(1, min(most, int(whole / gap_px) - 1))


def _cv_corners(points, right, up, half):
    """The four corners of a screen-facing square round each point."""
    pts = np.asarray(points, float).reshape(-1, 3)
    half = np.asarray(half, float).reshape(-1, 1)
    dx = np.asarray(right, float) * half
    dy = np.asarray(up, float) * half
    return pts - dx - dy, pts + dx - dy, pts + dx + dy, pts - dx + dy


def cv_marker_quads(points, right, up, half):
    """Filled screen-facing squares round each point, as triangles (N*6, 3).

    Built on the camera's own right and up rather than world X and Y. The
    markers used to be two arms along the world axes, which is a cross only
    when you happen to be looking down Z: from anywhere near the horizon both
    arms lie edge-on and the marker collapses into the curve it sits on.
    """
    a, b, c, d = _cv_corners(points, right, up, half)
    return np.stack([a, b, c, a, c, d], axis=1).reshape(-1, 3)


def cv_marker_outline(points, right, up, half):
    """The four sides of each square, as line segments (N*8, 3)."""
    a, b, c, d = _cv_corners(points, right, up, half)
    return np.stack([a, b, b, c, c, d, d, a], axis=1).reshape(-1, 3)


# How long the view has to sit still before the next move counts as a new
# thing you did rather than more of the last one. Long enough to cover the
# gap between two wheel clicks, short enough that two deliberate moves are
# two steps back.
VIEW_SETTLE = 0.5

# Length of a direction arrow, in pixels, and the head as a fraction of it.
# ARROW_COUNT is how many go on a curve, and roughly how many on each face of
# a surface: enough to see the run at a glance, few enough to see through.
ARROW_PX = 22.0
# What has points a Ctrl+Shift click can hold: a point object is its point,
# and a picture's corners or a hatch's are not something to drag about.
PICKED_POINT_KINDS = ("curve", "surface", "solid", "compound", "mesh")
# How close on the screen two points of different objects must be drawn for
# a Ctrl+Shift click to ask which was meant.
STACK_PX = 3.0
# What a clipping plane leaves an edge on where it cuts: everything with
# faces, which a picture, a hatch or lettering is not.
CUT_EDGE_KINDS = ("solid", "surface", "mesh", "compound")
# A clipping plane's own arrow, longer than a direction arrow so it reads as
# a property of the whole plane rather than of the edge it happens to start
# near, and fixed on the glass for the same reason theirs is.
CLIP_ARROW_PX = 52.0
# Seen head on, the clipping plane's arrow runs into the glass and shows as
# a dot, so a ring with a cross or a dot in it stands in for it, this many
# pixels in radius. It comes in once the arrow is within about twenty degrees
# of the line of sight and the arrow goes out within about fifteen, so as a
# view turns there is always one or the other, and briefly both.
CLIP_MARK_PX = 16.0
CLIP_MARK_LINE_PX = 2.5
CLIP_MARK_SLANT = 0.35
CLIP_ARROW_MIN_SLANT = 0.25
ARROW_COUNT = 12
# the most selected paths that show their tools at once
PATH_TOOLS_MOST = 10
# the room between two arrows on a curve, on the glass
ARROW_GAP_PX = 2.5 * ARROW_PX
ARROW_HEAD = 0.34
ARROW_BARB = 0.17


def arrow_segments(points, dirs, fwd, right, length):
    """Little arrows standing at `points`, as line segments (N*6, 3).

    Six points per arrow: the shaft, then a barb either side of the tip. The
    barbs are swung out along whichever way across the arrow faces the camera,
    so the head still reads when the arrow runs straight at you, which is
    exactly the case that matters for a surface normal on the surface you are
    looking at.
    """
    pts = np.asarray(points, float).reshape(-1, 3)
    d = np.asarray(dirs, float).reshape(-1, 3)
    d = d / np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-12)
    ln = np.asarray(length, float).reshape(-1, 1)
    tip = pts + d * ln
    side = np.cross(d, np.asarray(fwd, float))
    flat = np.linalg.norm(side, axis=1, keepdims=True)
    # end-on, so there is no across to speak of: any direction square to the
    # arrow will do, and the camera's own right is square to it by definition
    side = np.where(flat < 1e-6, np.asarray(right, float),
                    side / np.maximum(flat, 1e-12))
    back = tip - d * ln * ARROW_HEAD
    barb = side * ln * ARROW_BARB
    return np.stack([pts, tip,
                     tip, back + barb,
                     tip, back - barb], axis=1).reshape(-1, 3)

MESH_VERT = """
#version 330 core
layout(location=0) in vec3 pos;
layout(location=1) in vec3 nrm;
layout(location=2) in float curv;
uniform mat4 uMVP;
uniform mat4 uView;
out vec3 vNormal;
out vec3 vPosView;
out float vCurv;
out float vWorldZ;
flat out int vMirrored;     // carried by a mirror, which swaps front and back
uniform int uClipCount;
uniform vec4 uClips[4];
out float gl_ClipDistance[4];
void main() {
    gl_Position = uMVP * vec4(pos, 1.0);
    for (int i = 0; i < uClipCount; ++i)
        gl_ClipDistance[i] = dot(uClips[i], vec4(pos, 1.0));

    vMirrored = determinant(mat3(uView)) < 0.0 ? 1 : 0;
    vNormal = mat3(uView) * nrm;
    vPosView = (uView * vec4(pos, 1.0)).xyz;
    vCurv = curv;
    vWorldZ = nrm.z;
}
"""

MESH_FRAG = """
#version 330 core
in vec3 vNormal;
in vec3 vPosView;
in float vCurv;
in float vWorldZ;
flat in int vMirrored;
uniform vec3 uColor;
uniform float uAlpha;
uniform int uZebra;
uniform int uDraft;         // 1 = draft-angle analysis
uniform float uDraftCos;    // cos(90deg - required draft)
uniform mat4 uEyeToWorld;   // the camera's view, inverted
uniform vec3 uPull;         // unit pull direction, in the world
uniform int uParting;       // 1 = past the parting plane the pull turns
uniform vec3 uPartAt;       // a point on the parting plane
uniform float uCurvRange;   // >0 enables curvature false-colour
uniform int uRendered;      // 1 = environment-lit rendered mode
uniform float uMetallic;
uniform float uRoughness;
uniform int uFlat;          // 1 = a flat mark (a solid hatch): no lighting
uniform int uPlaster;       // 1 = soft overcast light on matte white
out vec4 frag;
void main() {
    if (uFlat == 1) {
        frag = vec4(uColor, uAlpha);
        return;
    }
    vec3 n = normalize(vNormal);
    bool front = gl_FrontFacing != (vMirrored == 1);
    if (!front) n = -n;
    vec3 l = normalize(-vPosView);
    float diff = max(dot(n, l), 0.0);
    if (uCurvRange > 0.0) {
        float t = clamp(vCurv / uCurvRange * 0.5 + 0.5, 0.0, 1.0);
        vec3 cold = vec3(0.15, 0.35, 0.9);
        vec3 flat_ = vec3(0.25, 0.8, 0.35);
        vec3 hot = vec3(0.95, 0.25, 0.2);
        vec3 cc = t < 0.5 ? mix(cold, flat_, t * 2.0)
                          : mix(flat_, hot, (t - 0.5) * 2.0);
        frag = vec4(cc * (0.45 + 0.55 * diff), uAlpha);
        return;
    }
    if (uDraft == 1) {
        // back from the eye into the world, so far and carried objects
        // read their own normals and positions
        vec3 wn = normalize(mat3(uEyeToWorld) * normalize(vNormal));
        vec3 pull = uPull;
        if (uParting == 1) {
            vec3 wp = (uEyeToWorld * vec4(vPosView, 1.0)).xyz;
            if (dot(wp - uPartAt, uPull) < 0.0) pull = -uPull;
        }
        float c = dot(wn, pull);
        vec3 col;
        if (c < -0.02)      col = vec3(0.85, 0.25, 0.2);    // undercut
        else if (c < uDraftCos) col = vec3(0.3, 0.5, 0.9);  // needs draft
        else                col = vec3(0.35, 0.8, 0.4);     // ok
        frag = vec4(col * (0.45 + 0.55 * diff), uAlpha);
        return;
    }
    if (uZebra == 1) {
        // stripes follow the reflection direction: any kink in the surface
        // shows as a jag in the stripes
        vec3 r = reflect(normalize(vPosView), n);
        float band = sin(40.0 * r.y);
        float stripe = smoothstep(-0.06, 0.06, band);
        vec3 zebra = mix(vec3(0.06), vec3(0.95), stripe);
        frag = vec4(zebra * (0.55 + 0.45 * diff), uAlpha);
        return;
    }
    if (uRendered == 1) {
        // three-light studio: key from camera-up-left, cool fill, rim
        vec3 key = normalize(vec3(-0.4, 0.35, 0.85));
        vec3 fill = normalize(vec3(0.7, 0.1, 0.25));
        vec3 kd = uColor * mix(1.0, 0.35, uMetallic);
        float dk = max(dot(n, key), 0.0);
        float df = max(dot(n, fill), 0.0);
        // hemisphere ambient: bluish sky above, warm ground bounce
        float hemi = n.y * 0.5 + 0.5;
        vec3 amb = mix(vec3(0.16, 0.14, 0.12), vec3(0.20, 0.22, 0.26),
                       hemi);
        float gloss = mix(64.0, 6.0, clamp(uRoughness, 0.0, 1.0));
        vec3 h = normalize(key + l);
        float spec_i = pow(max(dot(n, h), 0.0), gloss)
                       * mix(0.25, 0.9, uMetallic)
                       * mix(1.0, 0.25, uRoughness);
        vec3 spec_c = mix(vec3(1.0), uColor, uMetallic);
        float fres = pow(1.0 - max(dot(n, l), 0.0), 3.0) * 0.25;
        vec3 c = kd * (amb + vec3(0.95, 0.93, 0.88) * dk
                       + vec3(0.25, 0.28, 0.34) * df)
                 + spec_c * spec_i + vec3(fres);
        frag = vec4(c, uAlpha);
        return;
    }
    if (uPlaster == 1) {
        // a bright sky over a grey floor, in world space so faces keep their
        // tone as the view turns, a gentle key from the camera, and faces
        // seen edge-on darkened a little the way occlusion darkens creases
        float up = (front ? vWorldZ : -vWorldZ) * 0.5 + 0.5;
        float sky = mix(0.58, 0.86, up);
        vec3 key = normalize(vec3(-0.35, 0.45, 0.82));
        float dk = max(dot(n, key), 0.0);
        float facing = mix(0.80, 1.0, smoothstep(0.0, 0.6, diff));
        vec3 c = uColor * min(sky + 0.22 * dk, 1.05) * facing;
        frag = vec4(min(c, vec3(1.0)), uAlpha);
        return;
    }
    vec3 base = uColor * (0.30 + 0.70 * diff);
    float spec = pow(max(dot(reflect(-l, n), l), 0.0), 48.0) * 0.18;
    frag = vec4(base + vec3(spec), uAlpha);
}
"""

LINE_VERT = """
#version 330 core
layout(location=0) in vec3 pos;
uniform mat4 uMVP;
uniform int uClipCount;
uniform vec4 uClips[4];
out float gl_ClipDistance[4];
void main() {
    gl_Position = uMVP * vec4(pos, 1.0);
    for (int i = 0; i < uClipCount; ++i)
        gl_ClipDistance[i] = dot(uClips[i], vec4(pos, 1.0));
}
"""

LINE_FRAG = """
#version 330 core
uniform vec4 uColor;
out vec4 frag;
void main() { frag = uColor; }
"""

# A scan's points: colour rides on the vertex, the size is pixels, and a
# selected cloud is tinted towards the selection colour on the card rather
# than recoloured point by point on the CPU.
POINT_VERT = """
#version 330 core
layout(location=0) in vec3 pos;
layout(location=1) in vec3 rgb;
uniform mat4 uMVP;
uniform float uPointSize;
uniform int uClipCount;
uniform vec4 uClips[4];
out vec3 vColor;
out float gl_ClipDistance[4];
void main() {
    gl_Position = uMVP * vec4(pos, 1.0);
    gl_PointSize = uPointSize;
    for (int i = 0; i < uClipCount; ++i)
        gl_ClipDistance[i] = dot(uClips[i], vec4(pos, 1.0));
    vColor = rgb;
}
"""

POINT_FRAG = """
#version 330 core
in vec3 vColor;
uniform vec3 uColor;        // the object's colour when points carry none
uniform float uColorMix;    // 0 = vertex colour, 1 = uColor
out vec4 frag;
void main() { frag = vec4(mix(vColor, uColor, uColorMix), 1.0); }
"""

# A point object: a disc of uSize pixels with a uRim-pixel ring round it,
# anti-aliased at both edges.
MARKER_VERT = """
#version 330 core
layout(location=0) in vec3 pos;
uniform mat4 uMVP;
uniform float uSize;
uniform int uClipCount;
uniform vec4 uClips[4];
// Pulled toward the camera so a marker on a surface is not hidden by it:
// toward the eye in xyz when w is 1, else straight forward in depth.
uniform vec4 uPullTo;
uniform float uPull;
out float gl_ClipDistance[4];
void main() {
    if (uPullTo.w > 0.5) {
        gl_Position = uMVP * vec4(mix(pos, uPullTo.xyz, uPull), 1.0);
    } else {
        gl_Position = uMVP * vec4(pos, 1.0);
        gl_Position.z -= uPull * gl_Position.w;
    }
    gl_PointSize = uSize;
    for (int i = 0; i < uClipCount; ++i)
        gl_ClipDistance[i] = dot(uClips[i], vec4(pos, 1.0));
}
"""

MARKER_FRAG = """
#version 330 core
uniform vec4 uFill;
uniform vec4 uColor;        // the rim
uniform float uSize;
uniform float uRim;
out vec4 frag;
void main() {
    float radius = 0.5 * uSize;
    float r = length(gl_PointCoord - 0.5) * uSize;
    float cover = clamp(radius - r, 0.0, 1.0);
    if (cover <= 0.0)
        discard;
    float rim = clamp(r - (radius - uRim) + 0.5, 0.0, 1.0);
    vec4 c = mix(uFill, uColor, rim);
    frag = vec4(c.rgb, c.a * cover);
}
"""

THICK_VERT = """
#version 330 core
layout(location=0) in vec3 pos;      // this end of the segment
layout(location=1) in vec3 other;    // the far end
layout(location=2) in float side;    // +1 / -1 across the line
uniform mat4 uMVP;
uniform vec2 uViewport;              // in the pixels uWidthPx is given in
uniform float uWidthPx;
uniform float uPixel;                // one pixel of the picture, in those
uniform int uClipCount;
uniform vec4 uClips[4];
out float gl_ClipDistance[4];
noperspective out float vAcross;     // picture pixels off the centre line
// picture pixels in from each end, negative past it, for the round cap
noperspective out float vInA;
noperspective out float vInB;
// how far the depth buffer runs along the line in one picture pixel
flat out float vDepthPerPx;
const float NEAR_W = 1e-5;
// An axis running behind the eye is billions of pixels long on screen, and
// a value that differs between its ends then interpolates hundreds of
// pixels wrong. Its ends are far off screen anyway, so it goes uncapped.
const float CAP_MAX_PX = 1e5;
void main() {
    vec4 p = uMVP * vec4(pos, 1.0);
    vec4 q = uMVP * vec4(other, 1.0);
    vec3 at = pos;
    // An end behind the eye has no place on screen, so it slides along
    // the segment to just in front; GL_LINES had the card clip for it.
    if (p.w < NEAR_W && q.w < NEAR_W) {
        gl_Position = vec4(0.0, 0.0, 2.0, 1.0);
        vAcross = 0.0;
        vInA = 0.0;
        vInB = 0.0;
        vDepthPerPx = 0.0;
        for (int i = 0; i < uClipCount; ++i)
            gl_ClipDistance[i] = -1.0;
        return;
    }
    vec4 p0 = p;
    if (p.w < NEAR_W) {
        float t = (NEAR_W - p.w) / (q.w - p.w);
        p = mix(p, q, t);
        at = mix(pos, other, t);
    }
    if (q.w < NEAR_W)
        q = mix(q, p0, (NEAR_W - q.w) / (p0.w - q.w));
    for (int i = 0; i < uClipCount; ++i)
        gl_ClipDistance[i] = dot(uClips[i], vec4(at, 1.0));

    vec2 half_vp = uViewport * 0.5;
    vec2 sp = p.xy / p.w * half_vp;
    vec2 sq = q.xy / q.w * half_vp;
    vec2 dir = sq - sp;
    float len = length(dir);
    vec2 u = len > 1e-6 ? dir / len : vec2(1.0, 0.0);
    vec2 n = vec2(-u.y, u.x);
    // the line and a pixel of fringe each side for the fragment shader to
    // fade over, and as far past each end for a round cap, so the segments
    // of a polyline meet at a bend in a round join instead of a notch
    float half_w = 0.5 * max(uWidthPx, uPixel) + uPixel;
    bool capped = len < CAP_MAX_PX;
    float back = capped ? half_w : 0.5 * uPixel;
    sp += n * side * half_w - u * back;
    // The cap reaches past the end, so it takes the depth the line would
    // have there, not the end's own: on a curve running away from the eye
    // the next segment lay a hair behind this cap's faint rim, lost the
    // depth test to it, and a circle of short segments came out dashed.
    float zp = p.z / p.w;
    float slope = len > 1e-6 ? (q.z / q.w - zp) / len : 0.0;
    float z = zp - slope * back;
    // window depth is half the NDC depth
    vDepthPerPx = capped ? 0.5 * abs(slope) * uPixel : 0.0;
    // n turns round at the far end (_thick_arrays puts it at corners 2
    // and 3), so the far end's sides count the other way
    float end = (gl_VertexID & 2) == 0 ? 1.0 : -1.0;
    vAcross = side * end * half_w / uPixel;
    float near_end = -half_w / uPixel;
    float far_end = (len + half_w) / uPixel;
    vInA = !capped ? CAP_MAX_PX : end > 0.0 ? near_end : far_end;
    vInB = !capped ? CAP_MAX_PX : end > 0.0 ? far_end : near_end;
    gl_Position = vec4(sp / half_vp * p.w, z * p.w, p.w);
}
"""

# Coverage of a box-filtered line, so an edge fades over a pixel instead
# of stepping. A faint pixel is written a little deeper than a solid one,
# by more where the line runs steeply into the depth: where two segments
# of a polyline overlap, at a bend or all along a circle of short ones, the
# stronger of the two wins the depth test rather than whichever came first.
# Only the fringe moves back; the line's own middle keeps the curve nudge,
# so a curve still lies over the face it is drawn on.
THICK_FRAG = """
#version 330 core
uniform vec4 uColor;
uniform float uWidthPx;
uniform float uPixel;
noperspective in float vAcross;
noperspective in float vInA;
noperspective in float vInB;
flat in float vDepthPerPx;
out vec4 frag;
void main() {
    float w = uWidthPx / uPixel;
    float past = max(max(-vInA, -vInB), 0.0);
    float off = length(vec2(past, vAcross));
    float cover = clamp(0.5 * max(w, 1.0) + 0.5 - off, 0.0, 1.0)
                  * min(w, 1.0);
    if (cover <= 0.0)
        discard;
    frag = vec4(uColor.rgb, uColor.a * cover);
    // pushed back past where the line itself runs a few pixels on, so
    // where two short segments of a curve overlap, the faint rim of one
    // never hides the solid middle of the next, whichever way it runs
    gl_FragDepth = gl_FragCoord.z
                   + (1.0 - cover) * (2e-7 + 3.0 * vDepthPerPx);
}
"""

TEX_VERT = """
#version 330 core
layout(location=0) in vec3 pos;
layout(location=1) in vec2 uv;
uniform mat4 uMVP;
out vec2 vUV;
void main() { gl_Position = uMVP * vec4(pos, 1.0); vUV = uv; }
"""

TEX_FRAG = """
#version 330 core
in vec2 vUV;
uniform sampler2D uTex;
uniform float uAlpha;
out vec4 frag;
void main() {
    vec4 picture = texture(uTex, vUV);
    frag = vec4(picture.rgb, picture.a * uAlpha);
}
"""

BG_VERT = """
#version 330 core
layout(location=0) in vec2 pos;
out float vY;
void main() { vY = pos.y * 0.5 + 0.5; gl_Position = vec4(pos, 0.999, 1.0); }
"""

BG_FRAG = """
#version 330 core
in float vY;
uniform vec3 uTop;
uniform vec3 uBottom;
out vec4 frag;
void main() { frag = vec4(mix(uBottom, uTop, vY), 1.0); }
"""

# A wallpaper: the background quad squeezed into `uRect` (NDC corners).
WALL_VERT = """
#version 330 core
layout(location=0) in vec2 pos;
uniform vec4 uRect;
out vec2 vUV;
void main() {
    vUV = pos * 0.5 + 0.5;
    gl_Position = vec4(mix(uRect.xy, uRect.zw, vUV), 0.999, 1.0);
}
"""

WALL_FRAG = """
#version 330 core
in vec2 vUV;
uniform sampler2D uTex;
uniform float uGray;
uniform vec3 uFade;
out vec4 frag;
void main() {
    vec4 c = texture(uTex, vUV);
    float l = dot(c.rgb, vec3(0.299, 0.587, 0.114));
    vec3 gray = mix(vec3(l), uFade, 0.55);
    frag = vec4(mix(c.rgb, gray, uGray), c.a);
}
"""


def wallpaper_fit(image_aspect: float, view_aspect: float) -> tuple:
    """Half the wallpaper's width and height in NDC: the whole picture,
    as large as the pane lets it be, centred."""
    if image_aspect >= view_aspect:
        return 1.0, view_aspect / max(image_aspect, 1e-9)
    return image_aspect / max(view_aspect, 1e-9), 1.0


OPENGL_NEEDED = (3, 3)          # the shaders are GLSL 3.30 core


def opengl_shortfall(version, has_shaders: bool) -> str | None:
    """What to tell someone whose OpenGL cannot run the viewport, or None.

    `version` is the driver's GL_VERSION string. A context without shader
    entry points is too old whatever it says; one with them is too old
    below 3.3 (Virgl's 2.1, say). None when the version is new enough or
    unreadable: the driver's own compile log then says more.
    """
    text = (version.decode(errors="replace") if isinstance(version, bytes)
            else version or "").strip()
    if has_shaders:
        found = re.match(r"(OpenGL ES )?(\d+)\.(\d+)", text)
        if found is None:
            return None
        es, major, minor = found.groups()
        if not es and (int(major), int(minor)) >= OPENGL_NEEDED:
            return None
    if text:
        named = text if text.startswith("OpenGL") else f"OpenGL {text}"
        got = f"this system only provides {named}"
    else:
        got = "no capable OpenGL driver was found"
    return (f"Blackbyrd3D needs OpenGL 3.3, but {got}.\n\n"
            "Update your GPU drivers. In a virtual machine, enable 3D "
            "acceleration. Over remote desktop, or in an Android Linux "
            "container with Virgl, switch to Mesa's software renderer "
            "(llvmpipe), which provides 3.3.")


def _gl_version():
    try:
        return GL.glGetString(GL.GL_VERSION)
    except Exception:                                         # noqa: BLE001
        return None


_ARROWHEAD_CURSORS: dict[tuple[int, float], QCursor] = {}


def _system_cursor_px(dpr: float) -> int:
    if sys.platform == "win32":
        n = ctypes.windll.user32.GetSystemMetrics(14)       # SM_CYCURSOR
        if n > 0:
            return n
    return round(32 * dpr)


# the system arrow's head at 32 px, its outline and back slants unchanged
_ARROWHEAD = (
    "##",
    "###",
    "#o##",
    "#oo##",
    "#ooo##",
    "#oooo##",
    "#ooooo##",
    "#oooooo##",
    "#ooooooo##",
    "#oooooooo##",
    "#ooooooooo##",
    "#oooooooooo#",
    "#oooo#######",
    "#ooo#",
    "#oo#",
    "#o##",
    "###",
)


def _arrowhead_cursor(dpr: float) -> QCursor:
    """The arrow without its tail: a command is running, but wants no point."""
    n = _system_cursor_px(dpr)
    cur = _ARROWHEAD_CURSORS.get((n, dpr))
    if cur is not None:
        return cur
    img = QImage(32, 32, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    for y, row in enumerate(_ARROWHEAD):
        for x, c in enumerate(row):
            img.setPixelColor(x, y, QColor(0, 0, 0) if c == "#"
                              else QColor(255, 255, 255))
    pix = QPixmap.fromImage(img)
    if n != 32:
        pix = pix.scaled(n, n, Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.FastTransformation)
    pix.setDevicePixelRatio(dpr)
    cur = _ARROWHEAD_CURSORS[(n, dpr)] = QCursor(pix, 0, 0)
    return cur


class ShaderError(RuntimeError):
    """The driver refused one of the viewport's shaders."""


def _compile(vert_src: str, frag_src: str) -> int:
    def sh(kind, src):
        s = GL.glCreateShader(kind)
        GL.glShaderSource(s, src)
        GL.glCompileShader(s)
        if not GL.glGetShaderiv(s, GL.GL_COMPILE_STATUS):
            raise ShaderError(GL.glGetShaderInfoLog(s).decode())
        return s

    prog = GL.glCreateProgram()
    vs, fs = sh(GL.GL_VERTEX_SHADER, vert_src), sh(GL.GL_FRAGMENT_SHADER, frag_src)
    GL.glAttachShader(prog, vs)
    GL.glAttachShader(prog, fs)
    GL.glLinkProgram(prog)
    if not GL.glGetProgramiv(prog, GL.GL_LINK_STATUS):
        raise ShaderError(GL.glGetProgramInfoLog(prog).decode())
    GL.glDeleteShader(vs)
    GL.glDeleteShader(fs)
    return prog


def _dashed_edge_segments(mesh, pattern, scale):
    """Rebuild the object's edge segments as dash segments: regroup the
    flattened GL_LINES back into per-edge polylines (via edge_of_segment) and
    run each through the linetype dasher.

    In the mesh's own coordinates, in and out, because that is what the
    buffers take: a dash pattern is measured along a polyline and does
    not care where the polyline is, and handing back the world's numbers
    here would put a far object twice as far away as it is.
    """
    from ..core.linetype import dash_polyline
    segs = mesh.local_edges
    eos = getattr(mesh, "edge_of_segment", None)
    if eos is None or not len(segs):
        return segs
    out = []
    eos = np.asarray(eos)
    for edge_id in np.unique(eos):
        es = segs[eos == edge_id]                 # (n, 2, 3) in edge order
        poly = np.vstack([es[:, 0, :], es[-1:, 1, :]])
        out.extend(dash_polyline(poly, pattern, scale))
    if not out:
        return np.zeros((0, 2, 3), np.float32)
    return np.ascontiguousarray(out, np.float32)


# Vertex attribute layouts, as (location, floats, stride, byte offset).
# Two shapes cover everything drawn: bare positions, and the seven-float
# vertex the shaded and wide-line shaders both read.
_POINT_ATTRS = ((0, 3, 0, 0),)
_WIDE_ATTRS = ((0, 3, 28, 0), (1, 3, 28, 12), (2, 1, 28, 24))

# What can share a draw call. A mesh past the triangle limit keeps its own,
# which is no loss: the call is nothing beside the triangles, and merging it
# would hold it on the card twice.
BATCH_KINDS = frozenset(("solid", "surface", "compound", "curve", "mesh"))
BATCH_MAX_TRIANGLES = 2048
# A run is cut where a mesh's serial says to rather than every so many
# objects: a cut by position would move every batch after a deleted object,
# and they would all have to go up again. This way one change costs one batch.
BATCH_CUT_EVERY = 256
BATCH_MAX_OBJECTS = 1024
# How far apart two far objects' anchors may be and still share a batch.
# Their offsets from the batch's anchor go to the card as float32, which
# steps a few thousandths of a unit at this distance.
BATCH_SPAN = 65536.0
# Half the width of a snap marker on screen, in pixels.
SNAP_MARKER_PX = 11.0
# Draws a batch can go unused before its buffers are given back. Not one:
# each detail on a sheet is a draw with its own idea of what is shown.
BATCH_KEEP_DRAWS = 256


def _back_to_front(centres, valid, eye):
    """Indices ordering objects farthest from `eye` first.

    Translucency composites correctly only back to front. One subtraction
    over the whole frame rather than a norm per object: on a large drawing
    this ran thousands of times a frame, in every viewport, to reorder
    objects that had not moved.

    Objects whose bounds are not known yet score zero, which puts them last,
    where they sorted when the key was worked out per object. The sort is
    stable, so the draw_order the list arrives in survives a tie — an
    unstable one would let coincident faces swap places between frames.
    """
    keys = np.zeros(len(centres))
    if len(centres) and valid.any():
        keys[valid] = -np.linalg.norm(centres[valid] - eye, axis=1)
    return np.argsort(keys, kind="stable")


def _blend_over():
    """Colour over what is there, and the picture's alpha kept opaque: Qt
    lays the pane over the window by it, and a line's faded edge that
    thinned it let the window show through as a pale fringe."""
    GL.glBlendFuncSeparate(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA,
                           GL.GL_ONE, GL.GL_ONE_MINUS_SRC_ALPHA)


def _thick_arrays(segments):
    """Per-segment quads for the screen-space wide-line shader.

    Vertex layout: pos(3) other(3) side(1) — each corner carries its own end
    of the segment, the far end, and which side to be offset to. The shader
    does the widening, which is why the width can be in pixels.
    """
    segs = segments.astype(np.float32)
    n = len(segs)
    a, b = segs[:, 0], segs[:, 1]
    # quad = A+n, A-n, B-n, B+n
    verts = np.empty((n, 4, 7), np.float32)
    verts[:, 0, :3] = a
    verts[:, 0, 3:6] = b
    verts[:, 0, 6] = 1.0
    verts[:, 1, :3] = a
    verts[:, 1, 3:6] = b
    verts[:, 1, 6] = -1.0
    verts[:, 2, :3] = b
    verts[:, 2, 3:6] = a
    verts[:, 2, 6] = 1.0
    verts[:, 3, :3] = b
    verts[:, 3, 3:6] = a
    verts[:, 3, 6] = -1.0
    idx = (np.arange(n, dtype=np.uint32)[:, None] * 4
           + np.array([0, 1, 2, 0, 2, 3], np.uint32)[None, :]).ravel()
    return verts.reshape(-1, 7), idx


# The GPU draws in float32, whose grid is 8mm wide at 100,000 units and
# 6cm at a million: a survey that far out reads slightly wrong, and the
# world-to-eye subtraction inside one absolute MVP re-rounds every frame
# the camera moves, which is the swimming you see when you orbit it. So
# a far mesh is uploaded relative to an anchor near it, and the anchor
# is folded back into each matrix in float64, where the subtraction
# costs nothing, just before the cast. Near the origin the anchor is
# None and every object shares the frame's one float32 matrix, which is
# what keeps _set_mvp's one-upload-per-frame behaviour on the scenes
# that never had the problem.
#
# A mesh that keeps its coordinates as offsets (core/tessellate.py) has
# already done the subtracting, so its anchor is simply where it sits and
# the offsets go to the card untouched. ANCHOR_NEAR is what is left for
# the meshes near home that hold the world's own numbers.


def mesh_anchor(mesh):
    """Where a mesh's data is uploaded relative to, or None near home.

    A mesh that keeps its coordinates as offsets has already answered
    this: it is where it sits, and the offsets are what goes to the card
    as they are. One that holds the world's own numbers, which is every
    mesh near home, is uploaded as it always was.
    """
    if getattr(mesh, "far", False):
        return np.asarray(mesh.origin, float)
    b = mesh.bounds()
    if b is None:
        return None
    centre = (np.asarray(b[0], float) + np.asarray(b[1], float)) * 0.5
    if float(np.abs(centre).max()) <= ANCHOR_NEAR:
        return None
    return centre


def view_anchor(target):
    """The overlay anchor: where the camera looks, when that is far.

    Overlays — the gumball, the rubber band, control points, ghosts —
    re-upload every frame, so unlike a mesh they can share one moving
    anchor, and everything worth overlaying is near the target.
    """
    t = np.asarray(target, float)
    if float(np.abs(t).max()) <= ANCHOR_NEAR:
        return None
    return t


# The dotted frame round picked text: each dot's length and the distance
# from one dot to the next, in pixels.
TEXT_FRAME_DOT_PX = 1.5
TEXT_FRAME_DOT_GAP_PX = 6.0
# how long the mouse and the wheel rest before idle preparation goes on
SNAP_WARM_REST_S = 0.4


def _pick_bounds(obj):
    """An object's bounds for picking: its mesh's, or for text the frame
    a click inside picks it by."""
    from ..core.text_object import TextShape
    if isinstance(obj.shape, TextShape):
        box = obj.shape.frame_box()
        return box.min(axis=0), box.max(axis=0)
    return obj.mesh.bounds()


# The last shape ghosted and what it tessellated to. A ghost is one shape
# handed to every pane in turn, and four panes tessellating it for themselves
# is four times the wait for four identical meshes, on every mouse move.
_ghost_memo = (None, None)


def _ghost_mesh(shape):
    """What a pane draws for a ghost of `shape`, or None if it will not
    tessellate. The panes only read it, so they can all have the one."""
    global _ghost_memo
    from ..core.hatch import HatchGroup, HatchShape
    from ..core.tessellate import DisplayMesh, tessellate
    if isinstance(shape, DisplayMesh):
        return shape                # already what a pane draws
    if _ghost_memo[0] is shape:     # held here, so `is` cannot be a new shape
        return _ghost_memo[1]
    drawn = shape
    if isinstance(shape, (HatchShape, HatchGroup)) and not shape.solid:
        # only its lines: the face a line hatch carries is its
        # background, and a ghost of it read as a tint over the area
        drawn = shape.drawn()
    try:
        mesh = tessellate(drawn)
    except Exception:                                      # noqa: BLE001
        mesh = None
    _ghost_memo = (shape, mesh)
    return mesh


def _forget_ghost_mesh():
    """Let go of the last ghost: it should not outlive the command."""
    global _ghost_memo, _corners_memo
    _ghost_memo = (None, None)
    _corners_memo = (None, None)


# The last ghost's triangles as corners and its lines as point pairs, by
# the ghost's serial number. Every pane paints the one ghost whenever
# anything moves, and an array's ghost is hundreds of thousands of
# triangles; it only changes when the mouse does.
_corners_memo = (None, None)


def _ghost_corners(dm):
    """A ghost's triangle corners and line ends, world coordinates, either
    one None if it has none. The panes only read them."""
    global _corners_memo
    if _corners_memo[0] != dm.uid:
        tris = (dm.vertices[dm.triangles.ravel()]
                if dm.has_faces and len(dm.triangles) else None)
        segs = (dm.edge_segments.reshape(-1, 3)
                if len(dm.edge_segments) else None)
        _corners_memo = (dm.uid, (tris, segs))
    return _corners_memo[1]


def shown_edge_segments(shape) -> tuple:
    """A shape's edges and its naked edges, each as (N, 2, 3) segments."""
    from ..core import geometry as _g
    from ..core.tessellate import _edge_polyline, default_deflection
    try:
        edges = _g.edges_of(shape)
        naked = _g.naked_edges(shape)
        deflection = default_deflection(shape) if edges else 0.0
    except Exception:                                      # noqa: BLE001
        edges, naked, deflection = [], [], 0.0

    def segments(found):
        out = []
        for edge in found:
            pts = _edge_polyline(edge, deflection)
            if pts is not None and len(pts) > 1:
                out.append(np.stack([pts[:-1], pts[1:]], axis=1))
        return (np.concatenate(out) if out else np.zeros((0, 2, 3)))

    return segments(edges), segments(naked)


def rebased(pts, anchor):
    """Points minus the anchor, subtracted in float64, cast to float32."""
    if anchor is None:
        return np.ascontiguousarray(pts, np.float32)
    return (np.asarray(pts, np.float64) - anchor).astype(np.float32)


# Lit to show which object a click takes, not parts the click asks for: the
# click itself goes the usual way, the object chooser included.
HINT_KINDS = ("object", "side")


def part_outline(mesh, kind: str, index: int) -> tuple:
    """(triangle corners, outline segments) of a face or an edge, in the
    mesh's own coordinates. A face's outline is the triangle sides that
    only one of its triangles has."""
    if kind == "object":
        return mesh.local[mesh.triangles.ravel()], mesh.local_edges
    if kind == "vertex":
        return np.zeros((0, 3)), np.zeros((0, 2, 3))
    if kind in ("edge", "side"):
        return (np.zeros((0, 3)),
                mesh.local_edges[np.asarray(mesh.edge_of_segment) == index])
    tris = mesh.triangles[np.asarray(mesh.face_of_triangle) == index]
    if not len(tris):
        return np.zeros((0, 3)), np.zeros((0, 2, 3))
    sides = np.sort(tris[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    sides, times = np.unique(sides, axis=0, return_counts=True)
    return mesh.local[tris.ravel()], mesh.local[sides[times == 1]]


def uploadable(mesh, local, anchor):
    """Some of a mesh's own coordinates, ready for its buffers: a far
    mesh's offsets go as they are, a near one's are rebased like the rest."""
    if mesh.far:
        return np.ascontiguousarray(local, np.float32)
    return rebased(local, anchor)


# The display modes that close a cut solid with a cap. Wireframe has no
# faces to close.
CAP_MODES = ("shaded", "zebra", "curvature", "draft", "rendered", "plaster",
             "plastercolor", "ghosted")
# Soft light on a light ground: plaster in white, and in the objects' own
# colours.
PLASTER_MODES = ("plaster", "plastercolor")


class DrawTarget(NamedTuple):
    """The picture the model is being drawn into, which is the pane unless
    it is a detail (#94): on a sheet, or rasterised for a PDF.

    `width` and `height` are in the pixels a line's width is given in, and
    `ratio` is how many of the picture's own pixels make one of those. A
    detail says how many of those pixels a millimetre of the sheet takes,
    `px_per_mm`, and one with a scale (a parallel view) its `scale_denom`,
    how many model units a millimetre of the sheet holds. `view` is the
    detail's id, which is what a clipping plane knows it by
    (core/clipping.py)."""
    width: float
    height: float
    ratio: float
    scale_denom: float | None = None
    px_per_mm: float | None = None
    view: str | None = None


class _CapQuad:
    """The sheet a section cap is laid on: two triangles in the plane's
    (u, v), remade only when the extent it has to reach changes."""

    def __init__(self):
        self._extent = None
        self.vao = vao_guard.gen(GL)
        GL.glBindVertexArray(self.vao)
        self.vbo = GL.glGenBuffers(1)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.vbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, 6 * 2 * 4, None,
                        GL.GL_DYNAMIC_DRAW)
        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(0, 2, GL.GL_FLOAT, False, 0,
                                 ctypes.c_void_p(0))
        GL.glBindVertexArray(0)

    def draw(self, extent: float):
        GL.glBindVertexArray(self.vao)
        if extent != self._extent:
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.vbo)
            GL.glBufferData(GL.GL_ARRAY_BUFFER, _caps.cap_quad(extent),
                            GL.GL_DYNAMIC_DRAW)
            self._extent = extent
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, 6)


def anchored(matrix, anchor):
    """The matrix with the anchor's translation folded in, as float32."""
    if anchor is None:
        return np.asarray(matrix, np.float32)
    m = np.array(matrix, np.float64)
    m[:, 3] += m[:, :3] @ anchor
    return m.astype(np.float32)


def clip_plane_frames(objects, view: str | None = None):
    """Where each clipping plane sits and which way it faces.

    One `(origin, normal, cuts)` per clipping plane, the origin at the
    middle of its rectangle and the normal pointing at the half of the model
    it takes away. Paused planes come back too, marked paused: pausing one is
    what you do while you are still deciding which way round it goes, so that
    is the moment you most want to see the answer. Asked about one `view`,
    a plane switched off in it comes back the way a paused one does
    (core/clipping.py).

    A plane the geometry cannot be read from is skipped rather than guessed
    at. This runs inside the paint.
    """
    return [(o, n, _clipping.cuts(setting, view))
            for setting, o, n in _plane_frames(objects)]


def _plane_frames(objects) -> list:
    """`(clip_plane setting, origin, normal)` for each cut the clipping
    planes make: one a plane, two for one with a thickness."""
    return [(setting, *side) for setting, o, n in _plane_middles(objects)
            for side in _clipping.sides(setting, o, n)]


def _sided(middles) -> list:
    """`(plane, origin, normal, shown)` for each cut, from the same for
    each plane's middle."""
    return [(p, *side, seen) for p, o, n, seen in middles
            for side in _clipping.sides(p.clip_plane, o, n)]


def _moved_frame(o, n, matrix):
    """A plane's origin and normal where a live drag's 4x4 shows it."""
    m = np.asarray(matrix, float)
    linear = m[:3, :3]
    origin = linear @ np.asarray(o, float) + m[:3, 3]
    try:
        normal = np.linalg.inv(linear).T @ np.asarray(n, float)
    except np.linalg.LinAlgError:
        return tuple(o), tuple(n)
    normal /= np.linalg.norm(normal) or 1.0
    return tuple(origin), tuple(normal)


def _plane_middles(objects) -> list:
    """`(clip_plane setting, origin, normal)` for each clipping plane whose
    geometry can be read, on the plane itself: the part of a frame that
    costs a trip into OpenCASCADE, and is the same whichever view asks."""
    frames = []
    for obj in objects:
        at = _clipping.plane_of(obj) if obj.clip_plane else None
        if at is not None:
            frames.append((obj.clip_plane, *at))
    return frames


# The longest side a picture is uploaded at. An orthophoto of 16384 pixels
# a side is most of a gigabyte as RGBA, more than Qt will decode (its
# 256 MB allocation limit) and than a texture needs to look sharp.
MAX_PICTURE_SIDE = 8192


_DIGESTS: dict = {}


def _image_digest(image_data) -> bytes:
    """The picture's hash, worked out once per bytes object: hashing a
    30 MB orthophoto on every frame of every pane made hovering crawl.
    The entry holds the bytes, so their id cannot be reused meanwhile."""
    entry = _DIGESTS.get(id(image_data))
    if entry is not None and entry[0] is image_data:
        return entry[1]
    import hashlib
    digest = hashlib.sha256(bytes(image_data)).digest()
    if len(_DIGESTS) >= 64:
        _DIGESTS.clear()
    _DIGESTS[id(image_data)] = (image_data, digest)
    return digest


def _read_texture_image(path: str, image_data: bytes | None,
                        gl_limit: int = MAX_PICTURE_SIDE):
    """The picture's image, decoded at most `MAX_PICTURE_SIDE` (or the
    GPU's own limit) on its longer side; a null QImage if unreadable."""
    from PySide6.QtCore import QBuffer, QByteArray, QSize, Qt
    from PySide6.QtGui import QImageReader
    buffer = None
    if image_data is None:
        reader = QImageReader(path)
    else:
        buffer = QBuffer()
        buffer.setData(QByteArray(image_data))
        reader = QImageReader(buffer)
    reader.setAutoTransform(True)
    limit = min(MAX_PICTURE_SIDE, gl_limit or MAX_PICTURE_SIDE)
    size = reader.size()
    if size.isValid() and max(size.width(), size.height()) > limit:
        reader.setScaledSize(size.scaled(QSize(limit, limit),
                                         Qt.AspectRatioMode.KeepAspectRatio))
    img = reader.read()
    del buffer
    return img


def clip_equation(origin, normal):
    """The plane as the vec4 the shader dots with each vertex.

    It keeps what comes out positive, and the half behind the normal is the
    half that comes out positive, so the normal is the direction things
    disappear in. The direction indicator points the opposite way, toward
    the visible half, matching Rhino's clipping plane convention.
    """
    n = np.asarray(normal, float)
    o = np.asarray(origin, float)
    # float64: rounded here, a plane at survey coordinates cut centimetres
    # off before it was ever re-expressed around an anchor
    return np.array([-n[0], -n[1], -n[2], float(np.dot(n, o))])


def _sight_lines(camera, points):
    """The way the eye looks at each point, unit length (N, 3).

    A parallel view looks along its own direction wherever the point is; a
    perspective one looks from its eye, so a plane off to one side is seen
    at a slant even when the view is square to it.
    """
    pts = np.asarray(points, float).reshape(-1, 3)
    eye = np.asarray(camera.position, float)
    if camera.projection == "parallel":
        d = np.broadcast_to(np.asarray(camera.target, float) - eye, pts.shape)
    else:
        d = pts - eye
    return d / np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-12)


def _clip_arrow_slants(frames, camera):
    """For each plane, its arrow (toward the visible half), how far that
    arrow leans off the line of sight (the sine, 0 head on, 1 across the
    glass), and whether it runs away from the eye."""
    if not frames:
        return np.zeros((0, 3)), np.zeros(0), np.zeros(0, bool)
    arrows = -np.array([f[1] for f in frames], float)
    arrows /= np.maximum(np.linalg.norm(arrows, axis=1, keepdims=True), 1e-12)
    sight = _sight_lines(camera, [f[0] for f in frames])
    slant = np.linalg.norm(np.cross(arrows, sight), axis=1)
    away = np.einsum("ij,ij->i", arrows, sight) > 0
    return arrows, slant, away


def clip_normal_arrows(frames, camera, width, height):
    """The arrows for a set of clipping planes, as (segments, colour) passes.

    Paused planes are one pass and live ones another, paused first, so where
    two planes lie on top of each other the live arrow is the one you see.
    Like the direction arrows, the length is fixed on the glass rather than
    in the model, so a plane far away is still readable and a near one does
    not throw a spike across the whole viewport. An arrow running nearly
    straight at the glass is left out: it would show as a dot, and
    `clip_end_on_marks` says it better.
    """
    right, up = camera.right_up()
    fwd = np.cross(right, up)
    _arrows, slant, _away = _clip_arrow_slants(frames, camera)
    passes = []
    for enabled in (False, True):
        here = [f for f, s in zip(frames, slant)
                if f[2] is enabled and s >= CLIP_ARROW_MIN_SLANT]
        if not here:
            continue
        at = np.array([f[0] for f in here], float)
        dirs = -np.array([f[1] for f in here], float)
        length = cv_marker_size(at, camera, width, height, CLIP_ARROW_PX)
        passes.append((arrow_segments(at, dirs, fwd, right, length),
                       theme.CLIP_NORMAL if enabled
                       else theme.CLIP_NORMAL_PAUSED))
    return passes


def clip_end_on_marks(frames, camera, width, height):
    """What stands in for a clipping plane's arrow when you look along it.

    Head on, the arrow points straight into the glass or straight out of it
    and shows as a dot, so nothing said which half the plane takes away:
    from Top, a plane cutting downward looked the same as one cutting up.
    The mark is the drafting sign for a vector square to the drawing, a ring
    at the plane's middle with a cross in it when the arrow runs away from
    you (the tail of an arrow in flight) and a dot when it comes at you (the
    tip). The arrow points at the half that stays, so a cross says the plane
    takes away what lies between you and it.

    One `(kind, segments, colour)` per plane seen this way, kind "cross" or
    "dot", paused planes first as with the arrows. The ring faces the
    camera and is a fixed size on the glass, like the arrow.
    """
    right, up = camera.right_up()
    _arrows, slant, away = _clip_arrow_slants(frames, camera)
    turn = np.linspace(0.0, 2.0 * np.pi, 33)
    ring = np.stack([np.cos(turn), np.sin(turn)], axis=1)
    ring = np.stack([ring[:-1], ring[1:]], axis=1).reshape(-1, 2)
    corner = np.sqrt(0.5) * 0.62
    cross = np.array([(-1, -1), (1, 1), (-1, 1), (1, -1)], float) * corner
    # A dot drawn in lines: spokes close enough together that at the width
    # the marks are drawn they run into one another and fill.
    spin = np.arange(8) * np.pi / 8
    spoke = np.stack([np.cos(spin), np.sin(spin)], axis=1) * 0.24
    dot = np.stack([-spoke, spoke], axis=1).reshape(-1, 2)
    marks = []
    for enabled in (False, True):
        for f, s, a in zip(frames, slant, away):
            if f[2] is not enabled or s >= CLIP_MARK_SLANT:
                continue
            at = np.asarray(f[0], float)
            r = float(cv_marker_size(at, camera, width, height,
                                     CLIP_MARK_PX)[0])
            flat = np.vstack([ring, cross if a else dot]) * r
            marks.append(("cross" if a else "dot",
                          at + flat[:, :1] * right + flat[:, 1:] * up,
                          theme.CLIP_NORMAL if enabled
                          else theme.CLIP_NORMAL_PAUSED))
    return marks


# How far a marker that can be hidden is pulled toward the camera, as a
# share of its distance (perspective) or of the depth range (parallel).
MARKER_PULL = 0.005
MARKER_PULL_PARALLEL = 0.001


def marker_pull(mvp):
    """`uPullTo` and `uPull` for the marker shader, read off the matrix:
    the eye is the point it sends to w = 0, or in a parallel view there
    is none and the markers are moved forward in depth instead."""
    m = np.asarray(mvp, np.float64)
    eye = np.linalg.svd(m[[0, 1, 3]])[2][-1]
    if abs(eye[3]) > 1e-9 * max(float(np.abs(eye[:3]).max()), 1e-30):
        e = eye[:3] / eye[3]
        return (float(e[0]), float(e[1]), float(e[2]), 1.0), MARKER_PULL
    return (0.0, 0.0, 0.0, 0.0), MARKER_PULL_PARALLEL


def carried(mvp, view, clips, anchor, model):
    """(mvp, view, clips) for an object drawn moved by the 4x4 `model`, as
    a gumball drag shows it before anything is changed: the mesh on the
    card stays as it is and the matrices carry it."""
    full = np.array(model, np.float64)
    if anchor is not None:
        full[:3, 3] += full[:3, :3] @ np.asarray(anchor, np.float64)
    return ((np.asarray(mvp, np.float64) @ full).astype(np.float32),
            (np.asarray(view, np.float64) @ full).astype(np.float32),
            [(np.asarray(c, np.float64) @ full).astype(np.float32)
             for c in clips])


def anchored_clips(clips, anchor):
    """Clip planes re-expressed around the anchor the shader dots with."""
    if anchor is None or not clips:
        return clips
    return [np.array([c[0], c[1], c[2],
                      c[3] + float(np.dot(np.asarray(c[:3], float),
                                          anchor))], np.float32)
            for c in clips]


# A scan point on the card: xyz float32 then rgb uint8 and a pad byte.
CLOUD_STRIDE = 16
# Draw every level of every visible cloud up to this many points; past it
# the finest level goes first, then the middle one. Two million points is
# a frame's worth on the integrated graphics a site laptop has.
POINT_BUDGET = 2_000_000
POINT_SIZE_PX = 2.0
# where a Move or Rotate picked its objects up, while it carries them
CARRIED_ORIGIN_COLOR = (0.55, 0.55, 0.55, 1.0)


def cloud_vertex_data(mesh, anchor) -> np.ndarray:
    """The interleaved bytes a point cloud uploads: (N, 16) uint8 rows of
    rebased float32 xyz, rgb, pad. White where the cloud brought no
    colour, and the draw mixes the object's colour in instead."""
    n = len(mesh.local)
    rows = np.empty((n, CLOUD_STRIDE), np.uint8)
    xyz = np.ascontiguousarray(
        mesh.local if mesh.far else rebased(mesh.vertices, anchor),
        np.float32)
    rows[:, :12] = xyz.view(np.uint8).reshape(n, 12)
    colors = mesh.cloud_colors
    if colors is None:
        rows[:, 12:15] = 255
    else:
        rows[:, 12:15] = colors
    rows[:, 15] = 0
    return rows


def cloud_level_budget(counts: list, budget: int) -> int:
    """The highest LOD level every visible cloud can draw within `budget`
    points: 2 (everything) when the total fits, else 1, else 0.

    `counts` holds each cloud's cumulative per-level counts, or None for a
    cloud with no levels, which draws whole whatever the level.
    """
    def total(level):
        return sum((c[level] if c is not None else c_all)
                   for c, c_all in counts)
    for level in (2, 1):
        if total(level) <= budget:
            return level
    return 0


_deferred_buffer_deletes = {}
_share_groups = {}


def _current_share_group():
    """A stand-in for the current context's share group, the same object
    every time and deleted with the group.

    PySide hands out a fresh wrapper of the group per call, comparing by
    identity, so keyed on those no buffer was ever shared between the
    viewports or freed."""
    context = QOpenGLContext.currentContext()
    if context is None:
        return None
    group = context.shareGroup()
    address = shiboken6.getCppPointer(group)[0]
    token = _share_groups.get(address)
    if token is None:
        token = _share_groups[address] = QObject()
        group.destroyed.connect(lambda *_: _retire_share_group(address))
    return token


def _retire_share_group(address):
    token = _share_groups.pop(address, None)
    if token is not None:
        shiboken6.delete(token)


def _flush_buffer_deletes():
    """Delete retired buffers only in the group that owns their names."""
    if not _deferred_buffer_deletes:
        return
    for group in list(_deferred_buffer_deletes):
        if not shiboken6.isValid(group):
            # Destroying the group already freed its OpenGL resources.
            del _deferred_buffer_deletes[group]
    buffers = _deferred_buffer_deletes.pop(_current_share_group(), [])
    if buffers:
        GL.glDeleteBuffers(len(buffers), buffers)


class _MeshBuffers:
    """One mesh's vertex data on the GPU, shared by every viewport.

    Uploaded once and handed out through ui.gpu_share. Buffers are valid in
    every context of a share group, which is what AA_ShareOpenGLContexts
    arranges; the vertex arrays that point at them are not shareable and
    live in _GpuObject, one set per viewport.
    """

    def __init__(self, mesh, dash=None):
        self._share_group = _current_share_group()
        self.light = None                # a batch's mesh without its arrays
        self.tri_vbo = self.tri_ebo = self.tri_count = 0
        self.line_vbo = self.line_count = 0
        self.thick_vbo = self.thick_ebo = self.thick_count = 0
        self.iso_vbo = self.iso_count = 0
        self.iso_thick_vbo = self.iso_thick_ebo = self.iso_thick_count = 0
        self.cloud_vbo = self.cloud_count = 0
        self.cloud_levels = None         # cumulative counts per LOD level
        self.cloud_colored = False       # points brought their own colour
        self.nbytes = 0                  # what this mesh costs on the GPU
        self._buffers = []
        # Everything below goes up relative to this, and the draw folds
        # it back into the matrix; see mesh_anchor above.
        self.anchor = mesh_anchor(mesh)
        if mesh.is_cloud:
            self.cloud_vbo = self._upload(GL.GL_ARRAY_BUFFER,
                                          cloud_vertex_data(mesh, self.anchor))
            self.cloud_count = len(mesh.local)
            self.cloud_levels = mesh.cloud_levels
            self.cloud_colored = mesh.cloud_colors is not None
        if mesh.has_faces:
            curv = mesh.curvature
            if len(curv) != len(mesh.local):
                curv = np.zeros(len(mesh.local), np.float32)
            # A far mesh's offsets are already what the card wants, so
            # they go up as they are: no float64 copy of a survey made
            # just to subtract from it again.
            inter = np.hstack([mesh.local if mesh.far
                               else rebased(mesh.vertices, self.anchor),
                               np.asarray(mesh.normals, np.float32),
                               np.asarray(curv, np.float32)[:, None]])
            self.tri_vbo = self._upload(GL.GL_ARRAY_BUFFER, inter)
            idx = mesh.triangles.astype(np.uint32)
            self.tri_ebo = self._upload(GL.GL_ELEMENT_ARRAY_BUFFER, idx)
            self.tri_count = idx.size
        edge_segments = mesh.local_edges
        if dash and dash[0]:                          # (pattern, scale)
            edge_segments = _dashed_edge_segments(mesh, dash[0], dash[1])
        else:
            edge_segments = mesh.drawn_edges()
        if len(edge_segments):
            rel = (np.ascontiguousarray(edge_segments, np.float32)
                   if mesh.far else rebased(edge_segments, self.anchor))
            self.line_vbo = self._upload(GL.GL_ARRAY_BUFFER,
                                         rel.reshape(-1, 3))
            self.line_count = rel.size // 3
            flat, idx = _thick_arrays(rel)
            self.thick_vbo = self._upload(GL.GL_ARRAY_BUFFER, flat)
            self.thick_ebo = self._upload(GL.GL_ELEMENT_ARRAY_BUFFER, idx)
            self.thick_count = len(idx)
        if len(mesh.local_isos):
            pts = (np.ascontiguousarray(mesh.local_isos, np.float32)
                   if mesh.far
                   else rebased(mesh.local_isos, self.anchor)).reshape(-1, 3)
            self.iso_vbo = self._upload(GL.GL_ARRAY_BUFFER, pts)
            self.iso_count = len(pts)
            flat, idx = _thick_arrays(pts.reshape(-1, 2, 3))
            self.iso_thick_vbo = self._upload(GL.GL_ARRAY_BUFFER, flat)
            self.iso_thick_ebo = self._upload(GL.GL_ELEMENT_ARRAY_BUFFER, idx)
            self.iso_thick_count = len(idx)

    def _upload(self, target, data) -> int:
        # An index buffer binds into whatever vertex array is bound: left
        # bound by the grid's last draw, the Y axis took a batch's indices,
        # and drew from address 0 once that batch was retired.
        GL.glBindVertexArray(0)
        buf = GL.glGenBuffers(1)
        self._buffers.append(buf)
        self.nbytes += data.nbytes
        GL.glBindBuffer(target, buf)
        GL.glBufferData(target, data.nbytes, data, GL.GL_STATIC_DRAW)
        return buf

    def release(self):
        if self._buffers:
            if self._share_group == _current_share_group():
                GL.glDeleteBuffers(len(self._buffers), self._buffers)
            elif shiboken6.isValid(self._share_group):
                # A context-destruction callback may run while another
                # group's context is current. The same numeric ids there
                # name different buffers; wait for the owner to draw again.
                _deferred_buffer_deletes.setdefault(
                    self._share_group, []).extend(self._buffers)
        self._buffers = []
        self.nbytes = 0


def _xyz(anchor):
    """An anchor as plain floats, for comparing anchors without numpy."""
    return None if anchor is None else tuple(np.asarray(anchor, float).tolist())


def _batchable(mesh, dash_key) -> bool:
    """What `_GpuObject.plain` will say of this mesh, asked of the mesh."""
    return (not (mesh.is_cloud and len(mesh.local))
            and dash_key == "Continuous"
            and not len(mesh.local_points)
            and len(mesh.triangles) <= BATCH_MAX_TRIANGLES)


class _GpuObject:
    """One viewport's vertex arrays over the shared buffers for a mesh.

    Made `lazy`, an object that can go in a batch holds only what batching
    asks of it, and uploads on the first draw of its own. Most of a drawing
    of many small curves is only ever drawn in batches, and its buffers and
    arrays, one set per object and viewport, were most of opening it.
    """

    _BUILT_LATER = frozenset({"buffers", "tri_vao", "line_vao", "line_count",
                              "thick_vao", "thick_count", "iso_vao",
                              "iso_count", "iso_thick_vao",
                              "iso_thick_count", "cloud_vao"})

    def __init__(self, mesh, dash=None, dash_key=None, share_id=None,
                 lazy=False):
        # The mesh's own serial, not id(mesh): the question "are these
        # buffers still current?" is asked after the mesh they came from may
        # have been freed, and an address gets recycled. See DisplayMesh.uid.
        self.mesh_key = mesh.uid
        # Where a run may be cut: the serial of the mesh's data, which a
        # move keeps, so a moved run is cut where it was and its batches
        # can be carried over rather than built again (see _moved_batch).
        self.cut_key = getattr(mesh, "data_uid", 0) or mesh.uid
        self.dash_key = dash_key                  # linetype identity for cache
        # Sharing is a property of a context group, not of the whole process.
        # An embedded host or a recreated window can have a separate group.
        # Reusing another group's buffer ids can crash a native GL driver.
        if share_id is None:
            # a shifted far mesh uploads the very offsets its source did
            data_uid = getattr(mesh, "data_uid", 0)
            share_id = (data_uid if data_uid and getattr(mesh, "far", False)
                        else mesh.uid)
        self._share_key = (_current_share_group(), share_id, dash_key)
        self._unbuilt = None
        if lazy:
            self._unbuilt = (mesh, dash)
            self.plain = True
            self.tri_count = int(mesh.triangles.size)
            self.cloud_count = 0
            self.cloud_levels = None
            self.cloud_colored = False
            self.anchor = mesh_anchor(mesh)
            self.anchor_xyz = _xyz(self.anchor)
            return
        self._build(mesh, dash)

    @classmethod
    def lazy_for(cls, mesh, dash_key, group, said=None):
        """What `_GpuObject(mesh, lazy=True)` makes in the share group
        `group`, worked out once a mesh for all the viewports: letting go
        of a floor plan made sixteen thousand of them in each. `said` is
        that, once it is known, as the mesh keeps it."""
        if said is None:
            said = dict(cls(mesh, dash_key=dash_key, lazy=True).__dict__)
            del said["_unbuilt"]        # it holds the mesh
            said["_share_key"] = said["_share_key"][1]
            mesh.__dict__["_lazy_gpu"] = said
        out = object.__new__(cls)
        out.__dict__.update(said)
        out._unbuilt = (mesh, None)
        out._share_key = (group, said["_share_key"], dash_key)
        return out

    def __getattr__(self, name):
        # Reached only for what is not there yet: a lazy object's buffers.
        if (name in _GpuObject._BUILT_LATER
                and self.__dict__.get("_unbuilt") is not None):
            mesh, dash = self._unbuilt
            self._unbuilt = None
            # Built in the middle of a draw, so whatever array is bound
            # there must neither take this one's bindings nor lose its own.
            vao = int(GL.glGetIntegerv(GL.GL_VERTEX_ARRAY_BINDING))
            vbo = int(GL.glGetIntegerv(GL.GL_ARRAY_BUFFER_BINDING))
            GL.glBindVertexArray(0)
            try:
                self._build(mesh, dash)
            finally:
                GL.glBindVertexArray(vao)
                GL.glBindBuffer(GL.GL_ARRAY_BUFFER, vbo)
            return getattr(self, name)
        raise AttributeError(name)

    def moved(self, move) -> "_GpuObject":
        """The same buffers drawn `move` further on: one more claim on them
        and arrays of its own, nothing uploaded."""
        out = object.__new__(_GpuObject)
        out.__dict__.update(self.__dict__)
        out.buffers = gpu_share.acquire(self._share_key, None)
        base = (np.zeros(3) if self.anchor is None
                else np.asarray(self.anchor, float))
        out.anchor = base + np.asarray(move, float)
        out.anchor_xyz = _xyz(out.anchor)
        out._arrays(out.buffers)
        return out

    def _build(self, mesh, dash):
        dash_key = self.dash_key
        self.buffers = gpu_share.acquire(
            self._share_key, lambda: _MeshBuffers(mesh, dash))
        buf = self.buffers
        # Can go in a _Batch, as far as the mesh goes: see _batched.
        self.plain = (not buf.cloud_count
                      and dash_key == "Continuous"
                      and not len(mesh.local_points)
                      and len(mesh.triangles) <= BATCH_MAX_TRIANGLES)
        self.cloud_levels = buf.cloud_levels
        self.cloud_colored = buf.cloud_colored
        # The drawer folds this back in. A far mesh's own origin, not the
        # buffers': shared buffers may have been uploaded for a copy of it
        # standing elsewhere.
        self.anchor = (mesh_anchor(mesh) if getattr(mesh, "far", False)
                       else buf.anchor)
        # the same as plain floats, for comparing anchors without numpy
        self.anchor_xyz = _xyz(self.anchor)
        self._arrays(buf)

    def _arrays(self, buf):
        """This viewport's vertex arrays over the shared buffers."""
        self.tri_vao = self.tri_count = 0
        self.line_vao = self.line_count = 0
        self.thick_vao = self.thick_count = 0
        self.iso_vao = self.iso_count = 0
        self.iso_thick_vao = self.iso_thick_count = 0
        self.cloud_vao = self.cloud_count = 0
        self._vao_ctx = vao_guard.context_key()
        if buf.cloud_count:
            self.cloud_vao = self._cloud_vertex_array(buf.cloud_vbo)
            self.cloud_count = buf.cloud_count
        if buf.tri_count:
            self.tri_vao = self._vertex_array(buf.tri_vbo, _WIDE_ATTRS,
                                              ebo=buf.tri_ebo)
            self.tri_count = buf.tri_count
        if buf.line_count:
            self.line_vao = self._vertex_array(buf.line_vbo, _POINT_ATTRS)
            self.line_count = buf.line_count
            self.thick_vao = self._vertex_array(buf.thick_vbo, _WIDE_ATTRS,
                                                ebo=buf.thick_ebo)
            self.thick_count = buf.thick_count
        if buf.iso_count:
            self.iso_vao = self._vertex_array(buf.iso_vbo, _POINT_ATTRS)
            self.iso_count = buf.iso_count
            self.iso_thick_vao = self._vertex_array(
                buf.iso_thick_vbo, _WIDE_ATTRS, ebo=buf.iso_thick_ebo)
            self.iso_thick_count = buf.iso_thick_count
        GL.glBindVertexArray(0)

    @staticmethod
    def _vertex_array(vbo, attrs, ebo=0) -> int:
        """A vertex array of this viewport's own over shared buffers.

        The array records the bindings, not the data, so every viewport
        needs one even though they all point at the same vertices.
        """
        vao = vao_guard.gen(GL)
        GL.glBindVertexArray(vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, vbo)
        for loc, size, stride, offset in attrs:
            GL.glEnableVertexAttribArray(loc)
            GL.glVertexAttribPointer(loc, size, GL.GL_FLOAT, False, stride,
                                     ctypes.c_void_p(offset))
        if ebo:
            GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, ebo)
        return vao

    @staticmethod
    def _cloud_vertex_array(vbo) -> int:
        """Position as floats, colour as bytes: 16 bytes a point, so a
        million points is 16 MB on the card rather than 24."""
        vao = vao_guard.gen(GL)
        GL.glBindVertexArray(vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, vbo)
        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(0, 3, GL.GL_FLOAT, False, CLOUD_STRIDE,
                                 ctypes.c_void_p(0))
        GL.glEnableVertexAttribArray(1)
        GL.glVertexAttribPointer(1, 3, GL.GL_UNSIGNED_BYTE, True,
                                 CLOUD_STRIDE, ctypes.c_void_p(12))
        return vao

    def release(self):
        if self.__dict__.get("_unbuilt") is not None:
            self._unbuilt = None             # nothing made, nothing claimed
            return
        for vao in (self.tri_vao, self.line_vao, self.iso_vao,
                    getattr(self, "thick_vao", 0),
                    getattr(self, "iso_thick_vao", 0),
                    getattr(self, "cloud_vao", 0)):
            vao_guard.delete(GL, vao, getattr(self, "_vao_ctx", 0))
        self.forget()

    def forget(self):
        """Give up the arrays without deleting them, as after a lost context.

        The names died with the context that made them and mean nothing in
        the new one. The claim on the shared buffers is a different matter:
        those live in the share group, and the mesh stays resident until the
        last viewport drawing it lets go.
        """
        if self.__dict__.get("_unbuilt") is not None:
            self._unbuilt = None
            return
        self.tri_vao = self.line_vao = self.iso_vao = self.thick_vao = 0
        self.iso_thick_vao = self.cloud_vao = 0
        gpu_share.release(self._share_key)


def _selection_signature(selection) -> tuple:
    """What is selected, objects and parts, as something to compare."""
    try:
        ids = tuple(sorted(o.id for o in selection.objects()))
    except Exception:                                           # noqa: BLE001
        ids = ()
    return ids, tuple(sorted(map(repr, getattr(selection, "subobjects", ()))))


_HOME = (0.0, 0.0, 0.0)


def _run_anchor(run):
    """What a run's batch is drawn from: its first anchor, or home; None
    when all of it is near home, in coordinates as they are."""
    first = run[0][1].anchor
    if first is None and any(gpu.anchor_xyz is not None for _o, gpu in run):
        return np.zeros(3)
    return first


def _shares_anchor(run, gpu) -> bool:
    """Whether `gpu` can join `run`'s batch: anchored near enough the run's
    first anchor to be drawn from it, near home being anchored there. A plan
    reaching from near home to far runs on across, or it fell into hundreds
    of short runs."""
    if not run:
        return True
    first = run[0][1].anchor_xyz
    here = gpu.anchor_xyz
    if first is None and here is None:
        return True
    first, here = first or _HOME, here or _HOME
    return (abs(here[0] - first[0]) <= BATCH_SPAN
            and abs(here[1] - first[1]) <= BATCH_SPAN
            and abs(here[2] - first[2]) <= BATCH_SPAN)


_plan_serials = itertools.count(1)


def _moved_run(meshes):
    """(the serials these meshes were moved from, the vector they all went
    by), or None when they did not all go together."""
    source, move = [], None
    for mesh in meshes:
        came = mesh.__dict__.get("moved_from")
        if came is None or (move is not None and came[1] != move):
            return None
        move = came[1]
        source.append(came[0])
    return tuple(source), move


class _Batch:
    """A run of objects that look alike, on the GPU as one mesh.

    Drawing an object costs Python far more than it costs the card: a few
    thousand small objects spend two thirds of a frame just asking for
    themselves to be drawn. A batch asks once. `look` is what the run looks
    like in the draw under way, and is set again for every draw.

    It stands in for an object in the draw list, so `_cull` can judge it by
    the same two attributes.
    """

    mesh_ready = True
    kind = None             # "hatch" for a run of hatches
    picked = False          # a run of picked objects, drawn gold
    id = None               # a carried run's first object (see _dress)

    def __init__(self, meshes, key, origin=None):
        self.key = key
        # another pane may have put the same run on the card already
        up = gpu_share.held((_current_share_group(), key, None))
        if up is not None and up.light is not None:
            mesh = up.light
        else:
            mesh = merged(meshes, origin)
        self.gpu = _GpuObject(mesh, share_id=key)
        # Once it is on the card only its box is asked for, by `_cull`,
        # so the merged arrays go: kept, every small object in the file
        # would be held twice over.
        self.mesh = _Box(mesh.bounds())
        self.gpu.buffers.light = mesh.emptied()
        self.look = None
        self.last_draw = 0

    @classmethod
    def moved(cls, source, key, move) -> "_Batch":
        """`source`'s run moved by `move`, as a batch over its buffers."""
        out = object.__new__(cls)
        out.key = key
        out.gpu = source.gpu.moved(move)
        lo, hi = source.mesh.bounds()
        out.mesh = _Box((np.asarray(lo) + move, np.asarray(hi) + move))
        out.look = None
        out.last_draw = 0
        return out


class _Box:
    """A mesh's bounds and nothing else, for a batch that let its mesh go."""

    __slots__ = ("_bounds",)

    def __init__(self, bounds):
        self._bounds = bounds

    def bounds(self):
        return self._bounds


class _LineBatch:
    """Dynamic line VAO for grid / previews."""

    def __init__(self, points: np.ndarray, dynamic: bool = False):
        self.count = len(points)
        self._ctx = vao_guard.context_key()
        self.vao = vao_guard.gen(GL)
        GL.glBindVertexArray(self.vao)
        self.vbo = GL.glGenBuffers(1)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.vbo)
        usage = GL.GL_DYNAMIC_DRAW if dynamic else GL.GL_STATIC_DRAW
        data = points.astype(np.float32)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, max(data.nbytes, 12), data, usage)
        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(0, 3, GL.GL_FLOAT, False, 0,
                                 ctypes.c_void_p(0))
        GL.glBindVertexArray(0)
        self._points = data
        self._wide = None               # the same segments as quads
        self._wide_stale = True

    def update(self, points: np.ndarray):
        data = points.astype(np.float32)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.vbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, max(data.nbytes, 12), data,
                        GL.GL_DYNAMIC_DRAW)
        self.count = len(data)
        self._points = data
        self._wide_stale = True

    def wide(self) -> "_ThickBatch":
        """The points as segment quads for the smooth line shader, made
        only when asked: the preview batch also carries triangles."""
        if self._wide is None:
            self._wide = _ThickBatch()
        if self._wide_stale:
            self._wide.update(self._points[:self.count // 2 * 2]
                              .reshape(-1, 2, 3))
            self._wide_stale = False
        return self._wide

    def release(self):
        vao_guard.delete(GL, self.vao, self._ctx)
        GL.glDeleteBuffers(1, [self.vbo])
        if self._wide is not None:
            self._wide.release()


class _ThickBatch:
    """Dynamic screen-space wide lines, for the picked-edge highlight.

    glLineWidth is capped at 1 on plenty of drivers, so a highlight that
    asks it for pixels is a hairline exactly where it most needs to be
    seen. This is the quad shader the object edges already fall back to,
    fed fresh segments instead of a mesh's static buffer.
    """

    def __init__(self):
        self.count = 0
        self._ctx = vao_guard.context_key()
        self.vao = vao_guard.gen(GL)
        GL.glBindVertexArray(self.vao)
        self.vbo = GL.glGenBuffers(1)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.vbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, 28, None, GL.GL_DYNAMIC_DRAW)
        for loc, size, stride, off in _WIDE_ATTRS:
            GL.glEnableVertexAttribArray(loc)
            GL.glVertexAttribPointer(loc, size, GL.GL_FLOAT, False, stride,
                                     ctypes.c_void_p(off))
        self.ebo = GL.glGenBuffers(1)   # binds into the VAO's state
        GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, self.ebo)
        GL.glBufferData(GL.GL_ELEMENT_ARRAY_BUFFER, 4, None,
                        GL.GL_DYNAMIC_DRAW)
        GL.glBindVertexArray(0)

    def update(self, segments):
        """(K, 2, 3) float32 world segments, quadded for the shader."""
        flat, idx = _thick_arrays(segments)
        GL.glBindVertexArray(self.vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.vbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, max(flat.nbytes, 28), flat,
                        GL.GL_DYNAMIC_DRAW)
        GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, self.ebo)
        GL.glBufferData(GL.GL_ELEMENT_ARRAY_BUFFER, max(idx.nbytes, 4),
                        idx, GL.GL_DYNAMIC_DRAW)
        GL.glBindVertexArray(0)
        self.count = len(idx)

    def release(self):
        vao_guard.delete(GL, self.vao, self._ctx)
        GL.glDeleteBuffers(2, [self.vbo, self.ebo])


class Viewport(QOpenGLWidget):
    objectClicked = Signal(str, object)     # object id, modifiers
    deleteChosen = Signal(str)              # Delete on an object chooser row
    # Delete on a part chooser row: (obj_id, kind, index), or an object id
    # meaning that one object and not its group
    deletePartChosen = Signal(object)
    emptyClicked = Signal(object)           # modifiers
    boxSelected = Signal(list, object)      # picked ids, modifiers
    alignRequested = Signal(str)            # an align bar button: how
    pointPicked = Signal(object)            # (x, y, z) in point-input mode
    mouseWorldMoved = Signal(object)        # (x, y, z) while in point-input mode
    cvEditBegan = Signal()                  # control-point drag started
    escapePressed = Signal()
    tabPressed = Signal()                   # Tab while a point is wanted
    enterShortcut = Signal()                # right-click without dragging
    popupRequested = Signal()               # middle-click without dragging
    chordActivated = Signal(str)            # a bound mouse chord: command
    displayModeChanged = Signal()           # shaded/rendered/... changed
    viewChanged = Signal(str)               # named view set (top/perspective/…)
    cameraMoved = Signal()                  # the camera is somewhere new
    layoutSelectionChanged = Signal()       # sheet items picked or dropped
    textEditRequested = Signal(str)          # editable model text, by id
    paperTextEditRequested = Signal(str)     # editable paper note, by id

    # Ortho and the grid belong to the drawing like the object snaps do, so
    # they live on the shared SnapIndex and every pane sees one switch.
    @property
    def ortho(self):
        return self.snaps.ortho

    @ortho.setter
    def ortho(self, on):
        self.snaps.ortho = bool(on)

    @property
    def grid_snap(self):
        return self.snaps.grid_snap

    @grid_snap.setter
    def grid_snap(self, on):
        self.snaps.grid_snap = bool(on)

    @property
    def grid_snap_step(self):
        return self.snaps.grid_snap_step

    @grid_snap_step.setter
    def grid_snap_step(self, step):
        self.snaps.grid_snap_step = float(step)

    def __init__(self, scene, selection, config=None, parent=None):
        super().__init__(parent)
        # Four samples a pixel: lines smooth their own edges, but a fill's
        # edge, a quarter disc of a level mark or a hatch along a slanted
        # wall, came out in steps without them.
        fmt = self.format()
        fmt.setSamples(4)
        self.setFormat(fmt)
        self.scene = scene
        self.selection = selection
        self.config = config
        self.camera = Camera()
        # The configured default, not a hardcoded one: a wireframe person
        # should not have to say so again every launch (GitHub #5). A value
        # the config carries but no mode matches means shaded, not a crash.
        mode = (config.get("display", "default_mode", default="shaded")
                if config else "shaded")
        self.display_mode = mode if mode in self.DISPLAY_MODES else "shaded"
        # Isocurves and surface edges: None follows the mode, True/False is
        # the user overruling it. Kept as an override rather than a plain
        # bool so that switching mode still moves the default under someone
        # who never expressed a preference. See `shows_isocurves`.
        self._iso_override = None
        self._edge_override = None
        self._view_name = "perspective"     # last-picked named view (for HUD)
        self.grid_visible = True
        self.grid_axes_visible = True       # the grid's red and green lines
        self.world_axes_visible = True      # the axis icon in the corner
        from ..core.view_settings import Background
        self.background = Background()
        self.point_mode = False             # command wants a point click
        self.command_active = False         # a command runs, whatever it asks
        self.showing_for_pick = False       # lit only to be seen, not held
        from ..core.cplane import CPlane
        self.cplane = CPlane()
        self._own_cplane = False            # until `cplane` says otherwise
        from .layout_view import LayoutView
        self.space = "model"                # "model" | layout id
        self._target: DrawTarget | None = None   # a detail being drawn
        # Which pane this is, to a clipping plane switched off in some
        # views (core/clipping.py). Named for the view the pane was made
        # for, and kept when it is turned to another: the window names
        # its Top, Front and Right panes, and the first pane is this.
        self.view_key = "perspective"
        self.section: str | None = None     # the section whose view this is
        self._section_from = None           # the view to go back to from it
        self._section_at = None             # (middle, normal) last faced
        self._section_plane = None          # the CPlane it gave this pane
        self.layout_view = LayoutView(self)
        from .gumball import Gumball
        self.gumball = Gumball(self)
        from PySide6.QtWidgets import QLabel
        self._gumball_readout = QLabel(self)
        self._gumball_readout.setStyleSheet(
            "QLabel { background: rgba(20,21,24,225); color: #e6d896;"
            " border: 1px solid #4a4b52; border-radius: 4px;"
            " padding: 2px 7px; font-family: monospace; }")
        self._gumball_readout.setVisible(False)
        self._gumball_readout.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._draw_readout = QLabel(self)   # length of the rubber-band leg
        self._draw_readout.setStyleSheet(
            "QLabel { background: rgba(20,21,24,225); color: #e6d896;"
            " border: 1px solid #4a4b52; border-radius: 4px;"
            " padding: 2px 7px; font-family: monospace; }")
        self._draw_readout.setVisible(False)
        self._draw_readout.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._draw_span = None              # (from, to) of the open leg
        self._draw_frame = None             # (sides, corner) when it is a box
        self._draw_text = None              # the command's own readout text
        self._choice_hover = None           # row the object chooser is on
        # While a prompt asks for a face or an edge: what a click at a
        # pixel would take, as ((object id, kind, index), the point of it
        # that counts or None), or None.
        self._part_finder = None
        self.object_filter = None   # id -> bool, while a command picks
        self._part_chord = False            # Ctrl and Shift are held
        self._hand = None                   # drags parts on their joints
        self._hand_down = False
        self._hand_text = None              # (text, x, y) beside the cursor
        self._joint_kept = None             # (key, what is lit of a joint)
        self._part_hover = None             # what it found under the cursor
        self._choice_part = None            # the part an open list points at
        self._part_dot = None               # and the point of it that counts
        self._part_mesh = None              # the mesh that index counts in
        self._part_drawn = None             # (mesh, part, its outline)
        self._seams_kept: dict[str, tuple] = {}
        self._part_ms = 0.0                 # what finding it last took
        self._part_timer = QTimer(self)
        self._part_timer.setSingleShot(True)
        self._part_timer.timeout.connect(self._aim_at_part)
        self._flashes: dict[str, float] = {}    # object id -> when it lit
        self._chooser = None                # the open chooser, if there is one
        self._hold_mods = None              # modifiers it went down with
        self._hold_timer = QTimer(self)     # how long the button has been still
        self._hold_timer.setSingleShot(True)
        self._hold_timer.setInterval(HOLD_TO_CHOOSE_MS)
        self._hold_timer.timeout.connect(self._offer_the_stack)
        self._readout_wanted = True         # only the pane under the cursor
        # The view/display chips that used to float here have moved to the
        # pane's title bar, where they no longer sit on top of the drawing.
        self.history = None                 # set by the main window
        # callable(obj_id) -> bool, set by the main window: a Ctrl+Shift
        # click handed to a prompt that wants one object of a group
        self.member_pick = None
        from ..core.snaps import SnapIndex
        self.snaps = SnapIndex(scene, config)
        self._snap_warmer = QTimer(self)
        self._snap_warmer.setInterval(0)
        self._input_at = 0.0                # last mouse move or wheel turn
        self._snap_warmer.timeout.connect(self._warm_snaps)
        if hasattr(scene, "add_listener"):
            scene.add_listener(self._start_warming_snaps, kinds=("objects",))
        self._start_warming_snaps()
        self._active_snap = None            # (point, kind) under cursor
        self._guide_rails = []              # (guide, point) the cursor is on
        self.snap_base = None               # reference point for perp snap
        self.point_axis = None              # (base, axis) while axis-locked
        self.point_lift_ok = False          # Ctrl may override point_axis
        self.point_plane = None             # (origin, normal) to pick on
        self.point_true_height = False      # Project leaves the height be
        self.snap_on = None                 # curve the pick lies on
        self.point_frame = False            # the pick drags out a frame
        # The first point of a drawing command lands on the flat face under
        # the cursor, and the face's plane is drawn on until it ends.
        self.face_start = False
        self._face_plane = None             # the face plane under the cursor
        self._face_from = None              # the CPlane it stands in for
        self._face_cplane = None
        self._face_held = None              # (key, frame) last looked up
        self._face_pick = None              # (obj_id, face index) under it
        self._face_shared = None            # (key, answer) last looked up
        self.dir_lock = None                # (base, dir) frozen by Tab/Ctrl
        # which point the lock was taken for. Tab's base *is* that point, but
        # the elevator stands its axis up somewhere else entirely, so the
        # expiry rule cannot read it off `dir_lock`.
        self._lock_owner = None
        self.pending_points = []            # the run being drawn, if any
        self.picked_points = []             # every point picked this command
        # what the running command's points mean: "model" coordinates or
        # "paper" millimetres. Only a sheet can tell the two apart.
        self.point_space = "model"
        self.last_click_px = None           # pixel of the last object click
        self.frame_aspect = None            # cinema frame guide (e.g. 2.39)
        self.comb_enabled: set[str] = set() # curvature combs on curves
        self.draft_angle = 3.0              # draft analysis threshold (deg)
        self.draft_pull = (0.0, 0.0, 1.0)   # draft analysis pull direction
        self.draft_parting = None           # a point on the parting plane
        self._cv_cache: dict = {}
        self._dir_cache: dict = {}          # direction arrows, per mesh uid
        self._tools_cache: dict = {}        # tools along paths, per mesh uid
        self._shown_edges_cache: dict = {}  # ShowEdges segments, per mesh uid
        self.view_history = ViewHistory()   # for undoview / redoview
        self._view_last = self.camera.state()
        self._view_moved_at = 0.0
        self.paint_held = False             # background only, while opening
        self.prepare_held = False           # held, but buffers built meanwhile
        self.frames_drawn = 0
        self._cv_drag = None                # (obj_id, index, plane_pt, normal)
        self._cv_snap = None                # (press, snap points, cv points)
        self._cv_refused = None             # why the dragged point stayed put
        # Where a double-click or Alt+click adds a control point, as
        # (obj_id, Place, name of the snap it keeps to or None): what the cursor is on now, and what the first click was on.
        self._add_point = None
        self._add_point_armed = None
        self._places_cache = {}
        self._frame_anchor = None   # overlays rebase by this; see view_anchor
        self._swipe_press = None            # where an Alt view-swipe started
        self._flight = None                 # (from, to, name, t0, secs)
        self._flight_tick = QTimer(self)
        self._flight_tick.timeout.connect(self.advance_flight)
        self._press_pos = None
        self._box_end = None
        self._box_active = False
        self._gpu: dict[str, _GpuObject] = {}
        self._batches: dict[tuple, _Batch] = {}
        self._batch_draws = 0                  # see _retire_batches
        self._batched_kept = None              # see _batched_for_frame
        self._pick_pool_kept = None            # see _pick_pool
        self._locked_pool_kept = None
        self._batch_plan_kept = None           # see _batch_plan
        self._batch_base_kept = None           # see _batch_base
        self._gold_held = False                # what its gold was drawn for
        self._carried_items = []               # see _draw_carried_origins
        self._plan_moved = None                # see _moved_plan
        self._picked_looks: dict = {}          # see _picked_look
        self._plan_index = {}
        self._grid = None
        self._grid_params = (
            int(config.get("display", "grid_extent", default=100))
            if config else 100,
            int(config.get("display", "grid_major", default=10))
            if config else 10)
        self._cam_bounds_key = None         # see _refresh_camera_bounds
        # heavy shapes tessellate off the UI thread; bbox shown meanwhile
        self._tess_pool = None                     # created on first use
        # id -> (the shape being meshed, its bbox segments)
        self._tess_pending: dict[str, tuple] = {}
        # what the GPU cache was last reconciled against; see _sync_gpu
        self._gpu_synced = None
        self._tess_epoch = 0
        # mesh uid -> centre of its bounds, for the translucency sort
        self._centre_cache: dict[str, np.ndarray] = {}
        self._preview: _LineBatch | None = None
        self._markers: _LineBatch | None = None
        self._markers_key = None
        self._markers_anchor = None
        self._cloud_pick_gl: dict[str, tuple] = {}   # id -> (indices, batch)
        self._preview_data = np.zeros((0, 3))
        self._preview_tangent = False
        self._ghost = None                     # DisplayMesh of pending result
        self._ghost_picture = None             # textured pending picture
        self._origin_ghost = None              # (key, edge segments)
        self._origin_lines = None              # them on the card
        self._origin_lines_stale = True
        self._origin_anchor = None
        self.ghost_on_top = False
        self.ghost_faint = False
        self._inline_text_editor = None
        self._inline_text_id = None
        self._marker_points: list = []
        self._marker_labels: list = []
        self._last_mouse = None
        self._hover_px = None           # the cursor, for a drawn crosshair
        self._hover_world = None        # and the point it picks
        self._mesh_prog = self._line_prog = self._bg_prog = 0
        self._thick_prog = 0
        self._point_prog = self._marker_prog = 0
        self._count_prog = self._cap_prog = 0     # section caps
        self._cap_quad = None
        self._cut_lines = _caps.CutLines()       # the line round each cap
        # Point clouds: how big a point is on screen and how many the frame
        # may hold before the finer levels are dropped (display settings).
        self.point_size = float(config.get("display", "point_size",
                                           default=POINT_SIZE_PX)
                                if config else POINT_SIZE_PX)
        self.point_budget = int(config.get("display", "point_budget",
                                           default=POINT_BUDGET)
                                if config else POINT_BUDGET)
        # (level drawn, points drawn, points total) of the last frame, so
        # the status bar can say when a scan is being shown thinned
        self.cloud_lod = None
        self._clouds_in_frame = False
        self._max_line_width = 1.0         # real cap read back in initializeGL
        self._pane_ratio = 1.0              # read again every frame
        self._capturing = False             # capture_image is drawing
        self._uloc_cache: dict = {}
        # what the GL context is already set to, so the draw loop can stop
        # re-sending it. _reset_gl_state() drops all of it.
        self._mvp_state: dict = {}
        self._f32_kept: dict = {}               # see _as_f32
        self._bound_color: dict = {}
        self._bound_uniform: dict = {}
        self._bound_prog = -1
        self._bound_width = -1.0
        # The clip planes the object being drawn wants, and what each
        # program holds: set when a program is bound, not for all five
        # programs per object (see _want_clips).
        self._clips_wanted = None
        self._clips_held: dict = {}
        # The model as last drawn, colour and depth, for the frames a
        # command's rubber band and snap marker ask for: see _scene_cached.
        self._scene_fbo = None          # (fbo, colour rb, depth rb, w, h)
        self._scene_key = None
        self._scene_cache_ok = True     # False once a copy failed here
        self._bg_vao = 0
        self._paint_failed = False          # a frame threw; see paintGL
        # Ambient occlusion: wanted or not, its GL side once made, and the
        # opaque face draws of the frame being drawn, replayed into its depth
        self.ambient_occlusion = bool(
            config.get("display", "ambient_occlusion", default=True)
            if config else True)
        self._ao = None
        self._ao_failed = False
        self._ao_draws = None
        self._ao_caps = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        scene.add_listener(self._follow_section)
        scene.add_listener(self.update)
        selection.add_listener(self.update)
        from .align_bars import AlignBars
        self.align_bars = AlignBars(self)
        selection.add_listener(self.align_bars.follow)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.align_bars.follow()

    # ---------------------------------------------------------------- GL setup

    @staticmethod
    def _cannot_draw(msg: str):
        """Say why the viewport cannot draw, and exit. Raising from
        initializeGL would surface as an unrelated shiboken error mid event
        delivery, then again from every Python override after it."""
        print(f"byrd3d: {msg}", file=sys.stderr)
        QMessageBox.critical(None, "OpenGL not available", msg)
        os._exit(1)

    def initializeGL(self):
        self._uloc_cache.clear()      # programs below are about to be relinked
        self._paint_failed = False    # a new context, so a fresh go at drawing
        self._reset_gl_state()
        if not GL.glCreateProgram:
            # a legacy context (e.g. Windows GDI GL 1.1 in a VM or over
            # remote desktop) has no shader entry points
            self._cannot_draw(opengl_shortfall(_gl_version(),
                                               has_shaders=False))
        # runs again after reparenting (dock/undock) destroys the context:
        # every GPU-side cache from the old context is stale, drop it all
        self._drop_gpu_cache()
        vao_guard.reset_context()
        self._grid = None
        self._ao = None
        self._ao_failed = False
        try:
            self._mesh_prog = _compile(MESH_VERT, MESH_FRAG)
            self._line_prog = _compile(LINE_VERT, LINE_FRAG)
            self._thick_prog = _compile(THICK_VERT, THICK_FRAG)
            self._point_prog = _compile(POINT_VERT, POINT_FRAG)
            self._marker_prog = _compile(MARKER_VERT, MARKER_FRAG)
            self._bg_prog = _compile(BG_VERT, BG_FRAG)
            self._wall_prog = _compile(WALL_VERT, WALL_FRAG)
            self._tex_prog = _compile(TEX_VERT, TEX_FRAG)
            self._count_prog = _compile(_caps.COUNT_VERT, _caps.COUNT_FRAG)
            self._cap_prog = _compile(_caps.CAP_VERT, _caps.CAP_FRAG)
        except ShaderError as exc:
            # entry points but no 3.3 (Virgl's 2.1) shows in the version;
            # otherwise the driver's own log is the best we have
            ver = _gl_version()
            named = (ver.decode(errors="replace") if isinstance(ver, bytes)
                     else "unknown")
            self._cannot_draw(
                opengl_shortfall(ver, has_shaders=True)
                or f"The graphics driver (OpenGL {named}) could not compile "
                   f"Blackbyrd3D's shaders:\n\n{str(exc).strip()}\n\n"
                   "Update your GPU drivers.")
        self._cap_quad = _CapQuad()
        self._tex_vao = vao_guard.gen(GL)
        GL.glBindVertexArray(self._tex_vao)
        self._tex_vbo = GL.glGenBuffers(1)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._tex_vbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, 6 * 5 * 4, None,
                        GL.GL_DYNAMIC_DRAW)
        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(0, 3, GL.GL_FLOAT, False, 20,
                                 ctypes.c_void_p(0))
        GL.glEnableVertexAttribArray(1)
        GL.glVertexAttribPointer(1, 2, GL.GL_FLOAT, False, 20,
                                 ctypes.c_void_p(12))
        GL.glBindVertexArray(0)
        self._image_textures = {}
        quad = np.array([-1, -1, 1, -1, -1, 1, 1, 1], np.float32)
        self._bg_vao = vao_guard.gen(GL)
        GL.glBindVertexArray(self._bg_vao)
        vbo = GL.glGenBuffers(1)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, vbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, quad.nbytes, quad,
                        GL.GL_STATIC_DRAW)
        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(0, 2, GL.GL_FLOAT, False, 0,
                                 ctypes.c_void_p(0))
        GL.glBindVertexArray(0)
        self._build_grid(extent=self._grid_params[0],
                         major=self._grid_params[1])
        self._preview = _LineBatch(np.zeros((0, 3), np.float32), dynamic=True)
        self._origin_lines = None
        self._markers = _LineBatch(np.zeros((0, 3), np.float32), dynamic=True)
        self._markers_key = None
        self._markers_anchor = None
        self._preview_thick = _ThickBatch()
        # forward-compatible core contexts reject widths > 1.0 regardless of
        # the advertised range, so probe rather than trust the query
        self._max_line_width = 1.0
        try:
            # software GL advertises a wide range but rasterizes 1px in a
            # core profile; those edges go through the quad shader instead
            renderer = GL.glGetString(GL.GL_RENDERER) or b""
            soft = any(s in renderer for s in (b"llvmpipe", b"softpipe",
                                               b"SWR"))
            GL.glLineWidth(2.0)
            if not soft and GL.glGetError() == GL.GL_NO_ERROR:
                rng = GL.glGetFloatv(GL.GL_ALIASED_LINE_WIDTH_RANGE)
                self._max_line_width = float(rng[1])
            GL.glLineWidth(1.0)
            GL.glGetError()
        except Exception:
            pass
        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glEnable(GL.GL_MULTISAMPLE)
        GL.glEnable(GL.GL_BLEND)
        _blend_over()
        # the point shader sets gl_PointSize; a core profile needs telling
        try:
            GL.glEnable(GL.GL_PROGRAM_POINT_SIZE)
        except Exception:                        # noqa: BLE001
            pass
        # and a compatibility profile gives point objects no gl_PointCoord
        # without sprites; a core one has them always and refuses the enum
        try:
            GL.glEnable(GL.GL_POINT_SPRITE)
        except Exception:                        # noqa: BLE001
            pass

    def set_grid_params(self, extent: int, major: int):
        """Rebuild the grid with new dimensions (needs a live GL context)."""
        self._grid_params = (int(extent), int(major))
        if self._grid is not None:
            self.makeCurrent()
            for batch in self._grid.values():
                batch.release()
            self._build_grid(extent=int(extent), major=int(major))
            self.doneCurrent()
            self.update()

    def _build_grid(self, extent: int = 100, step: int = 1, major: int = 10):
        minor, majors = [], []
        for i in range(-extent, extent + 1, step):
            target = majors if i % major == 0 else minor
            if i == 0:
                continue
            target.append([[i, -extent, 0], [i, extent, 0]])
            target.append([[-extent, i, 0], [extent, i, 0]])
        axis_x = [[[-extent, 0, 0], [extent, 0, 0]]]
        axis_y = [[[0, -extent, 0], [0, extent, 0]]]
        as_pts = lambda segs: np.asarray(segs, np.float32).reshape(-1, 3)
        self._grid = {
            "minor": _LineBatch(as_pts(minor)),
            "major": _LineBatch(as_pts(majors)),
            "axis_x": _LineBatch(as_pts(axis_x)),
            "axis_y": _LineBatch(as_pts(axis_y)),
        }

    # ---------------------------------------------------------------- render

    @property
    def paint_failed(self) -> bool:
        """This pane hit something it could not draw and has stopped."""
        return self._paint_failed

    def paintGL(self):
        """A frame, and a floor under it.

        Anything let out of here is let out of a Qt virtual call, and Qt
        carries on: the next Python override reached from C++ is the one
        that reports it, as a SystemError about a QSize returned with an
        exception set, naming a widget with nothing to do with it. The
        error that caused it is gone by then. `initializeGL` says the same
        about the OpenGL 3.3 check and exits rather than raise.
        """
        if self._paint_failed:
            return              # said why once; not once per repaint
        try:
            self._pane_ratio = self.devicePixelRatioF()
            self._paint_frame()
        except Exception:                                       # noqa: BLE001
            self._paint_failed = True
            from ..utils.crash_log import record_exception
            record_exception()
            traceback.print_exc()
            print("byrd3d: this viewport has stopped drawing after the "
                  "error above. Redocking it, or reopening the window, "
                  "builds a new context and tries again.", file=sys.stderr)

    def _paint_frame(self):
        # Every way of moving the camera ends up here, so this is where the
        # view history is told the view moved.
        vao_guard.begin_frame(self)
        self.frames_drawn += 1
        if not self.paint_held:
            self.note_view_change()
        # QPainter overlays (dots, layout text) reset GL state behind our
        # back — re-assert what every frame relies on.
        self._reset_gl_state()
        GL.glEnable(GL.GL_BLEND)
        _blend_over()
        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glDepthFunc(GL.GL_LESS)          # a parallel view changes both
        GL.glDisable(GL.GL_DEPTH_CLAMP)     # for its overlays, below
        w, h = self.width(), self.height()
        self._paint_background(w, h, model=self.space == "model")
        if self.paint_held:
            if self.prepare_held:
                self._sync_gpu()        # the work of a frame, none of it shown
            return

        if self.space != "model":
            self._frame_anchor = None      # paper coordinates are small
            from PySide6.QtGui import QPainter
            painter = QPainter(self)
            painter.beginNativePainting()
            GL.glEnable(GL.GL_DEPTH_TEST)
            GL.glEnable(GL.GL_BLEND)
            _blend_over()
            self._sync_gpu()
            self.layout_view.paint()
            self._draw_pending(self.layout_view._paper_mvp())
            self._draw_gumball_in_detail()
            self._draw_selection_box(w, h)   # sweeping inside a detail
            self._update_gumball_readout()
            GL.glBindVertexArray(0)
            self._use(0)
            GL.glDisable(GL.GL_SCISSOR_TEST)
            GL.glDisable(GL.GL_DEPTH_TEST)
            painter.endNativePainting()
            self.layout_view.paint_overlay(painter)
            painter.end()
            self._reset_gl_state()      # QPainter bound its own program
            self._update_draw_readout()  # follow the paper when the view moves
            return

        self._refresh_camera_bounds()
        view = self.camera.view_matrix()
        proj = self.camera.proj_matrix(w, h)
        mvp64 = proj @ view
        self._frame_anchor = view_anchor(self.camera.target)
        # One float32 matrix for every overlay, the frame anchor folded
        # in, and each overlay rebases what it uploads to match, so the
        # gumball and the rubber band hold as still as the meshes do.
        mvp = anchored(mvp64, self._frame_anchor)
        # A parallel view's slab wraps the drawing alone (Camera.clip_planes),
        # so the grid, a rubber band on a construction plane back at the
        # world's origin or a ghost behind the model can fall outside it.
        # A perspective view's near plane comes forward to what is drawn
        # nearest the eye, and a gumball or a rubber band can stand in front
        # of that. Clamping depth keeps them, at the front or the back,
        # where clipping would cut them away. What is drawn after the model
        # compares with LEQUAL, so a ghost clamped to the back still shows
        # wherever nothing stands in front of it.
        GL.glEnable(GL.GL_DEPTH_CLAMP)

        if self.display_mode == "technical":
            self._paint_technical(w, h)
            GL.glDepthFunc(GL.GL_LEQUAL)
            self._draw_pending(mvp)
            GL.glDepthFunc(GL.GL_LESS)
            GL.glDisable(GL.GL_DEPTH_CLAMP)
            self._draw_selection_box(w, h)
            return

        self._sync_gpu()
        scene_key = self._scene_cache_key(mvp64, view, w, h)
        if not self._scene_cached(scene_key):
            if self.grid_visible:
                self._draw_grid(mvp64)
            occlude = (self.shows_ambient_occlusion()
                       and ao_fade(proj, h) > 0.0)
            self._ao_draws = [] if occlude else None
            self._ao_caps = [] if occlude else None
            try:
                self._draw_objects(mvp64, view)
            finally:
                draws, self._ao_draws = self._ao_draws, None
                caps, self._ao_caps = self._ao_caps, None
            if occlude and draws:
                self._draw_ambient_occlusion(draws, proj,
                                             self._ao_ground(mvp), caps)
            GL.glDepthFunc(GL.GL_LEQUAL)
            self._draw_image_planes(mvp)
            self._keep_scene(scene_key)
        else:
            GL.glDepthFunc(GL.GL_LEQUAL)
        self._draw_pending(mvp)
        self._draw_control_points(mvp)
        self._draw_held_points(mvp)
        self._draw_combs(mvp)
        self._draw_shown_edges(mvp)
        self._draw_direction_arrows(mvp)
        self._draw_path_tools(mvp)
        self._draw_tcp_rings(mvp)
        self._draw_missed_points(mvp)
        self._draw_clip_normals(mvp)
        if not self._capturing:       # its letters are not in one either
            self._draw_section_lines(mvp)
        self.gumball.paint(mvp)
        GL.glDepthFunc(GL.GL_LESS)
        GL.glDisable(GL.GL_DEPTH_CLAMP)
        if self.world_axes_visible:
            self._draw_axis_triad(view, w, h)
        self._draw_frame_guides(w, h)
        self._draw_selection_box(w, h)
        if self._capturing:
            return        # what QPainter adds lands on the pane, not here
        self._update_gumball_readout()
        self._update_draw_readout()
        self._paint_dots(w, h)
        self._paint_section_marks(w, h)
        self._paint_marker_labels(w, h)
        self._paint_gumball_hint(w, h)

    def _ground_z(self) -> float:
        """The height plaster stands its model on: z=0, or lower when
        something reaches below it, so nothing sinks into the ground."""
        box = self.camera.drawing_bounds
        return min(0.0, float(box[0][2])) if box is not None else 0.0

    def _ground_rect(self):
        """(x0, x1, y0, y1, z) of the occlusion's ground: the drawing's
        footprint and a margin round it as wide as the shading can reach."""
        box = self.camera.drawing_bounds
        if box is None:
            return None
        lo, hi = np.asarray(box[0], float), np.asarray(box[1], float)
        mid = (lo + hi) / 2
        half = float(np.max(hi - lo)) * 0.75 + 1.0
        return (mid[0] - half, mid[0] + half, mid[1] - half, mid[1] + half,
                self._ground_z())

    def _ao_ground(self, mvp):
        """The ground as triangles for the occlusion's depth only, so a
        model darkens what it stands on, with the matrix they go through.
        None from below: the ground would hide the model from its own
        shading."""
        ground = self._ground_rect()
        if ground is None:
            return None
        x0, x1, y0, y1, z = ground
        cam = self.camera
        if cam.projection == "parallel":
            if (np.asarray(cam.target, float) - cam.position)[2] > -1e-6:
                return None
        elif cam.position[2] <= z:
            return None
        tris = np.array([(x0, y0, z), (x1, y0, z), (x1, y1, z),
                         (x0, y0, z), (x1, y1, z), (x0, y1, z)])
        return rebased(tris, self._frame_anchor), mvp

    def _draw_ambient_occlusion(self, draws, proj, ground=None, caps=()):
        """Replay the frame's opaque faces into a depth of our own and
        darken the picture by what that depth says is hidden from the sky.
        A driver that cannot do it loses the shading, not the frame."""
        target = int(GL.glGetIntegerv(GL.GL_DRAW_FRAMEBUFFER_BINDING))
        viewport = [int(v) for v in GL.glGetIntegerv(GL.GL_VIEWPORT)]
        clip_count = 0
        try:
            if self._ao is None:
                from .ambient_occlusion import AmbientOcclusion
                self._ao = AmbientOcclusion()
            self._ao.begin_depth(viewport[2], viewport[3])
            GL.glEnable(GL.GL_DEPTH_TEST)
            GL.glDisable(GL.GL_BLEND)
            prog = self._line_prog
            self._use(prog)
            bound = None
            for vao, count, mvp, clips in draws:
                if clips is not bound:
                    for i in range(len(clips), clip_count):
                        GL.glDisable(GL.GL_CLIP_DISTANCE0 + i)
                    for i in range(clip_count, len(clips)):
                        GL.glEnable(GL.GL_CLIP_DISTANCE0 + i)
                    clip_count = len(clips)
                    self._set_clip_uniforms(prog, clips)
                    bound = clips
                self._set_mvp(prog, mvp)
                if not vao_guard.valid(vao, "occlusion"):
                    continue
                GL.glBindVertexArray(vao)
                GL.glDrawElements(GL.GL_TRIANGLES, count,
                                  GL.GL_UNSIGNED_INT, ctypes.c_void_p(0))
            for i in range(clip_count):
                GL.glDisable(GL.GL_CLIP_DISTANCE0 + i)
            clip_count = 0
            self._set_clip_uniforms(prog, [])
            # The caps too: without them the occlusion was worked out from
            # the inside of every cut solid, and shaded what was cut away.
            if caps:
                GL.glEnable(GL.GL_STENCIL_TEST)
                try:
                    for (cmvp, plane, gpus, others, style, ppu,
                         extent) in caps:
                        self._count_into_stencil(cmvp, plane, gpus)
                        self._lay_cap(cmvp, plane, others, style, ppu,
                                      extent)
                finally:
                    GL.glDisable(GL.GL_STENCIL_TEST)
                    for k in range(_caps.MAX_PLANES):
                        GL.glDisable(GL.GL_CLIP_DISTANCE0 + k)
                    GL.glDepthMask(True)
                    GL.glEnable(GL.GL_DEPTH_TEST)
                self._use(prog)
            if ground is not None:
                tris, mvp = ground
                self._preview.update(tris)
                self._set_mvp(prog, mvp)
                GL.glBindVertexArray(self._preview.vao)
                GL.glDrawArrays(GL.GL_TRIANGLES, 0, len(tris))
            self._ao.apply(target, viewport, proj, self.devicePixelRatioF())
        except Exception:                                       # noqa: BLE001
            self._ao_failed = True
            traceback.print_exc()
            print("byrd3d: ambient occlusion is off in this viewport after "
                  "the error above.", file=sys.stderr)
            for i in range(clip_count):
                GL.glDisable(GL.GL_CLIP_DISTANCE0 + i)
            GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, target)
            GL.glViewport(*viewport)
            GL.glEnable(GL.GL_BLEND)
            _blend_over()
            GL.glEnable(GL.GL_DEPTH_TEST)
            GL.glDepthMask(True)
        GL.glBindVertexArray(0)
        self._reset_gl_state()

    def _paint_background(self, w: int, h: int, model: bool = True):
        """The pane's background: its colour or gradient, and its wallpaper
        over that. A sheet keeps the theme's, since paper is drawn on it."""
        bg = self.background if model else None
        top, bottom = (bg.colors() if bg is not None else
                       (theme.VIEWPORT_BG_TOP, theme.VIEWPORT_BG_BOTTOM))
        if model and self.display_mode in PLASTER_MODES:
            bg = None
            top, bottom = theme.PLASTER_BG_TOP, theme.PLASTER_BG_BOTTOM
        GL.glClearColor(*bottom, 1.0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        GL.glDisable(GL.GL_DEPTH_TEST)
        self._use(self._bg_prog)
        GL.glUniform3f(self._uloc(self._bg_prog, "uTop"), *top)
        GL.glUniform3f(self._uloc(self._bg_prog, "uBottom"), *bottom)
        GL.glBindVertexArray(self._bg_vao)
        GL.glDrawArrays(GL.GL_TRIANGLE_STRIP, 0, 4)
        if bg is not None and bg.shows_wallpaper():
            self._paint_wallpaper(bg, w, h, bottom)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def _paint_wallpaper(self, bg, w: int, h: int, fade):
        tex, aspect = self._texture_for("", bg.wallpaper)
        if not tex:
            return
        sx, sy = wallpaper_fit(aspect, w / max(h, 1))
        self._use(self._wall_prog)
        GL.glUniform4f(self._uloc(self._wall_prog, "uRect"), -sx, -sy, sx, sy)
        GL.glUniform1f(self._uloc(self._wall_prog, "uGray"),
                       1.0 if bg.wallpaper_gray else 0.0)
        GL.glUniform3f(self._uloc(self._wall_prog, "uFade"), *fade)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, tex)
        GL.glUniform1i(self._uloc(self._wall_prog, "uTex"), 0)
        GL.glBindVertexArray(self._bg_vao)
        GL.glDrawArrays(GL.GL_TRIANGLE_STRIP, 0, 4)

    def gumball_hint(self) -> str | None:
        """The line in the corner saying what Ctrl would give the gumball
        on what is held instead, or None."""
        gb = getattr(self, "gumball", None)
        if gb is None or self.space != "model":
            return None
        try:
            return gb.alternative_hint()
        except Exception:                                   # noqa: BLE001
            return None

    def _paint_gumball_hint(self, w, h):
        text = self.gumball_hint()
        if not text:
            return
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor, QFont, QPainter
        GL.glBindVertexArray(0)
        self._use(0)
        GL.glDisable(GL.GL_DEPTH_TEST)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(self.font())
        font.setPointSizeF(8.5)
        painter.setFont(font)
        fm = painter.fontMetrics()
        pad = 6.0
        tw, th = fm.horizontalAdvance(text), fm.height()
        rect = QRectF(w - tw - 2 * pad - 10, h - th - 2 * pad - 10,
                      tw + 2 * pad, th + 2 * pad)
        painter.setPen(QColor(0, 0, 0, 0))
        painter.setBrush(QColor(31, 32, 35, 190))
        painter.drawRoundedRect(rect, 4, 4)
        painter.setPen(QColor(225, 225, 228))
        painter.drawText(rect, 0x84, text)  # AlignHCenter | AlignVCenter
        painter.end()
        GL.glEnable(GL.GL_DEPTH_TEST)
        self._reset_gl_state()      # QPainter bound its own program

    def _paint_marker_labels(self, w, h):
        """The numbers by picked points that a command names, as Orient
        numbers its reference points so the targets can be matched."""
        labelled = [(m, t) for m, t in zip(self._marker_points,
                                           self._marker_labels) if t]
        if not labelled:
            return
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor, QFont, QPainter, QPen
        GL.glBindVertexArray(0)
        self._use(0)
        GL.glDisable(GL.GL_DEPTH_TEST)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(self.font())
        font.setPointSizeF(9.0)
        font.setBold(True)
        painter.setFont(font)
        fm = painter.fontMetrics()
        for m, text in labelled:
            scr = self.camera.project(np.asarray([m], float), w, h)[0]
            if scr[2] <= 0:
                continue
            side = max(fm.horizontalAdvance(text) + 8, fm.height() + 2)
            rect = QRectF(scr[0] + 6, scr[1] - 6 - fm.height(), side,
                          fm.height() + 2)
            painter.setPen(QPen(QColor(theme.ACCENT), 1.2))
            painter.setBrush(QColor(31, 32, 35, 230))
            painter.drawRoundedRect(rect, 4, 4)
            painter.setPen(QColor(theme.ACCENT))
            painter.drawText(rect, 0x84, text)  # AlignHCenter | AlignVCenter
        painter.end()
        GL.glEnable(GL.GL_DEPTH_TEST)
        self._reset_gl_state()      # QPainter bound its own program

    def _paint_dots(self, w, h):
        """Annotation dots: screen-space label bubbles over their anchors."""
        dots = [o for o in self._shown_here()
                if o.annotation and len(o.mesh.points)]
        if not dots:
            return
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor, QFont, QPainter, QPen
        GL.glBindVertexArray(0)
        self._use(0)
        GL.glDisable(GL.GL_DEPTH_TEST)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(self.font())
        font.setPointSizeF(9.0)
        painter.setFont(font)
        fm = painter.fontMetrics()
        for obj in dots:
            anchor = obj.mesh.points[0].astype(float)
            scr = self.camera.project(anchor.reshape(1, 3), w, h)[0]
            if scr[2] <= 0:
                continue
            text = str(obj.annotation.get("text", ""))
            tw = fm.horizontalAdvance(text)
            th = fm.height()
            pad = 5.0
            rect = QRectF(scr[0] - tw / 2 - pad, scr[1] - th / 2 - 3,
                          tw + 2 * pad, th + 6)
            selected = self.selection.is_selected(obj.id)
            if selected:
                border = QColor.fromRgbF(*self._selection_color(obj.id))
                fill = QColor(58, 48, 22, 235)
            else:
                col = self.scene.color_of(obj)
                border = QColor.fromRgbF(col[0] * 0.75, col[1] * 0.75,
                                         col[2] * 0.75)
                fill = QColor(38, 38, 42, 225)
            painter.setPen(QPen(border, 2.0 if selected else 1.2))
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, 4, 4)
            painter.setPen(QColor(235, 235, 235))
            painter.drawText(rect, 0x84, text)  # AlignHCenter | AlignVCenter
        painter.end()
        GL.glEnable(GL.GL_DEPTH_TEST)
        self._reset_gl_state()      # QPainter bound its own program

    def _put_by_sections(self) -> frozenset:
        """The sections whose plane is not shown: in space each is a line
        with its mark, and in an elevation it is not there at all, or it
        would stand behind the sheets of glass the others are. One that is
        picked is shown wherever it is."""
        cam = self.camera
        sections = [(p, n) for p, _o, n, _seen in self._clip_owners()[0]
                    if _clipping.is_section(p)]
        if not sections:
            return frozenset()
        if self._seen_in_space():
            return frozenset(p.id for p, _n in sections
                             if not self._looks_selected(p.id))
        fwd = normalize(np.asarray(cam.target, float)
                        - np.asarray(cam.position, float))
        return frozenset(p.id for p, n in sections
                         if not self._looks_selected(p.id)
                         and not _clipping.seen_in_plan(fwd, np.asarray(n, float)))

    def _seen_in_space(self) -> bool:
        """Whether this pane shows the model at a slant, rather than in
        plan or elevation."""
        cam = self.camera
        if self.space != "model":
            return False
        if cam.projection != "parallel":
            return True
        fwd = normalize(np.asarray(cam.target, float)
                        - np.asarray(cam.position, float))
        return 1e-3 < abs(float(fwd[2])) < 0.99999

    def _lone_section(self) -> str | None:
        """The section picked by itself in a view in space, which cuts the
        model there for as long as it is."""
        if self.section is not None or self._target is not None:
            return None
        ids = self.selection.ids
        if len(ids) != 1:
            return None
        obj = self.scene.get(ids[0])
        return ids[0] if (_clipping.is_section(obj)
                          and obj.clip_plane.get("enabled")
                          and self._seen_in_space()) else None

    def _section_lines(self) -> list:
        """(section, start, end, look) for each section to mark in space:
        where it meets the height drawing starts from, or the nearest its
        plane comes to that. A level one is marked along the side of it
        toward the eye."""
        if not self._seen_in_space():
            return []
        from ..core import geometry as g
        live = self._live_preview()
        eye = (np.asarray(self.camera.position, float)
               - np.asarray(self.camera.target, float))
        out, done = [], set()
        for plane, o, n, seen in self._clip_owners()[0]:
            if (not seen or plane.id in done or plane.id == self.section
                    or not _clipping.is_section(plane)):
                continue
            done.add(plane.id)
            n = normalize(np.asarray(n, float))
            corners = np.asarray(g.vertex_points(plane.shape), float)
            if live and plane.id in live:
                m = np.asarray(live[plane.id], float)
                corners = corners @ m[:3, :3].T + m[:3, 3]
            o = corners.mean(axis=0)
            along = np.cross((0.0, 0.0, 1.0), n)
            if np.linalg.norm(along) < 1e-3:
                sides = [(p, q) for i, p in enumerate(corners)
                         for q in corners[i + 1:]]
                # its four sides, not the two diagonals
                sides = sorted(sides, key=lambda s: -float(np.linalg.norm(
                    (s[0] + s[1]) / 2 - o)))[:4]
                a, b = max(sides, key=lambda s: float(
                    ((s[0] + s[1]) / 2 - o) @ eye))
            else:
                along = normalize(along)
                rise = np.cross(n, along)
                up = (corners - o) @ rise
                t = float(np.clip(-o[2] / rise[2], up.min(), up.max()))
                reach = (corners - o) @ along
                a, b = (o + rise * t + along * r
                        for r in (reach.min(), reach.max()))
            if np.linalg.norm(b - a) > 1e-9:
                out.append((plane, a, b, -n))
        return out

    def _pixel_at(self, point) -> float:
        """What a pixel covers in the model at a point, 0 behind the eye."""
        cam = self.camera
        right, _up = cam.right_up()
        step = max(float(cam.distance) * 1e-3, 1e-9)
        two = cam.project(np.array([point, point + right * step]),
                          self.width(), self.height())
        if two[0, 2] <= 0:
            return 0.0
        apart = float(np.linalg.norm(two[1, :2] - two[0, :2]))
        return step / apart if apart > 1e-9 else 0.0

    def _section_color(self, plane) -> tuple:
        if self._looks_selected(plane.id):
            return tuple(self._selection_color(plane.id))[:3]
        if self.display_mode in PLASTER_MODES:
            return (0.15, 0.15, 0.16)
        return tuple(self.scene.color_of(plane))[:3]

    def _draw_section_lines(self, mvp):
        """The sections' marks lying in the model, faint where something
        stands before them."""
        from . import section_mark
        for plane, a, b, look in self._section_lines():
            units = [self._pixel_at(p) for p in (a, b)]
            if not any(units):
                continue
            ua, ub = (u or max(units) for u in units)
            segs, tris = section_mark.space_parts(
                a, b, look, section_mark.style_of(plane.clip_plane), ua, ub)
            color = self._section_color(plane)
            segs = rebased(segs, self._frame_anchor).reshape(-1, 2, 3)
            tris = rebased(tris, self._frame_anchor).reshape(-1, 3)
            GL.glDepthMask(GL.GL_FALSE)
            GL.glEnable(GL.GL_BLEND)
            GL.glDisable(GL.GL_CULL_FACE)
            self._nudge_curves(True, 3)
            for test, alpha in ((GL.GL_GREATER, 0.22), (GL.GL_LEQUAL, 1.0)):
                GL.glDepthFunc(test)
                self._draw_thick_segments(segs, mvp, (*color, alpha), 1.6)
                if len(tris):
                    self._draw_flat_triangles(tris, mvp, (*color, alpha))
            self._nudge_curves(False)
            GL.glDepthMask(GL.GL_TRUE)
            GL.glDepthFunc(GL.GL_LEQUAL)

    def _draw_flat_triangles(self, verts, mvp, color):
        self._preview.update(np.ascontiguousarray(verts, np.float32))
        self._use(self._line_prog)
        GL.glUniformMatrix4fv(
            GL.glGetUniformLocation(self._line_prog, "uMVP"), 1, GL.GL_TRUE,
            np.asarray(mvp, np.float32))
        GL.glUniform4f(GL.glGetUniformLocation(self._line_prog, "uColor"),
                       *color)
        GL.glBindVertexArray(self._preview.vao)
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, len(verts))

    def _section_letters(self, w, h) -> list:
        """(point, way out, letter, section) in pixels for both ends of
        each section marked in space."""
        from . import section_mark
        out = []
        for plane, a, b, _look in self._section_lines():
            ends = self.camera.project(np.array([a, b]), w, h)
            if (ends[:, 2] <= 0).any():
                continue
            p, q = ends[:, :2]
            first, last = section_mark.letters(plane.name)
            if p[0] > q[0]:
                a, b, p, q = b, a, q, p     # the first letter at the left
            out += [(p, p - q, first, plane, a), (q, q - p, last, plane, b)]
        return out

    def _sections_under(self, px, py, origin, direction) -> list:
        """(depth, id) of the sections marked in space whose line or letter
        is under a pixel."""
        w, h = self.width(), self.height()
        near = {}
        lines = [line for line in self._section_lines()
                 if self.scene.is_selectable(line[0].id)]
        for plane, a, b, _look in lines:
            pts = a + np.linspace(0, 1, 201)[:, None] * (b - a)
            scr = self.camera.project(pts, w, h)
            ahead = scr[:, 2] > 0
            p, q = scr[:-1, :2], scr[1:, :2]
            d = q - p
            t = np.clip(((np.array([px, py]) - p) * d).sum(axis=1)
                        / np.maximum((d * d).sum(axis=1), 1e-12), 0, 1)
            off = np.linalg.norm(p + d * t[:, None] - (px, py), axis=1)
            off[~(ahead[:-1] & ahead[1:])] = np.inf
            i = int(off.argmin())
            if off[i] <= PICK_RADIUS_PX:
                near[plane.id] = float((pts[i] - origin) @ direction)
        pickable = {line[0].id for line in lines}
        for p, away, _text, plane, end in self._section_letters(w, h):
            if plane.id not in pickable:
                continue
            size = float(np.linalg.norm(away))
            spot = p + (away / size if size > 1e-6
                        else np.array([0.0, -1.0])) * 24
            if np.linalg.norm(spot - (px, py)) <= 14:
                near.setdefault(plane.id,
                                float((end - np.asarray(origin)) @ direction))
        return [(depth, i) for i, depth in near.items()]

    def _section_marks(self) -> list:
        """(name, style, colour, [start, end], look) for each section seen
        along its cut, in plan for one that stands."""
        cam = self.camera
        if cam.projection != "parallel":
            return []
        from ..core import geometry as g
        from . import section_mark
        fwd = normalize(np.asarray(cam.target, float)
                        - np.asarray(cam.position, float))
        live = self._live_preview()
        marks, done = [], set()
        for plane, o, n, seen in self._clip_owners()[0]:
            if (not seen or plane.id in done or plane.id == self.section
                    or not _clipping.is_section(plane)):
                continue
            done.add(plane.id)
            style = section_mark.style_of(plane.clip_plane)
            o, n = np.asarray(o, float), np.asarray(n, float)
            if not _clipping.seen_in_plan(fwd, n):
                continue
            along = np.cross(fwd, n)
            corners = np.asarray(g.vertex_points(plane.shape), float)
            matrix = live.get(plane.id) if live else None
            if matrix is not None:
                m = np.asarray(matrix, float)
                corners = corners @ m[:3, :3].T + m[:3, 3]
            reach = (corners - o) @ along
            marks.append((plane.name, style, self._section_color(plane),
                          np.array([o + along * reach.min(),
                                    o + along * reach.max()]), -n))
        return marks

    def _paint_section_marks(self, w, h):
        marks = self._section_marks()
        letters = self._section_letters(w, h)
        if not marks and not letters:
            return
        hidden = self._cover_test(self.camera, self.display_mode,
                                  self._clip_vectors()) if letters else None
        from PySide6.QtGui import QColor, QPainter
        from . import section_mark
        GL.glBindVertexArray(0)
        self._use(0)
        GL.glDisable(GL.GL_DEPTH_TEST)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        right, up = self.camera.right_up()
        for name, style, color, ends, look in marks:
            a, b = self.camera.project(ends, w, h)[:, :2]
            painter.save()
            section_mark.paint(
                painter, a, b, (float(look @ right), -float(look @ up)),
                style, name, QColor.fromRgbF(*map(float, color)))
            painter.restore()
        for at, away, text, plane, point in letters:
            color = QColor.fromRgbF(*map(float, self._section_color(plane)))
            if hidden is not None and hidden(tuple(point)):
                color.setAlphaF(0.35)
            section_mark.paint_letter(painter, at, away, text, color)
        painter.end()
        GL.glEnable(GL.GL_DEPTH_TEST)
        self._reset_gl_state()      # QPainter bound its own program

    def _draw_gumball_in_detail(self):
        """The gumball on a sheet: drawn on the paper, over everything, since
        it is a handle on the drawing rather than part of it."""
        if self.layout_view._entered() is None:
            return
        self.gumball.paint(self.layout_view._paper_mvp())

    def _update_gumball_readout(self):
        """Position the value-readout label by the gumball (a real child
        widget, so it always composites and is testable)."""
        gb = self._live_gumball()
        info = gb.readout() if gb.drag is not None else None
        if info is None:
            if not self._gumball_readout.isHidden():
                self._gumball_readout.setVisible(False)
            return
        text, (x, y) = info
        self._gumball_readout.setText(text)
        self._gumball_readout.adjustSize()
        h = self._gumball_readout.height()
        x = max(2, min(x, self.width() - self._gumball_readout.width() - 2))
        y = max(2, min(y - h, self.height() - h - 2))
        self._gumball_readout.move(x, y)
        self._gumball_readout.setVisible(True)
        self._gumball_readout.raise_()

    def _readout_anchor(self, pt):
        """Where on screen a number about `pt` belongs, or None when the point
        is not on screen to sit beside."""
        if self.space == "model":
            scr = lifted(self.camera).project(np.asarray([pt], float),
                                              self.width(), self.height())[0]
            if scr[2] <= 0:                     # the point is behind the camera
                return None
            return float(scr[0]), float(scr[1])
        # A sheet has no model camera on screen, so the label is placed on the
        # paper the point was drawn on.
        end = self._on_paper([pt])[0]
        return self.layout_view.paper_to_screen(float(end[0]), float(end[1]))

    def _readout_length(self, length: float) -> str:
        """In the units it was drawn in: the model's through a detail or in the
        model window, the sheet's on the paper itself."""
        if self.space == "model" or self._drawing_through() is not None:
            return self.scene.format_length(length)
        return self.scene.format_paper_length(length)

    def _update_draw_readout(self):
        """Show how long the leg under the cursor is while a command is
        picking points — the number you are actually aiming for, without
        looking away from what you are drawing."""
        if self._hand_text is not None:
            text, cx, cy = self._hand_text
            self._put_readout(text, cx, cy)
            return
        if self._add_point is not None:
            _oid, place, snap_name = self._add_point
            sx, sy = self.camera.project(np.asarray([place.point], float),
                                         self.width(), self.height())[0][:2]
            text = self.scene.format_length(min(place.before, place.after))
            self._put_readout(f"{snap_name}\n{text}" if snap_name else text,
                              sx, sy)
            return
        span = self._draw_span
        ghost = (self.layout_view.ghost_detail if self.space != "model"
                 else None)
        frame = self._draw_frame
        length = float(np.linalg.norm(span[1] - span[0])) if span else 0.0
        # The band is the same line seen four ways and belongs in every pane.
        # The number is how far the cursor has got, written beside it, and the
        # cursor is in one pane — printed in the others it is the same figure
        # again with nothing near it to explain what it is measuring. A sheet's
        # own ghost is not about the cursor and stays.
        if not self._readout_wanted and ghost is None:
            if not self._draw_readout.isHidden():
                self._draw_readout.setVisible(False)
            return
        snap = self._marked_snap() if self._readout_wanted else None
        snap_name = _snap_name(snap) if snap is not None else None
        if (not length and ghost is None and frame is None and not snap_name
                and not (self._draw_text and span)):
            if not self._draw_readout.isHidden():
                self._draw_readout.setVisible(False)
            return
        if ghost is not None:
            # A detail is a frame, not a leg: its width and height are the
            # numbers being aimed for, the scale beside them is what says
            # whether the model will fit inside them, and the corner they meet
            # at is where they belong — there is no band to hang them off.
            cx, cy = self.layout_view.paper_to_screen(ghost.x + ghost.w,
                                                      ghost.y + ghost.h)
            size = (f"{ghost.w:.1f} × {ghost.h:.1f} mm"
                    if _units.paper_units(self.scene.units) == "mm"
                    else _units.format_paper_size(ghost.w, ghost.h,
                                                  self.scene.units))
            text = f"{size} · {ghost.scale_text(self.scene.units)}"
        elif frame is not None:
            # Anything else dragged out as a frame, for the same reason: two
            # sides at the corner they meet at, rather than one number about a
            # diagonal nobody asked for.
            lengths, at = frame
            anchor = self._readout_anchor(at)
            if anchor is None:
                self._draw_readout.setVisible(False)
                return
            cx, cy = anchor
            text = " × ".join(self._readout_length(v) for v in lengths)
        else:
            # before the first point there is no leg, only the snap's name;
            # a snap off a held axis keeps its label by the cursor
            off = self._snap_off_axis() if snap is not None else None
            anchor = self._readout_anchor(
                off[0] if off is not None
                else span[1] if length or (self._draw_text and span)
                else snap[0])
            if anchor is None:              # cursor point behind the camera
                self._draw_readout.setVisible(False)
                return
            cx, cy = anchor
            text = (self._draw_text if self._draw_text
                    else self._readout_length(length) if length else "")
        if snap_name:
            text = f"{snap_name}\n{text}" if text else snap_name
        self._put_readout(text, cx, cy)

    def _put_readout(self, text, cx, cy):
        self._draw_readout.setText(text)
        self._draw_readout.adjustSize()
        w, h = self._draw_readout.width(), self._draw_readout.height()
        x = max(2, min(int(cx) + 18, self.width() - w - 2))
        y = max(2, min(int(cy) - 14 - h, self.height() - h - 2))
        self._draw_readout.move(x, y)
        self._draw_readout.setVisible(True)
        self._draw_readout.raise_()

    def _paint_technical(self, w, h):
        """Model-space technical view: parallel-projection HLR linework."""
        import math as _math
        from ..core import hlr as _hlr
        # paper-like background
        GL.glDisable(GL.GL_DEPTH_TEST)
        self._preview.update(np.array(
            [[-1, -1, 0], [1, -1, 0], [-1, 1, 0],
             [1, -1, 0], [1, 1, 0], [-1, 1, 0]], np.float32))
        self._set_line_uniforms(np.eye(4, dtype=np.float32),
                                (0.94, 0.94, 0.92, 1.0))
        GL.glBindVertexArray(self._preview.vao)
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, 6)

        cam = self.camera
        half_h = cam.distance * _math.tan(_math.radians(cam.fov) / 2)
        half_w = half_h * w / max(h, 1)
        mvp2d = np.eye(4, dtype=np.float32)
        mvp2d[0, 0] = 1.0 / half_w
        mvp2d[1, 1] = 1.0 / half_h

        dragging = bool(QApplication.mouseButtons() & self._nav_button())
        if dragging:
            # fast wireframe preview while navigating
            self._sync_gpu()
            view = cam.view_matrix()
            mvp64 = cam.proj_matrix(w, h) @ view
            GL.glEnable(GL.GL_DEPTH_TEST)
            self._draw_objects(mvp64, view, mode_override="wireframe",
                               light_background=True)
            GL.glDisable(GL.GL_DEPTH_TEST)
            return

        key = (self.scene.revision, self.scene.showing_only, self.cut_key,
               round(cam.azimuth, 5), round(cam.elevation, 5),
               tuple(round(float(c), 4) for c in cam.target))
        cached = getattr(self, "_tech_cache", None)
        if cached is None or cached[0] != key:
            from ..core.mesh import MeshShape
            from ..core.pointcloud import PointCloudShape
            shapes = [o.shape for o in self._shown_here()
                      if not isinstance(o.shape, (MeshShape, PointCloudShape))]
            if shapes:
                fwd = cam.target - cam.position
                fwd = fwd / max(np.linalg.norm(fwd), 1e-12)
                right, up = cam.right_up()
                res = _hlr.hlr_project_safe(shapes, origin=tuple(cam.target),
                                       view_dir=tuple(-fwd),
                                       x_dir=tuple(right))
                data = {
                    "visible": _hlr.edges_to_polylines(
                        res["visible"] + res["outline"]),
                    "hidden": _hlr.edges_to_polylines(res["hidden"]),
                }
            else:
                data = {"visible": [], "hidden": []}
            self._tech_cache = (key, data)
        data = self._tech_cache[1]

        hidden_segs = []
        for poly in data["hidden"]:
            seg = _hlr.dash_segments(poly, dash=half_h * 0.02,
                                     gap=half_h * 0.012)
            if len(seg):
                hidden_segs.append(seg)
        if hidden_segs:
            allh = np.concatenate(hidden_segs).reshape(-1, 3)
            self._preview.update(allh.astype(np.float32))
            self._draw_lines(self._preview, mvp2d, (0.45, 0.45, 0.5, 1.0))
        vis_segs = []
        for poly in data["visible"]:
            vis_segs.append(np.stack([poly[:-1], poly[1:]], axis=1))
        if vis_segs:
            allv = np.concatenate(vis_segs).reshape(-1, 3)
            self._preview.update(allv.astype(np.float32))
            self._draw_lines(self._preview, mvp2d, (0.08, 0.08, 0.1, 1.0),
                             1.6)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def _cull(self, mvp, objects: list, keep=()) -> list:
        """`objects`, minus the ones wholly outside the view.

        Every object used to cost a draw call whether or not it was on screen,
        and a survey drawing is mostly off screen: the cave file spans 60000
        units and you work inside it a room at a time.

        The test is the standard one — read the six clip planes off the MVP,
        and for each plane check the box corner furthest along its normal. If
        even that corner is behind the plane the whole box is. It is done for
        every object in one array operation rather than per object, because
        per-object numpy would cost more than the draw calls it saves.

        Boxes are padded by a little of the camera distance: point markers and
        the like are drawn at a screen-relative size around a box that may be
        a single point, and clipping those at the frame edge is worse than
        drawing a few objects that turn out to contribute nothing.
        """
        if not objects:
            return objects
        bounds = [obj.mesh.bounds() if obj.mesh_ready else None
                  for obj in objects]
        boxes = [(i, b) for i, b in enumerate(bounds) if b is not None]
        if not boxes:
            return objects              # nothing to judge them on: draw them
        m = np.asarray(mvp, dtype=np.float64)
        planes = np.array([m[3] + m[0], m[3] - m[0],
                           m[3] + m[1], m[3] - m[1],
                           m[3] + m[2], m[3] - m[2]])
        pad = abs(getattr(self.camera, "distance", 0.0)) * 0.02 + 1e-6
        mins = np.array([b[0] for _, b in boxes], float) - pad
        maxs = np.array([b[1] for _, b in boxes], float) + pad
        normals, offsets = planes[:, :3], planes[:, 3]
        # the corner furthest along each plane normal, per object per plane
        corner = np.where(normals[None, :, :] > 0,
                          maxs[:, None, :], mins[:, None, :])
        inside = ((corner * normals[None, :, :]).sum(-1)
                  + offsets >= 0).all(axis=1)
        # keep the incoming order: it is the draw order, and coincident
        # surfaces and translucency both depend on it
        dropped = {i for (i, _), ok in zip(boxes, inside) if not ok
                   and getattr(objects[i], "id", None) not in keep}
        return [obj for i, obj in enumerate(objects) if i not in dropped]

    def _uloc(self, prog: int, name: str) -> int:
        """A uniform's location, looked up once per program.

        `glGetUniformLocation` is a string lookup inside the driver, and
        through PyOpenGL it costs a ctypes round trip on top. Called from the
        per-object draw loop it was the largest single line item in the
        profile: a 5900-object scene spent about a third of every frame asking
        the driver where `uColor` lives. Locations are fixed for the life of a
        linked program, so ask once. -1 (no such uniform, usually optimised
        out) caches like any other answer.
        """
        key = (prog, name)
        loc = self._uloc_cache.get(key)
        if loc is None:
            loc = GL.glGetUniformLocation(prog, name)
            self._uloc_cache[key] = loc
        return loc

    def _as_f32(self, matrix):
        """The matrix as float32, the same array each time it is asked of
        the same one this frame, so `_set_mvp` can tell it is the one in
        place: a fresh copy per batch sent the camera to the card a few
        hundred times a frame."""
        kept = self._f32_kept.get(id(matrix))
        if kept is None or kept[0] is not matrix:
            kept = (matrix, np.asarray(matrix, np.float32))
            self._f32_kept[id(matrix)] = kept
        return kept[1]

    def _anchored(self, matrix, anchor):
        """`anchored`, the unanchored case shared (see `_as_f32`)."""
        return (self._as_f32(matrix) if anchor is None
                else anchored(matrix, anchor))

    def _set_draft_uniforms(self, view):
        """Pull direction and parting plane for the draft analysis."""
        prog = self._mesh_prog
        to_world = np.linalg.inv(np.asarray(view, np.float64))
        GL.glUniformMatrix4fv(self._uloc(prog, "uEyeToWorld"), 1,
                              GL.GL_TRUE, to_world.astype(np.float32))
        pull = np.asarray(self.draft_pull, np.float64)
        pull = pull / max(float(np.linalg.norm(pull)), 1e-12)
        GL.glUniform3f(self._uloc(prog, "uPull"), *map(float, pull))
        parting = self.draft_parting
        GL.glUniform1i(self._uloc(prog, "uParting"),
                       0 if parting is None else 1)
        GL.glUniform3f(self._uloc(prog, "uPartAt"),
                       *map(float, parting if parting is not None
                            else (0.0, 0.0, 0.0)))

    def _set_mvp(self, prog: int, mvp):
        """Upload uMVP, unless this very matrix is already the one in place.

        Every object's edges were re-sending the same camera matrix — 5900
        uploads of 16 identical floats per frame, each one a trip through
        PyOpenGL's array marshalling. Matrices are built fresh per frame and
        never written into afterwards, so object identity is enough to tell
        "the same matrix" from "a new one"; keeping a reference to the one we
        uploaded stops its id being recycled underneath us.
        """
        if self._mvp_state.get(prog) is mvp:
            return
        GL.glUniformMatrix4fv(self._uloc(prog, "uMVP"), 1, GL.GL_TRUE, mvp)
        self._mvp_state[prog] = mvp

    def _set_view(self, prog: int, view):
        """uView, cached the way uMVP is.

        It moved out of the once-per-frame block when far geometry got
        anchors — lighting works in eye space, so the anchor has to be
        folded into this matrix too — and the identity check keeps it
        to one upload per frame while every object is near the origin.
        """
        key = (prog, "uView")
        if self._mvp_state.get(key) is view:
            return
        GL.glUniformMatrix4fv(self._uloc(prog, "uView"), 1, GL.GL_TRUE,
                              view)
        self._mvp_state[key] = view

    def _set_line_uniforms(self, mvp, color):
        self._use(self._line_prog)
        self._set_mvp(self._line_prog, mvp)
        self._set_color4(self._line_prog, color)

    def _reset_gl_state(self):
        """Forget what the context is believed to hold.

        The skips above are only sound while nothing else touches the state
        they shadow, and something else does: the QPainter overlays reset GL
        behind our back between frames. So the shadow lasts exactly one frame
        and every frame starts by assuming nothing. Uniform *locations* are
        not state and survive — those belong to the program.
        """
        self._mvp_state.clear()
        self._f32_kept.clear()
        self._bound_color.clear()
        self._bound_uniform.clear()
        self._bound_prog = -1
        self._bound_width = -1.0
        self._clips_wanted = None
        self._clips_held.clear()

    def _use(self, prog: int):
        """Bind a shader program, unless it is already the bound one, with
        the clip planes the object being drawn wants."""
        if self._bound_prog != prog:
            GL.glUseProgram(prog)
            self._bound_prog = prog
        wanted = self._clips_wanted
        if wanted is not None and prog in self._clips_held                 and self._clips_held[prog] is not wanted:
            self._upload_clips(prog, wanted)

    def _want_clips(self, clips):
        """Say which clip planes the next draws dot with. Each program gets
        them when it is next bound: a file far from home anchors every
        object apart, and setting all five programs for each of thousands
        of objects made a frame with a plane in it take a second."""
        self._clips_wanted = clips
        if self._bound_prog in self._clips_held:
            self._use(self._bound_prog)

    def _line_width(self, width: float):
        w = min(width, self._max_line_width)
        if w != self._bound_width:
            GL.glLineWidth(w)
            self._bound_width = w

    def _set_uniform(self, prog: int, name: str, setter, *values):
        """Set a scalar uniform, unless it already holds those values."""
        key = (prog, name)
        if self._bound_uniform.get(key) == values:
            return
        setter(self._uloc(prog, name), *values)
        self._bound_uniform[key] = values

    def _set_color4(self, prog: int, color):
        """Set a program's uColor, unless it already holds that colour.

        Objects are drawn in scene order and a drawing is mostly runs of
        objects on the same layer, so consecutive objects usually share a
        colour — this skips most of the uploads for the cost of a tuple
        compare.
        """
        c = tuple(color)
        if self._bound_color.get(prog) == c:
            return
        GL.glUniform4f(self._uloc(prog, "uColor"), *c)
        self._bound_color[prog] = c

    def _draw_lines(self, batch: _LineBatch, mvp, color, width=1.0):
        if not batch or batch.count < 2:
            return
        wide = batch.wide()
        self._draw_wide(wide.vao, wide.count, mvp, color, width)

    def _texture_for(self, path: str, image_data: bytes | None = None):
        if image_data is None:
            cache_key = path
        else:
            cache_key = ("embedded", _image_digest(image_data))
        entry = self._image_textures.get(cache_key)
        if entry is not None:
            return entry
        from PySide6.QtGui import QImage
        img = _read_texture_image(path, image_data,
                                  int(GL.glGetIntegerv(GL.GL_MAX_TEXTURE_SIZE)))
        if img.isNull():
            self._image_textures[cache_key] = (0, 1.0)
            return self._image_textures[cache_key]
        img = img.convertToFormat(QImage.Format.Format_RGBA8888)
        img = img.mirrored(False, True)
        tex = GL.glGenTextures(1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, tex)
        ptr = img.constBits()
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA, img.width(),
                        img.height(), 0, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE,
                        bytes(ptr))
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER,
                           GL.GL_LINEAR)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER,
                           GL.GL_LINEAR)
        aspect = img.width() / max(img.height(), 1)
        self._image_textures[cache_key] = (tex, aspect)
        return self._image_textures[cache_key]

    def _draw_image_planes(self, mvp):
        """Pictures in the model, drawn after the objects and depth-tested.

        Drawn first, with depth writes off, a picture was an underlay: any
        surface behind it painted over it, so a graphic hung a few millimetres
        in front of a wall could not be seen at all. Drawn after, the wall
        loses and whatever stands in front of the picture still hides it. The
        picture sits a hair back in depth (see _draw_pictures), so a curve
        traced on its own plane still shows on top of it.
        """
        GL.glEnable(GL.GL_DEPTH_TEST)
        from ..core.picture import PictureShape
        pictures = [obj.shape for obj in self._shown_here()
                    if obj.kind == "picture"]
        if self._ghost_picture is not None:
            pictures.append(PictureShape(self._ghost_picture))
        self._draw_pictures(pictures, mvp)

    def detail_pictures(self, detail) -> list:
        """The model's pictures a detail shows, an orthophoto first of all."""
        left_out = detail.left_out(self.scene)
        return [obj.shape for obj in self.scene.visible_objects()
                if obj.kind == "picture" and obj.id not in left_out]

    def draw_detail_pictures(self, detail, mvp64, depth_test: bool = True):
        """A detail's pictures through its own camera. Without a depth test
        they lie under whatever is drawn next, as a hidden-line view needs."""
        pictures = self.detail_pictures(detail)
        if not pictures:
            return
        anchor = view_anchor(detail.target)
        old = self._frame_anchor
        self._frame_anchor = anchor
        try:
            if depth_test:
                GL.glEnable(GL.GL_DEPTH_TEST)
                GL.glDepthFunc(GL.GL_LEQUAL)
            else:
                GL.glDisable(GL.GL_DEPTH_TEST)
            self._draw_pictures(pictures, anchored(mvp64, anchor))
        finally:
            self._frame_anchor = old
            GL.glDepthFunc(GL.GL_LESS)
            GL.glEnable(GL.GL_DEPTH_TEST)

    def _draw_pictures(self, pictures, mvp):
        """Draw already-resolved picture shapes in the caller's space."""
        if not pictures:
            return
        for picture in pictures:
            plane = picture.plane
            tex, _ = self._texture_for(
                plane.get("path", ""), plane.get("image_data"))
            if not tex:
                continue
            indices = picture.triangles.ravel()
            quad = np.column_stack((
                rebased(picture.vertices, self._frame_anchor)[indices],
                picture.uv[indices])).astype(np.float32)
            self._use(self._tex_prog)
            GL.glUniformMatrix4fv(
                self._uloc(self._tex_prog, "uMVP"), 1,
                GL.GL_TRUE, mvp)
            GL.glUniform1f(
                self._uloc(self._tex_prog, "uAlpha"),
                float(plane.get("alpha", 1.0)))
            GL.glActiveTexture(GL.GL_TEXTURE0)
            GL.glBindTexture(GL.GL_TEXTURE_2D, tex)
            GL.glUniform1i(
                self._uloc(self._tex_prog, "uTex"), 0)
            GL.glBindVertexArray(self._tex_vao)
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self._tex_vbo)
            GL.glBufferData(GL.GL_ARRAY_BUFFER, quad.nbytes, quad,
                            GL.GL_DYNAMIC_DRAW)
            GL.glDepthMask(False)
            GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
            GL.glPolygonOffset(1.0, 1.0)
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, len(quad))
            GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
            GL.glDepthMask(True)

    def _draw_grid(self, mvp):
        # Grid geometry lives in plane-local XY, so the cplane's basis is
        # this pass's anchor: folded in float64 before the cast, or a
        # construction plane out at survey coordinates swims like the
        # meshes used to.
        mvp = np.asarray(mvp, np.float64)
        plane = self.cplane
        if self._face_from is not None and plane is self._face_cplane:
            plane = self._face_from         # drawing on a face moves no grid
        if not plane.is_world_xy():
            mvp = mvp @ plane.basis_matrix()
        mvp = mvp.astype(np.float32)
        # Drawn first, on a cleared buffer, and writing no depth, so testing
        # depth could only ever turn it away, as it did a grid clamped to
        # the back of a parallel view's slab (see _paint_frame).
        GL.glDisable(GL.GL_DEPTH_TEST)
        light = self.display_mode in PLASTER_MODES
        self._draw_lines(self._grid["minor"], mvp, theme.PLASTER_GRID_MINOR
                         if light else theme.GRID_MINOR)
        self._draw_lines(self._grid["major"], mvp, theme.PLASTER_GRID_MAJOR
                         if light else theme.GRID_MAJOR)
        if self.grid_axes_visible:
            self._draw_lines(self._grid["axis_x"], mvp, theme.GRID_AXIS_X)
            self._draw_lines(self._grid["axis_y"], mvp, theme.GRID_AXIS_Y)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def set_cplane(self, cplane):
        self.cplane = cplane
        # World is how the choice is handed back: a pane asked to draw on the
        # world plane has no plane of its own to protect, so the next named
        # view it is put into names one for it again.
        self._own_cplane = not cplane.is_world_xy()
        self.update()

    # shapes with at least this many faces mesh in the background
    ASYNC_FACE_COUNT = 48

    # Vertices past which a mesh goes to the background too. Shading one
    # costs about 0.8us a vertex, so this is roughly a frame: below it the
    # round trip, and the box standing in meanwhile, cost more than just
    # building the thing. On the cave file it defers 48 of 182 meshes and
    # moves 24 of their 25 seconds off the thread that draws.
    ASYNC_MESH_VERTICES = 20_000

    def _layer_linetypes(self) -> dict:
        """Every layer's dash style, by id.

        A drawing is thousands of objects over a few dozen layers, so
        resolving "ByLayer" per object asked for the same handful of answers
        once per object per frame. Built fresh each pass rather than kept
        between them: there are two orders of magnitude fewer layers than
        objects, so rebuilding costs nothing, and a map that cannot go stale
        needs no invalidating. There is nothing to hang invalidation off in
        any case — `LayerManager.set_linetype` mutates the layer without
        notifying the scene, so `scene.revision` does not move.
        """
        return {lay.id: lay.linetype for lay in self.scene.layers.all()}

    def _effective_linetype(self, obj, layer_types: dict | None = None) -> str:
        """The object's dash style, resolving 'ByLayer' against its layer.

        `layer_types` is `_layer_linetypes()`, passed in by callers looping
        over the scene; without it the layer is fetched per call.
        """
        if layer_types is None:
            layer_types = self._layer_linetypes()
        return _lt.resolve(getattr(obj, "linetype", "ByLayer"),
                           layer_types.get(obj.layer_id) or "Continuous")

    def _centres_for(self, objects):
        """(centres, valid) for `objects`, a row each and in their order.

        Cached against the mesh the centre was read from, so an orbit reuses
        it and a remesh cannot: a new mesh is a new uid. Objects with nothing
        meshed yet keep a row, zeroed and marked invalid, so the rows still
        line up with the list that was asked about.
        """
        cache = self._centre_cache
        centres = np.zeros((len(objects), 3))
        valid = np.zeros(len(objects), bool)
        for i, obj in enumerate(objects):
            if not obj.mesh_ready:
                continue
            mesh = obj.mesh
            centre = cache.get(mesh.uid)
            if centre is None:
                b = mesh.bounds()
                if b is None:
                    continue
                centre = (np.asarray(b[0], float)
                          + np.asarray(b[1], float)) / 2
                cache[mesh.uid] = centre
            centres[i] = centre
            valid[i] = True
        return centres, valid

    def _drop_gpu_cache(self):
        """Throw away every vertex array, as after the context is destroyed.

        The arrays went with the context and must not be deleted by name, but
        the shared buffers under them are reference counted and their claims
        have to be handed back. The next reconcile rebuilds from nothing,
        which is why it must not be skipped as unchanged.
        """
        for gpu in self._gpu.values():
            gpu.forget()
        self._gpu = {}
        for batch in self._batches.values():
            batch.gpu.forget()
        self._batches = {}
        self._gpu_synced = None

    def _visible_layers(self) -> tuple:
        """The ids of the layers that are switched on.

        Part of the sync key for the same reason `_layer_linetypes` is:
        `LayerTable.set_visible` replaces the layer without telling the
        scene, so `scene.revision` does not move. Drawing could live with
        that, because it re-reads visibility every frame anyway. Uploading
        cannot — buffers are released when a layer goes off, and a key that
        sat still when it came back on would leave it blank.
        """
        return tuple(lay.id for lay in self.scene.layers.all() if lay.visible)

    def _gpu_candidates(self) -> list:
        """The objects worth building buffers for: the ones that get drawn.

        Not `scene.all()`. A drawing is opened with most of it switched off
        — 65,000 objects over three ticked layers in the report — and
        meshing and uploading the rest is work for geometry that no draw
        loop will ever reach (GitHub #5). A hidden-object pick needs the
        offered objects too, while retaining the visible objects' buffers.
        """
        return self.scene.drawable_objects()

    # -- the model, kept while a command only moves its overlays ------------

    def _scene_cache_key(self, mvp64, view, w, h):
        """What the model part of a frame depends on, or None when this
        frame should not use a kept one.

        Only while a command waits for a point, the one time every mouse
        move asks for a frame and nothing but the rubber band and the snap
        marker has changed. Anything the model's own drawing reads is in
        the key, so a changed scene, view, selection or look draws afresh;
        an object still lighting up, a mesh still on its way, a picture
        being placed or objects a Move or Rotate carries draws every frame
        as before.
        """
        if (not self.point_mode or not self._scene_cache_ok
                or self._flashes or self._tess_pending
                or self._ghost_picture is not None
                or self._target is not None or self._live_preview()):
            return None
        sel = self.selection
        return (w, h, self.devicePixelRatioF(), self.cut_key,
                np.asarray(mvp64, np.float64).tobytes(),
                np.asarray(view, np.float64).tobytes(),
                self.display_mode, self.grid_visible, self.grid_axes_visible,
                self._iso_override, self._edge_override,
                self.shows_ambient_occlusion(), repr(self.background),
                self._gpu_sync_key(), tuple(self.scene.layers.all()),
                _selection_signature(sel), self._choice_hover,
                getattr(sel, "joint_lit", None),
                getattr(sel, "clashes", None))

    def _scene_cached(self, key) -> bool:
        """Put the kept model on screen, colour and depth, if it is the one
        `key` describes; False to draw it."""
        held = self._scene_fbo
        if key is None or held is None or self._scene_key != key:
            return False
        fbo, _c, _d, pw, ph = held
        target = self.defaultFramebufferObject()
        GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, fbo)
        GL.glBindFramebuffer(GL.GL_DRAW_FRAMEBUFFER, target)
        GL.glBlitFramebuffer(0, 0, pw, ph, 0, 0, pw, ph,
                             GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT
                             | GL.GL_STENCIL_BUFFER_BIT, GL.GL_NEAREST)
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, target)
        if GL.glGetError() != GL.GL_NO_ERROR:
            self._drop_scene_cache(for_good=True)
            return False
        return True

    def _keep_scene(self, key):
        """Copy the model just drawn aside, for the frames after it."""
        if key is None:
            self._scene_key = None
            return
        vp = [int(v) for v in GL.glGetIntegerv(GL.GL_VIEWPORT)]
        pw, ph = vp[2], vp[3]
        held = self._scene_fbo
        if held is None or tuple(held[3:]) != (pw, ph):
            self._drop_scene_cache()
            fbo = int(GL.glGenFramebuffers(1))
            colour = int(GL.glGenRenderbuffers(1))
            depth = int(GL.glGenRenderbuffers(1))
            GL.glBindRenderbuffer(GL.GL_RENDERBUFFER, colour)
            GL.glRenderbufferStorage(GL.GL_RENDERBUFFER, GL.GL_RGBA8, pw, ph)
            GL.glBindRenderbuffer(GL.GL_RENDERBUFFER, depth)
            GL.glRenderbufferStorage(GL.GL_RENDERBUFFER,
                                     GL.GL_DEPTH24_STENCIL8, pw, ph)
            GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, fbo)
            GL.glFramebufferRenderbuffer(GL.GL_FRAMEBUFFER,
                                         GL.GL_COLOR_ATTACHMENT0,
                                         GL.GL_RENDERBUFFER, colour)
            GL.glFramebufferRenderbuffer(GL.GL_FRAMEBUFFER,
                                         GL.GL_DEPTH_STENCIL_ATTACHMENT,
                                         GL.GL_RENDERBUFFER, depth)
            done = (GL.glCheckFramebufferStatus(GL.GL_FRAMEBUFFER)
                    == GL.GL_FRAMEBUFFER_COMPLETE)
            GL.glBindFramebuffer(GL.GL_FRAMEBUFFER,
                                 self.defaultFramebufferObject())
            self._scene_fbo = (fbo, colour, depth, pw, ph)
            if not done:
                self._drop_scene_cache(for_good=True)
                return
        fbo = self._scene_fbo[0]
        source = self.defaultFramebufferObject()
        GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, source)
        GL.glBindFramebuffer(GL.GL_DRAW_FRAMEBUFFER, fbo)
        GL.glBlitFramebuffer(0, 0, pw, ph, 0, 0, pw, ph,
                             GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT
                             | GL.GL_STENCIL_BUFFER_BIT, GL.GL_NEAREST)
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, source)
        if GL.glGetError() != GL.GL_NO_ERROR:
            # a context whose own buffer this cannot copy, as a multisampled
            # one: drawn every frame, as before
            self._drop_scene_cache(for_good=True)
            return
        self._scene_key = key

    def _drop_scene_cache(self, for_good: bool = False):
        held, self._scene_fbo, self._scene_key = self._scene_fbo, None, None
        if for_good:
            self._scene_cache_ok = False
        if held is not None:
            try:
                GL.glDeleteFramebuffers(1, [held[0]])
                GL.glDeleteRenderbuffers(2, [held[1], held[2]])
            except Exception:                                   # noqa: BLE001
                pass

    def _gpu_sync_key(self) -> tuple:
        """Everything the reconcile below reads, so it can be skipped when
        none of it has moved. A temporary pick moves no scene revision.
        See `_sync_gpu`."""
        return (self.scene.revision, self._tess_epoch,
                self._layer_linetypes(), self._visible_layers(),
                self.scene.showing_only)

    def _sync_gpu(self):
        """Reconcile the GPU cache against the scene: buffers for what is new,
        rebuilt for what changed linetype, freed for what has gone.

        This is thousands of objects of Python bookkeeping on a real drawing,
        and paintGL calls it every frame — four times over in the quad layout.
        So it is skipped when nothing it reads has moved. Five things can
        move it, and only the first is obvious:

        - the scene itself, which is what `revision` is for;
        - a layer's linetype, edited without notifying the scene, so the
          revision stays put while every object on it needs new dashes;
        - a layer being switched on or off, edited the same silent way, which
          changes which objects deserve buffers at all;
        - a background tessellation finishing, which makes an object drawable
          with no change to the scene at all;
        - a temporary pick offering hidden objects without editing them.
        """
        _flush_buffer_deletes()
        key = self._gpu_sync_key()
        if self._gpu_synced == key:
            return
        self._gpu_synced = key
        layer_types = key[2]
        group = _current_share_group()
        # What each object is drawn from is the same in every pane: the
        # first one asks them all, the others only look at the answer.
        said = self.scene.pane_work.get("sync")
        if said is not None and said[0] == (key[0], *key[2:],
                                            SceneObject.geometry_epoch):
            _key, rows, live, live_meshes = said
            for oid, mesh, uid, lt_name in rows:
                gpu = self._gpu.get(oid)
                if (gpu is None or gpu.mesh_key != uid
                        or gpu.dash_key != lt_name):
                    self._make_gpu(oid, gpu, mesh, lt_name, group)
            self._tess_pending.clear()
            self._drop_gone(live, live_meshes)
            return
        live = set()
        live_meshes = set()
        styles = {}
        rows = []
        for obj in self._gpu_candidates():
            live.add(obj.id)
            gpu = self._gpu.get(obj.id)
            if not obj.mesh_ready and self._schedule_tess(obj):
                # What was drawn stays drawn until its replacement is meshed:
                # a gumball drag rebuilding a big polysurface on every move
                # would otherwise show nothing but its box the whole time.
                if gpu is not None:
                    live_meshes.add(gpu.mesh_key)
                continue
            if self._tess_pending:
                self._tess_pending.pop(obj.id, None)
            mesh = obj.mesh
            live_meshes.add(mesh.uid)
            style = (getattr(obj, "linetype", "ByLayer"), obj.layer_id)
            lt_name = styles.get(style)
            if lt_name is None:
                lt_name = styles[style] = self._effective_linetype(
                    obj, layer_types)
            rows.append((obj.id, mesh, mesh.uid, lt_name))
            if (gpu is None or gpu.mesh_key != mesh.uid
                    or gpu.dash_key != lt_name):
                self._make_gpu(obj.id, gpu, mesh, lt_name, group)
        if len(rows) == len(live):              # none is still being meshed
            self.scene.pane_work["sync"] = (
                (key[0], *key[2:], SceneObject.geometry_epoch), rows, live,
                live_meshes)
        self._drop_gone(live, live_meshes)

    def _make_gpu(self, oid, stale, mesh, lt_name, group):
        """An object's entry for `mesh`, in place of its `stale` one."""
        said = mesh.__dict__.get("_lazy_gpu")
        known = (said is not None and said["mesh_key"] == mesh.uid
                 and said["dash_key"] == lt_name)
        if known or _batchable(mesh, lt_name):
            self._gpu[oid] = _GpuObject.lazy_for(
                mesh, lt_name, group, said if known else None)
        else:
            dash = ((_lt.pattern_for(lt_name), 1.0)
                    if lt_name != "Continuous" else None)
            self._gpu[oid] = _GpuObject(mesh, dash=dash, dash_key=lt_name)
        if not known:
            self._warm_pick_index(mesh)
        if stale is not None:
            # after: a moved copy takes over the buffers it shares
            stale.release()

    def _drop_gone(self, live, live_meshes):
        """Give back what is held for objects no longer in `live`."""
        for dead in set(self._gpu) - live:
            self._gpu[dead].release()
            del self._gpu[dead]
        for dead in set(self._tess_pending) - live:
            del self._tess_pending[dead]
        # Every remesh mints a uid, so the centres of the meshes that went
        # are dropped here rather than accumulating for the session.
        if len(self._centre_cache) != len(live_meshes):
            self._centre_cache = {uid: c for uid, c
                                  in self._centre_cache.items()
                                  if uid in live_meshes}

    def _worker_pool(self):
        if self._tess_pool is None:
            from concurrent.futures import ThreadPoolExecutor
            self._tess_pool = ThreadPoolExecutor(
                max_workers=3, thread_name_prefix="byrd-tess")
        return self._tess_pool

    def _warm_pick_index(self, mesh):
        """Build a big mesh's pick indexes now, off the thread that clicks.

        Indexing costs about a second per million primitives. Spent on the
        click that needs it, that is exactly the freeze the index exists to
        remove — and the first thing anyone does with a model they have just
        opened is click on it. So it happens when the mesh first reaches the
        screen, while they are still looking at it.

        Racing the click is harmless: both sides would build the same index
        and one would simply be discarded.
        """
        if (len(mesh.triangles) < spatial.MIN_PRIMITIVES
                and len(mesh.local_edges) < spatial.MIN_PRIMITIVES):
            return                         # most of a drawing, and never worth

        def work():
            try:
                mesh.triangle_index()
                mesh.segment_index()
            except Exception:              # noqa: BLE001
                pass                       # picking still works, just slower
        self._worker_pool().submit(work)

    def _schedule_tess(self, obj) -> bool:
        """Queue heavy tessellation on a worker; True while pending.

        Pending is per shape, not per object: edit something while its mesh
        is still being built and the work in flight is for geometry that no
        longer exists. Taken as "already in hand" it would strand the object
        — nobody meshes what replaced it, and the box drawn in the meantime
        stays where the old shape was. Holding the shape itself keeps the
        `is` honest; an address on its own would get recycled.
        """
        pending = self._tess_pending.get(obj.id)
        if pending is not None and pending[0] is obj.shape:
            return True
        if getattr(self.selection, "rebuilding", None) == obj.id:
            # A gumball drag rebuilds it on every move: meshed in the
            # background it would never catch up, and the drag would show
            # nothing happening until the button came up.
            return False
        if getattr(obj, "block_member", None) is not None:
            found = self.scene.instance_base(obj)
            if (found is not None
                    and self.scene.block_meshes.get(found[0]) is not None):
                return False      # its definition's mesh, moved: instant
        from ..core.mesh import MeshShape
        from ..core.pointcloud import PointCloudShape
        if isinstance(obj.shape, PointCloudShape):
            return False          # its display is its arrays: no work to defer
        try:
            from ..core import geometry as g
            if isinstance(obj.shape, MeshShape):
                # Arriving as a mesh is not the same as arriving ready to
                # draw. Rhino's own vertex normals are deliberately not read
                # — 36us each is 239 seconds for one survey scan — so the
                # shading is worked out from the geometry here instead, and
                # welding and shading 6.6 million vertices takes ten of them.
                # Small meshes really do convert instantly, which is why this
                # was skipped for all of them.
                if len(obj.shape.vertices) < self.ASYNC_MESH_VERTICES:
                    return False
            else:
                n = 0
                for _ in g.faces_of(obj.shape):
                    n += 1
                    if n >= self.ASYNC_FACE_COUNT:
                        break
                if n < self.ASYNC_FACE_COUNT:
                    return False
            mn, mx = obj.bbox()
        except Exception:                                  # noqa: BLE001
            return False
        self._tess_pending[obj.id] = (obj.shape, _bbox_segments(mn, mx))

        post = poster(self)

        def work(target=obj):
            try:
                target.mesh                # locks per shape, sets _mesh
            except Exception:              # noqa: BLE001
                pass
            post(lambda view: view._on_tess_done())

        self._worker_pool().submit(work)
        return True

    def meshing(self) -> bool:
        """Whether objects meshed in the background are still drawn as
        their boxes: until they are done, and the frame after."""
        return bool(self._tess_pending)

    def _on_tess_done(self):
        # A mesh arriving is invisible to scene.revision, so say so plainly
        # or the next reconcile is skipped and the object stays a box.
        self._tess_epoch += 1
        self.update()

    def _refresh_camera_bounds(self):
        """Tell the camera what the drawing spans, so the clip planes wrap
        the model instead of the zoom (GitHub #5).

        Recomputed only when something changed: the bbox sweep is a Python
        loop over every visible object, which at cave-file scale is too dear
        to pay per frame. The grid rides along because it is drawn with the
        same projection — a far plane snug around a small model would
        otherwise crop the grid it sits on. It stretches only the far
        plane, though: the near plane is set by the drawing alone
        (`drawing_bounds`), or a grid at the world's origin would clip a
        georeferenced model away as soon as it was zoomed in on.
        """
        key = (self.scene.revision, self.scene.showing_only,
               self._grid_params, self.grid_visible,
               self.shows_ambient_occlusion())
        if self._cam_bounds_key == key:
            return
        self._cam_bounds_key = key
        boxes = self.scene.drawn_boxes()
        self.camera.object_boxes = boxes
        box = (None if not len(boxes) else
               (tuple(boxes[:, 0].min(axis=0)), tuple(boxes[:, 1].max(axis=0))))
        self.camera.drawing_bounds = box
        if self.grid_visible:
            extent = float(self._grid_params[0])
            grid = ((-extent, -extent, 0.0), (extent, extent, 0.0))
            if box is None:
                box = grid
            else:
                box = (tuple(min(a, b) for a, b in zip(box[0], grid[0])),
                       tuple(max(a, b) for a, b in zip(box[1], grid[1])))
        ground = self._ground_rect()
        if ground is not None and box is not None                 and self.shows_ambient_occlusion():
            # The far plane has to clear the occlusion's ground, or it cuts
            # the ground off where depth is too coarse to shade, and the cut
            # shows as a dark line along the horizon.
            x0, x1, y0, y1, z = ground
            box = (tuple(min(a, b) for a, b in zip(box[0], (x0, y0, z))),
                   tuple(max(a, b) for a, b in zip(box[1], (x1, y1, z))))
        self.camera.scene_bounds = box

    def _curvature_range(self) -> float:
        """95th percentile of |curvature| across visible meshes (cached)."""
        rev = (self.scene.revision, self.scene.showing_only)
        cached = getattr(self, "_curv_range_cache", None)
        if cached is not None and cached[0] == rev:
            return cached[1]
        vals = []
        for obj in self.scene.visible_objects():
            c = obj.mesh.curvature
            if len(c):
                vals.append(np.abs(c))
        rng = 1.0
        if vals:
            allv = np.concatenate(vals)
            nz = allv[allv > 1e-9]
            if len(nz):
                rng = float(np.percentile(nz, 95))
        self._curv_range_cache = (rev, max(rng, 1e-9))
        return self._curv_range_cache[1]

    def _drawn_objects(self, hidden_layers=(), hidden_objects=()) -> list:
        """The objects a draw paints, front-most first: what is in sight,
        less what a detail leaves out, its layers and its own hidden
        objects. While a pick puts objects on show, a detail's own hidden
        ones are drawn, being what is on show."""
        # Hatches first, writing no depth until the last of them is down
        # (Viewport._lay_hatch_depth): among themselves the last drawn is
        # the one seen, so the higher draw order and then the layer higher
        # in the list go last. Everything else after them, so a line's
        # soft edge is blended over the hatch it lies on rather than over
        # the ground, where the hatch could no longer get under it and the
        # line came out ragged. There a higher draw_order is on top: with
        # GL_LESS the first-drawn wins coincident depth ties, so front-most
        # first. Stable, so the rest keep insertion order.
        layers = tuple(la.id for la in self.scene.layers.all())
        shown = self.scene.visible_objects()
        state = (self.scene.revision, SceneObject.look_epoch, layers)
        kept = self.scene.pane_work.get("drawn")
        if (kept is not None and kept[0] == state
                and len(kept[1]) == len(shown)
                and all(map(operator.is_, kept[1], shown))):
            objects = list(kept[2])
        else:
            place = {layer: i for i, layer in enumerate(layers)}

            def key(o):
                order = getattr(o, "draw_order", 0)
                if o.kind == "hatch":
                    return (0, order, -place.get(o.layer_id, 0))
                return (1, -order, 0)
            objects = sorted(shown, key=key)
            self.scene.pane_work["drawn"] = (state, shown, list(objects))
        elsewhere = self._elsewhere()
        if self._target is None:
            elsewhere = elsewhere | self._put_by_sections()
        if elsewhere:
            objects = [o for o in objects if o.id not in elsewhere]
        if hidden_layers:
            left_out = self.scene.layers.with_descendants(hidden_layers)
            objects = [o for o in objects if o.layer_id not in left_out]
        if hidden_objects and self.scene.showing_only is None:
            hidden = set(hidden_objects)
            objects = [o for o in objects if o.id not in hidden]
        return objects

    def _shown_here(self) -> list:
        """What can be seen, and so picked, from where you are: the objects
        in sight, less what the detail you are inside leaves out."""
        objects = self.scene.visible_objects()
        detail = (self.layout_view._entered() if self.space != "model"
                  else None)
        if detail is None:
            unseen = self._unseen(self.cut_key)
            return [o for o in objects if o.id not in unseen] \
                if unseen else objects
        out = detail.left_out(self.scene)
        return [o for o in objects if o.id not in out]

    def _elsewhere(self, view: str | None = None) -> frozenset:
        """The ids of what is drawn in sections that `view`, the one being
        drawn unless named, does not show."""
        view = self._view_drawn() if view is None else view
        key = (self.scene.revision, SceneObject.look_epoch)
        kept = getattr(self, "_elsewhere_kept", None)
        if kept is None or kept[0] != key:
            kept = self._elsewhere_kept = (key, {})
        if view not in kept[1]:
            kept[1][view] = _clipping.foreign_to(self.scene, view)
        return kept[1][view]

    def _unseen(self, view: str) -> frozenset:
        """`_elsewhere`, and the section this pane looks through, which is
        not drawn in its own view: nothing to pick or snap to."""
        out = self._elsewhere(view) | self._put_by_sections()
        return out if self.section is None else out | {self.section}

    def _draw_objects(self, mvp, view, mode_override=None,
                      light_background=False, hidden_layers=(),
                      hidden_objects=()):
        """Draw the scene. `hidden_layers` are left out on top of what is
        hidden anyway, with what is under them: a detail's own (#38).

        Cut by the clipping planes wherever it is drawn: a detail on a
        sheet is a view of the model too, and a section is the thing most
        worth putting on a sheet (#94)."""
        clips = self._clip_vectors()
        try:
            self._draw_objects_with_clips(mvp, view, clips, mode_override,
                                          light_background, hidden_layers,
                                          hidden_objects)
            self._draw_carried_origins(mvp, clips)
        finally:
            # Qt also draws in this context. Leaving clip distances enabled
            # after a failed upload makes its shaders' unwritten distances
            # undefined, so release them even when an object cannot draw.
            self._end_clips(clips)
            self._nudge_curves(False)

    def _draw_carried_origins(self, mvp, clips):
        """Where a transform command picked its objects up, as grey lines
        only, while they are carried to the cursor. From the batches the
        frame drew them with: one at a time, a plan of thousands took over
        a second a frame."""
        if not self.point_mode or not self._live_preview():
            return
        mvp = np.asarray(mvp, np.float64)
        for item in self._carried_items:
            gpu = (item.gpu if isinstance(item, _Batch)
                   else self._gpu.get(item.id))
            if gpu is None or not (gpu.line_count or gpu.thick_count):
                continue
            if clips:
                self._want_clips(anchored_clips(clips, gpu.anchor))
            self._draw_edges(gpu, self._anchored(mvp, gpu.anchor),
                             CARRIED_ORIGIN_COLOR, 1.0)

    @contextmanager
    def _into_detail(self, width: float, height: float, ratio: float,
                     scale_denom: float | None = None,
                     px_per_mm: float | None = None,
                     view: str | None = None):
        """Draw the model into a detail's picture rather than the pane.

        Whatever is measured in pixels while the model draws, a wide
        line's width and a cap's hatch, is measured against the picture
        being made, and a detail's is its own rectangle, or the raster a
        PDF makes of it, never the pane it sits in. See DrawTarget.
        """
        old = self._target
        self._target = DrawTarget(float(width), float(height), float(ratio),
                                  scale_denom, px_per_mm, view)
        try:
            yield
        finally:
            self._target = old

    def _draw_target(self) -> DrawTarget:
        """The picture being drawn into: a detail's, or the pane."""
        if self._target is not None:
            return self._target
        return DrawTarget(float(self.width()), float(self.height()),
                          self.devicePixelRatioF())

    def _target_size(self) -> tuple[float, float]:
        """The picture's width and height, in the pixels a line's width is
        given in. _draw_target without the pixel ratio, which is a call
        into Qt, since every wide line asks this."""
        if self._target is not None:
            return self._target.width, self._target.height
        return float(self.width()), float(self.height())

    def _cap_period(self, spacing_mm: float, ppu: float):
        """How far apart a cap's hatch lines fall, in model units, or None
        for no lines.

        A detail with a scale hatches its cut at the hatch's own spacing on
        the sheet, the way a hidden-line detail does and the way it prints.
        Anywhere else the spacing keeps to the screen, which is what a
        model view zooming in and out needs (section_caps.hatch_period).
        """
        scale = self._draw_target().scale_denom
        if scale:
            return float(spacing_mm) * float(scale) if spacing_mm > 0 \
                else None
        return _caps.hatch_period(spacing_mm, ppu)

    def _draw_objects_with_clips(self, mvp, view, clips, mode_override=None,
                                light_background=False, hidden_layers=(),
                                hidden_objects=()):
        # The matrices arrive float64 and stay that way until each
        # object's anchor is folded in: the fold is the whole fix for
        # far geometry swimming, and it only works before the cast.
        mvp = np.asarray(mvp, np.float64)
        view = np.asarray(view, np.float64)
        flat = self._as_f32(mvp)        # shared by all unanchored draws
        flat_view = self._as_f32(view)
        mode = mode_override or self.display_mode
        fill_alpha = {"shaded": 1.0, "ghosted": 0.35, "wireframe": 0.0,
                      "zebra": 1.0, "curvature": 1.0, "draft": 1.0,
                      "rendered": 1.0, "plaster": 1.0,
                      "plastercolor": 1.0}[mode]
        plaster = mode in PLASTER_MODES
        if plaster:
            light_background = True     # lines go dark on its light ground
        # On a sheet a colour is drawn as it is: the sheet is the drawing,
        # and a pale grey line or hatch is pale grey on it too. Only a
        # pane on a light ground darkens lines, to keep them visible.
        darken = light_background and self._target is None
        curv_range = self._curvature_range() if mode == "curvature" else 0.0
        # a sheet is the plot, and a plot has no isocurves
        show_isos = self.shows_isocurves(mode) and self._target is None
        show_edges = self.shows_edges(mode)
        live = self._live_preview()
        self._line_rank = self._line_ranks()
        # A locked layer greys what is on it, as a locked object is greyed.
        # Worked out once a frame over the layers, not once per object.
        layers = self.scene.layers
        locked_layers = {la.id for la in layers.all()
                         if layers.is_locked(la.id)}
        markers, objects, see_through, batched = self._frame_lists(
            hidden_layers, hidden_objects, live, mode, locked_layers, darken)
        clips_dirty = False           # True while anchored clips are bound
        for i in range(len(clips)):
            GL.glEnable(GL.GL_CLIP_DISTANCE0 + i)
        for prog in (self._mesh_prog, self._line_prog, self._thick_prog,
                     self._point_prog, self._marker_prog):
            self._set_clip_uniforms(prog, clips)
        self._clips_wanted = clips if clips else None
        # every frame from the same range: whatever drew before left it
        self._curves_nudged = None
        self._nudge_depth(0.0)
        if see_through:
            eye = np.asarray(self.camera.position, float)
            centres, valid = self._centres_for(see_through)
            order = _back_to_front(centres, valid, eye)
            see_through = [see_through[i] for i in order]
        if mode == "rendered":
            # before culling: an object above the frustum can still stamp a
            # shadow that is inside it
            self._draw_ground_shadow(mvp, objects + see_through)
        # Clipping planes re-express themselves around anchored objects as
        # the loop goes, and rendered mode has its materials, so those
        # frames draw an object at a time.
        single = objects + see_through
        objects = batched + see_through
        self._carried_items = [
            o for o in objects
            if (o.look[7] if isinstance(o, _Batch) else o.id in live)
        ] if live else []
        objects = self._cull(mvp, objects, keep=live)
        ghost_depth = mode == "ghosted"
        if ghost_depth:
            self._lay_ghost_depth(objects, mvp, view, clips, live)
        self._clouds_in_frame = False
        max_level = self._cloud_budget(
            [o for o in objects if not isinstance(o, _Batch)])
        # Uniform state belongs to the program, not the draw call. The
        # display-mode uniforms are the same for every object in the
        # frame, so they are set once here; the matrices moved into the
        # loop when anchors arrived, where _set_mvp still collapses
        # them to one upload per frame while everything is near home.
        self._use(self._mesh_prog)
        GL.glUniform1i(self._uloc(self._mesh_prog, "uZebra"),
                       1 if mode == "zebra" else 0)
        GL.glUniform1i(self._uloc(self._mesh_prog, "uDraft"),
                       1 if mode == "draft" else 0)
        GL.glUniform1f(self._uloc(self._mesh_prog, "uDraftCos"),
                       math.sin(math.radians(self.draft_angle)))
        if mode == "draft":
            self._set_draft_uniforms(view)
        GL.glUniform1f(self._uloc(self._mesh_prog, "uCurvRange"), curv_range)
        GL.glUniform1i(self._uloc(self._mesh_prog, "uRendered"),
                       1 if mode == "rendered" else 0)
        GL.glUniform1i(self._uloc(self._mesh_prog, "uPlaster"),
                       1 if plaster else 0)
        from ..core.dimension import DimensionShape
        from ..core.level import LevelShape
        from ..core.text_object import TextShape
        behind = []          # what is selected, to be shown where it is hidden
        hatch_fills = []     # their depth, laid once the hatches are down
        for obj in objects:
            if hatch_fills and obj.kind != "hatch":
                self._lay_hatch_depth(hatch_fills, clips)
                hatch_fills = []
                clips_dirty = False
            if isinstance(obj, _Batch):
                self._draw_batch(obj, mvp, view, fill_alpha,
                                 show_edges, show_isos, clips, hatch_fills,
                                 behind, live)
                clips_dirty = bool(clips) and (obj.gpu.anchor is not None
                                               or obj.id is not None)
                continue
            if obj.clip_plane is not None and (self._target is not None
                                               or obj.id == self.section):
                # A sheet shows what a plane cut, not the plane: it is a
                # tool for the model, the way a section line is not drawn
                # on the section it makes.
                continue
            gpu = self._gpu.get(obj.id)
            if gpu is None:
                entry = self._tess_pending.get(obj.id)
                pend = entry[1] if entry is not None else None
                if pend is not None and len(pend):
                    self._preview.update(pend)
                    self._draw_lines(self._preview, flat,
                                     (*self.scene.color_of(obj), 0.5))
                continue
            if gpu.tri_count:
                self._nudge_curves(False)
            model = live.get(obj.id)
            if model is not None:
                omvp, oview, oclips = carried(mvp, view, clips, gpu.anchor,
                                              model)
            else:
                omvp = (flat if gpu.anchor is None
                        else anchored(mvp, gpu.anchor))
                oview = flat_view if gpu.anchor is None \
                    else anchored(view, gpu.anchor)
                oclips = anchored_clips(clips, gpu.anchor)
            moved = gpu.anchor is not None or model is not None
            if clips and (moved or clips_dirty):
                # The GPU dots the planes with the rebased pos, so an
                # anchored object needs them re-expressed around its
                # anchor, and the next unanchored one needs them back.
                self._want_clips(oclips)
                clips_dirty = moved
            if obj.clip_plane is not None and clips:
                # the plane makes the cut, so it never cuts itself
                own = self._own_clips(obj)
                if own:
                    # kept in place, since its clip distance stays enabled
                    keep_all = np.array([0, 0, 0, 1], np.float32)
                    oclips = anchored_clips(
                        [keep_all if any(np.allclose(c, e, atol=1e-5)
                                         for e in own) else c
                         for c in clips], gpu.anchor)
                    self._want_clips(oclips)
                    clips_dirty = True
            selected = self._looks_selected(obj.id)
            gold = self._selection_color(obj.id) if selected else None
            color = gold if selected else self.scene.color_of(obj)
            lit = self._flash_amount(obj.id)
            if lit:
                color = tuple(c + (f - c) * lit
                              for c, f in zip(color, theme.CHANGE_FLASH))
            locked = obj.locked or obj.layer_id in locked_layers
            if locked and not selected:
                grey = (color[0] + color[1] + color[2]) / 3 * 0.55 + 0.18
                color = (grey, grey, grey)
            if getattr(gpu, "cloud_count", 0):
                self._draw_cloud(gpu, obj, omvp, color, selected, max_level)
                continue
            line_color = color
            surface = color
            hatch_ground = None
            own_ink = False
            if obj.kind == "hatch" and not selected:
                # A hatch is drawn in its layer's hatch colour, or its own;
                # ink is the drawing's, and on a dark model the object's
                # colour stands for it, as it does for every other line.
                ink, hatch_ground = self.scene.hatch_look_of(obj)
                if ink is not None and not locked:
                    color = line_color = tuple(ink)
                    own_ink = True
            if self._target is not None and not selected and not locked:
                # A sheet shows what it prints: lines, lettering and hatches
                # in their layer's print colour. A shaded face keeps its own,
                # or every face of a black-printing layer went black.
                color = line_color = tuple(self.scene.print_color_of(obj))
                own_ink = True
            if mode == "rendered" and not selected and not locked:
                # An imported object can display one colour and render
                # another; edges stay on the one it displays, the way Rhino
                # draws them.
                surface = self.scene.render_color_of(obj)
            # Surfaces are shaded by multiplying this colour, so a near-black
            # one leaves nothing to shade. Lift the fill only — edges keep the
            # object's real colour, so black stays black in wireframe.
            fill_color = theme.shaded_fill(surface)
            if plaster and not selected and not locked and (
                    mode == "plaster" or max(surface) <= 0.0):
                # Plaster Color shows pure black as plaster: black is what
                # most models are left in, not a colour anyone chose.
                fill_color = theme.PLASTER_FILL
            if darken and not selected and not own_ink:
                # dark linework on paper-white detail backgrounds
                line_color = (min(color[0], 0.3), min(color[1], 0.3),
                              min(color[2], 0.33))

            # editable text is filled like a solid hatch, in its colour, and
            # so are a dimension's figures, which have none of text's
            # background or frame
            lettering = isinstance(obj.shape, TextShape)
            figures = isinstance(obj.shape, (DimensionShape, LevelShape))
            if obj.kind == "picture":
                fill_alpha_obj = 0.0
            elif obj.kind == "hatch":
                # a hatch is a mark on the drawing, filled whatever the
                # display mode, as Rhino draws a solid one in wireframe;
                # a line hatch's face is its background, if it has one
                solid_hatch = bool(getattr(obj.shape, "solid", False))
                # a dotted one fills its dots, whatever its background
                dotted = not solid_hatch and getattr(obj.shape, "has_dots",
                                                     False)
                fill_alpha_obj = 1.0 if solid_hatch or dotted or (
                    hatch_ground is not None) else 0.0
            elif lettering or figures:
                fill_alpha_obj = 1.0
            elif obj.clip_plane is not None:
                # a section is its outline until it is picked, or a plan of
                # four would be seen through four panes of glass
                fill_alpha_obj = (0.0 if _clipping.is_section(obj)
                                  and not self._looks_selected(obj.id)
                                  else 0.18)
            else:
                fill_alpha_obj = fill_alpha
            if lettering and obj.shape.background:
                self._nudge_curves(False)
                self._draw_text_background(obj.shape, omvp, gpu.anchor,
                                           light_background)
            # in the ghost depth, so drawn twice: faint where hidden, then
            # as ever where in front
            ghost = ghost_depth and self._ghost_occludes(obj)
            if fill_alpha_obj > 0 and gpu.tri_count:
                self._use(self._mesh_prog)
                self._set_mvp(self._mesh_prog, omvp)
                self._set_view(self._mesh_prog, oview)
                # A solid hatch is a flat fill in its own colour, as a
                # drawing shows one: lit, a flat disc read as a ball (#33).
                flat_fill = obj.kind == "hatch" or lettering or figures
                GL.glUniform1i(self._uloc(self._mesh_prog, "uFlat"),
                               1 if flat_fill else 0)
                face_color = (line_color if flat_fill else fill_color)
                if obj.kind == "hatch":
                    # a hatch's fill is a colour, not linework: on a
                    # light ground only lines are darkened, and a light
                    # grey solid hatch stays light grey
                    face_color = color
                if flat_fill and hatch_ground is not None \
                        and not getattr(obj.shape, "solid", False):
                    face_color = tuple(hatch_ground)
                GL.glUniform3f(
                    self._uloc(self._mesh_prog, "uColor"), *face_color)
                GL.glUniform1f(
                    self._uloc(self._mesh_prog, "uAlpha"),
                    fill_alpha_obj)
                m = obj.material or {}
                opacity = float(m.get("opacity", 1.0))
                GL.glUniform1f(
                    self._uloc(self._mesh_prog, "uMetallic"),
                    float(m.get("metallic", 0.0)))
                GL.glUniform1f(
                    self._uloc(self._mesh_prog, "uRoughness"),
                    float(m.get("roughness", 0.55)))
                if opacity < 1.0:
                    GL.glUniform1f(
                        self._uloc(self._mesh_prog, "uAlpha"),
                        fill_alpha * opacity)
                if mode == "ghosted" or opacity < 1.0 \
                        or obj.clip_plane is not None:
                    GL.glDepthMask(False)
                GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
                # lettering in front of its background, which is in front
                # of the plane it stands on
                # A hatch's fill goes back by its slope over two pixels:
                # a line is a strip of the depth at its middle, and its
                # fringe, a pixel and a half out on a fill that leans
                # away, would otherwise be painted over by the fill.
                GL.glPolygonOffset(*((-2.0, -2.0) if lettering or figures
                                     else (2.0, 2.0) if obj.kind == "hatch"
                                     else (1.0, 1.0)))
                if lettering and obj.shape.background:
                    self._nudge_depth(TEXT_BACKGROUND_NUDGE
                                      + CURVE_DEPTH_NUDGE)
                elif figures:
                    # arrowheads and figures as far forward as their lines
                    self._nudge_curves(True, self._line_rank.get(obj.id, 0))
                if obj.kind == "hatch":
                    # tested against what stands in front, but writing no
                    # depth: among hatches the last drawn is seen (see
                    # _drawn_objects), not the depth buffer's rounding
                    GL.glDepthMask(False)
                GL.glBindVertexArray(gpu.tri_vao)
                if not vao_guard.valid(gpu.tri_vao, obj.kind):
                    pass
                elif ghost:
                    alpha = fill_alpha_obj * (opacity if opacity < 1.0
                                              else 1.0)
                    for func, dim in ((GL.GL_GREATER, GHOST_HIDDEN_FACE),
                                      (GL.GL_LEQUAL, 1.0)):
                        GL.glDepthFunc(func)
                        GL.glUniform1f(
                            self._uloc(self._mesh_prog, "uAlpha"),
                            alpha * dim)
                        GL.glDrawElements(GL.GL_TRIANGLES, gpu.tri_count,
                                          GL.GL_UNSIGNED_INT,
                                          ctypes.c_void_p(0))
                    GL.glDepthFunc(GL.GL_LESS)
                elif obj.kind == "hatch" and not solid_hatch and dotted:
                    # its face, the background, only if it has one; then
                    # its dots, which follow it, in the hatch's ink
                    lead = self._lead_indices(obj, gpu)
                    if hatch_ground is not None and lead:
                        GL.glDrawElements(GL.GL_TRIANGLES, lead,
                                          GL.GL_UNSIGNED_INT,
                                          ctypes.c_void_p(0))
                    GL.glUniform3f(
                        self._uloc(self._mesh_prog, "uColor"), *line_color)
                    GL.glDrawElements(GL.GL_TRIANGLES, gpu.tri_count - lead,
                                      GL.GL_UNSIGNED_INT,
                                      ctypes.c_void_p(lead * 4))
                else:
                    GL.glDrawElements(GL.GL_TRIANGLES, gpu.tri_count,
                                      GL.GL_UNSIGNED_INT, ctypes.c_void_p(0))
                if obj.kind == "hatch":
                    hatch_fills.append((gpu.tri_vao, gpu.tri_count, omvp,
                                        oclips))
                GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
                GL.glDepthMask(True)
                self._nudge_curves(False)
                if (self._ao_draws is not None and not flat_fill
                        and opacity >= 1.0 and mode != "ghosted"
                        and obj.clip_plane is None):
                    self._ao_draws.append(
                        (gpu.tri_vao, gpu.tri_count, omvp, oclips))

            # `not gpu.tri_count` is a curve, a point cloud, an annotation:
            # something whose lines are the object rather than the outline
            # of a face. Those are never what "show edges" is asking about,
            # and switching them off would empty the drawing.
            if gpu.line_count and (selected or show_edges or figures
                                   or not gpu.tri_count):
                if selected:
                    edge_color = (*color, 1.0)    # gold, or lit by a flash
                elif obj.kind in ("curve", "hatch"):
                    edge_color = (*line_color, 1.0)
                elif plaster and gpu.tri_count and not locked:
                    edge_color = theme.PLASTER_EDGE
                else:
                    edge_color = face_edge_color(line_color, obj.kind)
                lw = self._pen_px(obj)
                rank = self._line_rank.get(obj.id, 0)
                if ghost and not selected:
                    self._draw_ghost_hidden(
                        lambda: self._draw_edges(
                            gpu, omvp, (*edge_color[:3], edge_color[3]
                                        * GHOST_HIDDEN_LINE), lw,
                            rank=rank, figure=figures))
                self._draw_edges(gpu, omvp, edge_color,
                                 2.2 if selected else lw,
                                 hatch=obj.kind == "hatch", rank=rank,
                                 figure=figures)
                if selected:
                    behind.append((gpu, omvp, oclips, edge_color, rank,
                                   obj.kind == "hatch"))
            if lettering and selected and _shows_text_frame(obj):
                dots = self._text_frame_dots(obj.shape.frame_box(), mvp)
                if len(dots):
                    # on its own background's edge, which stands in front
                    if obj.shape.background:
                        GL.glDisable(GL.GL_DEPTH_TEST)
                    self._draw_thick_segments(rebased(dots, gpu.anchor),
                                              omvp, (*gold, 1.0), 2.0)
                    GL.glEnable(GL.GL_DEPTH_TEST)

            # A drag that rebuilds this object every move (fillet,
            # push/pull) leaves the picked indices pointing into the
            # old topology, so its highlight goes quiet until release.
            # Off the shared selection, not this pane's gumball: the
            # drag lives in one pane and every pane draws highlights.
            rebuilding = self.selection.rebuilding == obj.id
            subs = self.selection.subobjects_of(obj.id, "edge") \
                if self.selection.subobjects and not rebuilding else []
            if subs and len(obj.mesh.edge_of_segment):
                mask = np.isin(obj.mesh.edge_of_segment, subs)
                if mask.any():
                    segs = uploadable(obj.mesh, obj.mesh.local_edges[mask],
                                      gpu.anchor)
                    # Gold over a dark halo, the control-point markers'
                    # trick, through the screen-space quad shader: a
                    # width glLineWidth cannot cap to a hairline.
                    GL.glDisable(GL.GL_DEPTH_TEST)
                    self._draw_thick_segments(
                        segs, omvp, theme.CONTROL_POINT_EDGE,
                        EDGE_PICK_HALO_PX)
                    self._draw_thick_segments(
                        segs, omvp, (*theme.SELECTION_COLOR, 1.0),
                        EDGE_PICK_PX)
                    GL.glEnable(GL.GL_DEPTH_TEST)
            fsubs = self.selection.subobjects_of(obj.id, "face") \
                if self.selection.subobjects and not rebuilding else []
            if fsubs and len(obj.mesh.face_of_triangle):
                mask = np.isin(obj.mesh.face_of_triangle, fsubs)
                if mask.any():
                    tris = obj.mesh.triangles[mask]
                    pts = uploadable(obj.mesh, obj.mesh.local[tris.ravel()],
                                     gpu.anchor)
                    self._preview.update(pts)
                    self._set_line_uniforms(omvp,
                                            (*theme.SELECTION_COLOR, 0.45))
                    GL.glBindVertexArray(self._preview.vao)
                    GL.glDrawArrays(GL.GL_TRIANGLES, 0, len(pts))
            if obj.clip_plane is not None and clips:
                self._want_clips(oclips)
            if gpu.iso_count and show_isos:
                if selected:
                    iso_color = (*gold, 0.55)
                elif mode == "wireframe":
                    iso_color = (*color, 0.55)
                else:
                    iso_color = (color[0] * 0.30, color[1] * 0.30,
                                 color[2] * 0.30, 0.8)
                if ghost and not selected:
                    self._draw_ghost_hidden(
                        lambda: self._draw_isos(
                            gpu, omvp, (*iso_color[:3], iso_color[3]
                                        * GHOST_HIDDEN_LINE)))
                self._draw_isos(gpu, omvp, iso_color)
            if len(obj.mesh.points) and not obj.annotation:
                self._draw_point_markers(
                    omvp, obj.mesh.points,
                    (*gold, 1.0) if selected else (0.0, 0.0, 0.0, 1.0),
                    selected, anchor=gpu.anchor)
        if hatch_fills:
            self._lay_hatch_depth(hatch_fills, clips)
        if markers:
            self._draw_marker_batch(markers, mvp, clips)
        self._draw_selected_behind(behind, clips)
        self._draw_part_hover(mvp, view, clips, single, live)
        self._draw_joint(mvp, view, clips, single, live)
        self._draw_clashes(mvp, view, clips, live)
        self._line_width(1.0)
        # the whole range again for whatever draws after the objects
        self._curves_nudged = 0.0
        GL.glDepthRange(0.0, 1.0)
        if clips and mode in CAP_MODES:
            # each solid on its own: a batch is not one to cap
            self._draw_section_caps(mvp, view, clips,
                                    self._cull(mvp, single), locked_layers,
                                    mode)

    def _frame_state(self, hidden_layers, hidden_objects, live, mode,
                     locked_layers, darken) -> tuple:
        """Everything `_frame_lists` reads. The scene's revision is in the
        GPU sync key. Colours and locks change without the scene saying
        so: the layers go in whole, and the objects by the epoch that
        moves whenever one of their looks is set."""
        selection = self.selection
        return (self._gpu_synced, self.scene.revision,
                self.scene.showing_only, mode, darken, self._choice_hover,
                tuple(selection.ids), tuple(selection.subobjects),
                bool(getattr(selection, "held", False)),
                frozenset(live), frozenset(self._flashes),
                frozenset(locked_layers), frozenset(hidden_layers or ()),
                frozenset(hidden_objects or ()), self.cut_key,
                self._put_by_sections(),
                tuple(self.scene.layers.all()),       # frozen, so whole
                SceneObject.look_epoch)

    def _frame_lists(self, hidden_layers, hidden_objects, live, mode,
                     locked_layers, darken) -> tuple:
        """(point markers, opaque objects, see-through objects, the opaque
        ones with alike runs batched) for a draw.

        Kept from the last frame while nothing they depend on has moved:
        on a drawing of forty thousand objects working them out again was
        most of every frame of an orbit. A sheet draws through details of
        its own and always works them out."""
        state = None
        if self._target is None:
            state = self._frame_state(hidden_layers, hidden_objects, live,
                                      mode, locked_layers, darken)
            kept = self._batched_kept
            if kept is not None and kept[0] == state:
                alive = {id(b) for b in self._batches.values()}
                if all(id(b) in alive for b in kept[2]):
                    self._batch_draws += 1
                    for batch in kept[2]:
                        batch.last_draw = self._batch_draws
                    self._retire_batches()
                    return tuple(list(part) for part in kept[1])
        objects = self._drawn_objects(hidden_layers, hidden_objects)
        markers, objects, see_through = self._split_for_frame(objects, live,
                                                              mode)
        # Rendered mode has its materials, so it draws an object at a time.
        batched = (objects if mode == "rendered"
                   else self._batched(objects, locked_layers, mode, darken))
        lists = (markers, objects, see_through, batched)
        if state is not None:
            self._batched_kept = (state, lists,
                                  [i for i in batched
                                   if isinstance(i, _Batch)])
        return tuple(list(part) for part in lists)

    def _split_for_frame(self, objects, live, mode) -> tuple:
        """(point markers, opaque objects, see-through objects).

        Kept while the objects and their looks are, unless one of the
        markers is picked or carried, which draws on its own."""
        state = (self.scene.revision, SceneObject.look_epoch)
        shared = self._target is None and not self._tess_pending
        kept = self.scene.pane_work.get(("split", mode))
        if (shared and kept is not None and kept[0] == state
                and len(kept[1]) == len(objects)
                and all(map(operator.is_, kept[1], objects))):
            markers, opaque, see_through = kept[2]
            if not any(o.id in live or self._looks_selected(o.id)
                       for o in markers):
                return list(markers), list(opaque), list(see_through)
        # A survey can hold thousands of points. Drawn one by one they
        # took the whole frame, so the plain ones go up in one draw.
        markers, rest = [], []
        for o in objects:
            (markers if self._plain_point_marker(o) and o.id not in live
             else rest).append(o)
        # What is see-through composits correctly drawn back-to-front, over
        # everything opaque: in a ghosted frame that is the lot, otherwise
        # only the objects with an opacity, drawn last. The opaque ones keep
        # their order, and so can still share draw calls.
        if mode == "ghosted":
            see_through, opaque = rest, []
        else:
            see_through = [o for o in rest
                           if (o.material or {}).get("opacity", 1.0) < 1.0]
            opaque = rest
            if see_through:
                opaque = [o for o in rest
                          if (o.material or {}).get("opacity", 1.0) >= 1.0]
        if shared and not live and not any(
                o.kind == "point" and self._looks_selected(o.id)
                for o in rest):
            # with nothing picked among the points, what any pick of the
            # others leaves as it is
            self.scene.pane_work["split", mode] = (
                state, list(objects),
                (list(markers), list(opaque), list(see_through)))
        return markers, opaque, see_through

    def _batched(self, objects, locked_layers, mode, darken) -> list:
        """`objects` with runs of alike ones replaced by a `_Batch` each.

        Only neighbours are merged, so the draw order holds and coincident
        faces settle the way they did. What is special about an object keeps
        it out and it draws as ever: picked, a section plane, a hatch, its
        own material, dashes, far from home. Kept between frames only by
        `_batched_for_frame`, against everything this reads, because colours
        and locks can change without the scene saying so, and a batch that
        draws the wrong colour is worse than a slow one.
        """
        self._batch_draws += 1
        # What is lit, carried by a live matrix, pointed at in the chooser
        # or picked in part draws on its own: a batch draws where the mesh
        # is, and the whole of it. What is picked whole runs with its picked
        # neighbours in gold, as a plan of thousands of lines is picked.
        apart = {sub[0] for sub in self.selection.subobjects}
        apart.update(self._flashes)
        if self._choice_hover is not None:
            apart.add(self._choice_hover)
        picked = set(self.selection.ids) - apart
        live = self._live_preview()
        built = []
        plan = self._batch_plan(objects, locked_layers, mode, darken)
        starts, runs, looks, where, gold, before = self._batch_base(plan,
                                                                     built)
        if self._gold_held != self.selection.held:
            self._gold_held = self.selection.held
            gold[0][:] = [None] * len(runs)     # dimmed, or gold again
            before = before and (before[0], None)
        # Only the stretches holding something set apart or picked are run
        # again: every other one comes out as it did with neither.
        index = self._plan_index
        # What a drag carries by one matrix is usually all that is picked,
        # and is then the picked stretches themselves under that matrix:
        # run again, a plan's batches were all built anew as a drag began.
        by = None
        if (live and live.keys() == picked
                and len({id(m) for m in live.values()}) == 1):
            by = next(iter(live.values()))
        special = apart if by is not None else apart | set(live)
        aside = {where[i] for i in (index.get(oid) for oid in special)
                 if i is not None and plan[i][2] is not None}
        counts = {}
        for i in (index.get(oid) for oid in picked):
            if i is not None and plan[i][2] is not None:
                k = where[i]
                counts[k] = counts.get(k, 0) + 1
        items = []
        for k, part in enumerate(runs):
            if k in aside:
                items.extend(self._assemble(plan, starts[k], starts[k + 1],
                                            apart, built, picked, live))
                continue
            if k in counts:
                if counts[k] != starts[k + 1] - starts[k]:
                    items.extend(self._assemble(plan, starts[k],
                                                starts[k + 1], (), built,
                                                picked, live))
                    continue
                # picked whole, as a click on a group picks a plan
                part = self._kept_run(gold, before and before[1], k, plan,
                                      starts, built, picked)
                if by is not None:
                    for batch in part:
                        if isinstance(batch, _Batch):
                            self._dress(batch,
                                        self._carried_look(batch.look, by),
                                        plan[starts[k]][0].id)
                items.extend(part)
                continue
            items.extend(self._kept_run((runs, looks),
                                        before and before[0], k, plan, starts,
                                        built, ()))
        for item in items:
            if isinstance(item, _Batch):
                item.last_draw = self._batch_draws
        if built:
            self._retire_outgrown(built)
        self._retire_batches()
        return items

    def _kept_run(self, kept, before, k, plan, starts, built,
                  picked) -> list:
        """Stretch `k` as it was put together the last time it was drawn
        all picked or with nothing picked, which `kept` holds; carried over
        from `before` the objects in it were moved, or put together now if
        it was neither, or a batch of it was given back since."""
        runs, looks = kept
        part = runs[k]
        batches = self._batches
        if part is None or not all(batches.get(b.key) is b for b in part
                                   if isinstance(b, _Batch)):
            if before is not None and before[0][k] is not None:
                part = self._carried(before, k, plan, starts[k], built)
            else:
                part = self._whole(plan, k, starts, built, picked)
            runs[k] = part
            looks[k] = [(b, b.look) for b in part if isinstance(b, _Batch)]
        else:
            # the same run picked whole is the same batch in gold
            for batch, look in looks[k]:
                self._dress(batch, look)
        return part

    def _carried(self, before, k, plan, lo, built) -> list:
        """Stretch `k` of `before` for its objects as moved since: a batch's
        objects stand together in the plan, in order, so each batch is the
        next of them, without asking each object again whether it joins."""
        runs, looks = before
        batch_looks = iter(looks[k])
        out, i = [], lo
        for item in runs[k]:
            if isinstance(item, _Batch):
                n = len(item.key)
                run = [(obj, gpu) for obj, gpu, _look in plan[i:i + n]]
                out.append(self._batch_of(run, next(batch_looks)[1], built))
                i += n
            else:
                out.append(plan[i][0])
                i += 1
        return out

    def _assemble(self, plan, lo, hi, apart, built, picked=(),
                  live=None) -> list:
        """The draw items for `plan[lo:hi]`: runs of alike neighbours as
        batches, the `picked` ones in their picked look and those a drag
        carries (`live`, id to matrix) in their carried one, and on its own
        what is set apart and what cannot join a run."""
        return self._from_spans(
            plan, self._spans(plan, lo, hi, apart, picked, live), built)

    def _from_spans(self, plan, spans, built) -> list:
        return [plan[i][0] if look is None else
                self._batch_of([(obj, gpu) for obj, gpu, _l in plan[i:j]],
                               look, built)
                for i, j, look in spans]

    def _whole(self, plan, k, starts, built, picked) -> list:
        """Stretch `k` put together with nothing in it picked, or all of
        it. Which objects run together is worked out for all the panes."""
        kept = self._batch_plan_kept
        shared = kept[4] if kept is not None and kept[2] is plan else {}
        key = (k, bool(picked), bool(picked) and self.selection.held)
        spans = shared.get(key)
        if spans is None:
            spans = shared[key] = self._spans(plan, starts[k], starts[k + 1],
                                              (), picked, None)
        return self._from_spans(plan, spans, built)

    def _spans(self, plan, lo, hi, apart, picked, live) -> list:
        """[(start, end, look)] over `plan[lo:hi]`, a look of None for one
        object on its own."""
        spans, run, run_look = [], [], None
        at = lo

        def finish():
            if len(run) > 1:
                spans.append((at, at + len(run), run_look))
            elif run:
                spans.append((at, at + 1, None))
            run.clear()

        for i in range(lo, hi):
            obj, gpu, look = plan[i]
            if look is not None and obj.id in apart:
                look = None
            if look is not None and obj.id in picked:
                look = self._picked_look(look, obj)
            if look is None:
                finish()
                spans.append((i, i + 1, None))
                continue
            if live and obj.id in live:
                look = self._carried_look(look, live[obj.id])
            if look is not run_look or not _shares_anchor(run, gpu):
                finish()
                run_look = look
            if not run:
                at = i
            run.append((obj, gpu))
            if (gpu.cut_key % BATCH_CUT_EVERY == 0
                    or len(run) >= BATCH_MAX_OBJECTS):
                finish()
        finish()
        return spans

    def _batch_base(self, plan, built) -> tuple:
        """(where each stretch starts, its items with nothing set apart,
        their batches' looks, the stretch of each plan entry, and items and
        looks for each stretch picked whole), kept with the plan.

        A run always ends after a mesh whose serial cuts it and either side
        of what cannot join one, so the plan falls into stretches that
        assemble without regard to each other. A stretch is only put
        together when it is first drawn with nothing in it picked: after
        moving a picked floor plan every stretch is drawn picked, and
        putting each together twice held up the first frame."""
        kept = self._batch_base_kept
        if kept is not None and kept[0] is plan:
            return kept[1]
        moved = self._plan_moved
        if (kept is not None and moved is not None and moved[0] is kept[0]
                and moved[1] is plan):
            # the same objects moved: the same stretches, carried over
            starts, runs, looks, where, gold = kept[1][:5]
            n = len(runs)
            base = (starts, [None] * n, [None] * n, where,
                    ([None] * n, [None] * n), ((runs, looks), gold))
            self._batch_base_kept = (plan, base)
            return base
        starts = [0]
        for i in range(1, len(plan)):
            if (plan[i][2] is None or plan[i - 1][2] is None
                    or plan[i - 1][1].cut_key % BATCH_CUT_EVERY == 0):
                starts.append(i)
        starts.append(len(plan))
        runs = [None] * (len(starts) - 1)
        looks = [None] * (len(starts) - 1)
        gold = ([None] * (len(starts) - 1), [None] * (len(starts) - 1))
        where = []
        for k in range(len(starts) - 1):
            where.extend([k] * (starts[k + 1] - starts[k]))
        base = (starts, runs, looks, where, gold, None)
        self._batch_base_kept = (plan, base)
        return base

    def _batch_plan(self, objects, locked_layers, mode, darken) -> list:
        """[(object, its GPU entry, its batch look or None)] for `objects`,
        None for one that never joins a batch.

        Kept while the objects, their GPU entries and their looks stay as
        they were, so a click that only changes the selection does not
        work out forty thousand looks again."""
        state = None
        if self._target is None:
            state = (self._gpu_synced, self.scene.revision, mode, darken,
                     frozenset(locked_layers),
                     tuple(self.scene.layers.all()),
                     SceneObject.look_epoch)
            kept = self._batch_plan_kept
            if (kept is not None and kept[0] == state
                    and len(kept[1]) == len(objects)
                    and all(map(operator.is_, kept[1], objects))):
                self._plan_index = kept[3]
                return kept[2]
            plan = self._shared_plan(state, objects)
            if plan is not None:
                return plan
            if (kept is not None and kept[0][2:] == state[2:]
                    and len(kept[1]) == len(objects)):
                plan = self._moved_plan(kept[2], objects)
                if plan is not None:
                    self._plan_moved = (kept[2], plan)
                    self._plan_index = kept[3]
                    self._keep_plan(state, objects, plan, kept[3],
                                    moved=kept[4]["serial"])
                    return plan
        # A batch draws no text background, nor a dimension's figures in
        # ink, brought forward by its rank over the lines they lie on. Text
        # on no background is filled flat in its ink, which a batch can do.
        from ..core.dimension import DimensionShape
        from ..core.level import LevelShape
        from ..core.text_object import TextShape
        own_way = (DimensionShape, LevelShape)
        looks = {}
        # Alike looks are one look, whichever layer they come from, so a
        # block's parts on layers of one colour still run together. A line
        # is drawn nearer by its rank, which is its layer's, so lines only
        # share with lines of their rank.
        alike = {}
        ranks = getattr(self, "_line_rank", None) or {}
        plan = []
        for obj in objects:
            gpu = self._gpu.get(obj.id)
            look = None
            shape = obj.shape
            lettering = isinstance(shape, TextShape)
            hatch = obj.kind == "hatch"
            if (gpu is not None and getattr(gpu, "plain", False)
                    and (obj.kind in BATCH_KINDS or hatch)
                    and not obj.material
                    and obj.clip_plane is None and not obj.annotation
                    and not isinstance(shape, own_way)
                    and not (lettering and shape.background)
                    # a dotted hatch fills its background, then its dots
                    and not (hatch and not shape.solid
                             and getattr(shape, "has_dots", False))):
                locked = obj.locked or obj.layer_id in locked_layers
                key = (tuple(obj.color or ()), obj.layer_id, obj.print_width,
                       locked, obj.kind, gpu.tri_count > 0,
                       lettering, hatch and bool(shape.solid),
                       hatch and repr(sorted((obj.hatch_style or {})
                                             .items())))
                look = looks.get(key)
                if look is None:
                    look = (self._hatch_batch_look(obj, locked, darken)
                            if hatch
                            else self._batch_look(obj, locked, mode, darken,
                                                  lettering))
                    look = looks[key] = alike.setdefault(look, look)
                if not gpu.tri_count and not hatch:
                    ranked = look[:5] + (ranks.get(obj.id, 0),) + look[6:]
                    look = alike.setdefault(ranked, ranked)
            plan.append((obj, gpu, look))
        self._plan_index = {obj.id: i for i, (obj, _g, _l) in enumerate(plan)}
        if state is not None:
            self._keep_plan(state, objects, plan, self._plan_index)
        return plan

    def _keep_plan(self, state, objects, plan, index, moved=None):
        """Keep `plan`, here and for the other panes: the same objects look
        the same in each, so one pane asks them all and the others take
        its answer. `moved` is the serial of the plan it is a move of."""
        shared = {"serial": next(_plan_serials), "moved": moved}
        self._batch_plan_kept = (state, list(objects), plan, index, shared)
        if self._tess_pending:
            return
        work = self.scene.pane_work
        for old in [k for k in work if isinstance(k, tuple)
                    and work[k][0][0] != state[1]]:
            del work[old]               # of a look no pane has any more
        work["plan", state[2], state[3]] = (state[1:], self._batch_plan_kept)

    def _shared_plan(self, state, objects):
        """Another pane's plan for the same objects, with this pane's GPU
        entries in it, else None."""
        found = self.scene.pane_work.get(("plan", state[2], state[3]))
        if found is None or found[0] != state[1:]:
            return None
        _state, theirs, their_plan, index, shared = found[1]
        if (len(theirs) != len(objects)
                or not all(map(operator.is_, theirs, objects))):
            return None
        gpus = self._gpu
        plan = []
        for obj, was, look in their_plan:
            gpu = gpus.get(obj.id)
            if gpu is not was and (
                    gpu is None or was is None
                    or gpu.mesh_key != was.mesh_key
                    or gpu.dash_key != was.dash_key):
                return None
            plan.append((obj, gpu, look))
        kept = self._batch_plan_kept
        if (kept is not None and shared["moved"] is not None
                and kept[4]["serial"] == shared["moved"]):
            self._plan_moved = (kept[2], plan)
        self._batch_plan_kept = (state, theirs, plan, index, shared)
        self._plan_index = index
        return plan

    def _moved_plan(self, plan, objects):
        """`plan` for `objects`, which are its own or them moved since (see
        Scene.move), with their looks as they were; else None. Working out
        the looks of a floor plan again after moving it held up the first
        frame."""
        gpus = self._gpu
        out = []
        for (was, was_gpu, look), obj in zip(plan, objects):
            if obj is not was:
                came = obj.__dict__.get("_came")
                if (was.id != obj.id or came is None
                        or came[0] is not obj._shape
                        or came[1] != id(was._shape)):
                    return None
            gpu = gpus.get(obj.id)
            if gpu is not was_gpu and (
                    gpu is None or was_gpu is None
                    or getattr(gpu, "plain", False)
                    != getattr(was_gpu, "plain", False)
                    or getattr(gpu, "tri_count", 0)
                    != getattr(was_gpu, "tri_count", 0)):
                return None
            out.append((obj, gpu, look))
        return out

    def _batch_of(self, run, look, built) -> _Batch:
        """The batch for a run, built the first time it is seen."""
        key = tuple(gpu.mesh_key for _obj, gpu in run)
        batch = self._batches.get(key)
        if batch is None:
            batch = self._moved_batch(run, key)
            if batch is None:
                batch = _Batch([obj.mesh for obj, _gpu in run], key,
                               _run_anchor(run))
            self._batches[key] = batch
            built.append(key)
        self._dress(batch, look, run[0][0].id)
        # one layer and one pen, so one rank (see _line_ranks)
        batch.rank = getattr(self, "_line_rank", {}).get(run[0][0].id, 0)
        batch.last_draw = self._batch_draws
        return batch

    def _moved_batch(self, run, key):
        """The batch for a run every mesh of which is a mesh of one batch
        already on the card moved by the same vector, over that batch's
        buffers; else None. Letting go of a floor plan the gumball carried
        built and uploaded every batch of it again."""
        work, revision = self.scene.pane_work, self.scene.revision
        known = work.get("moved")
        if known is None or known[0] != revision:
            known = work["moved"] = (revision, {})
        if key not in known[1]:
            known[1][key] = _moved_run([obj.mesh for obj, _gpu in run])
        found = known[1][key]
        if found is None:
            return None
        source_key, move = found
        source = self._batches.get(source_key)
        if source is None or source.gpu.__dict__.get("_unbuilt") is not None:
            return None
        return _Batch.moved(source, key, np.asarray(move, float))

    @staticmethod
    def _dress(batch, look, first_id=None):
        """Set what a batch is drawn as from its look. A carried run is
        known by its first object's id, which the drag's matrix is looked
        up by, and which keeps it from being culled where it was."""
        batch.look = look
        batch.kind = "hatch" if look[4] == "hatch" else None
        batch.picked = look[6]
        batch.id = first_id if look[7] else None

    def _retire_outgrown(self, built):
        """Give back, straight away, the batches that new ones in `built`
        leave with nothing to draw: one holding a mesh that has gone, by a
        delete or an edit, and the shorter run a new one grew out of, as a
        file loads in waves. Only a batch this draw passed over goes, and
        never for a longer run: a sheet whose details show different parts
        of a run builds the long one once and keeps it."""
        live = {gpu.mesh_key for gpu in self._gpu.values()}
        grown = {}
        for key in built:
            grown.setdefault(key[0], []).append(key)
        for key in [k for k, b in self._batches.items()
                    if b.last_draw != self._batch_draws
                    and (not live.issuperset(k)
                         or any(len(k) < len(new) and new[:len(k)] == k
                                for new in grown.get(k[0], ())))]:
            self._batches.pop(key).gpu.release()

    def _retire_batches(self):
        """Give back the batches that have stopped being drawn, now and then
        rather than every draw: selecting an object and letting go of it
        wants the same batches again."""
        if self._batch_draws % BATCH_KEEP_DRAWS:
            return
        oldest = self._batch_draws - BATCH_KEEP_DRAWS
        for key in [k for k, b in self._batches.items()
                    if b.last_draw < oldest]:
            self._batches.pop(key).gpu.release()

    def _picked_look(self, look, obj):
        """The look a run of picked objects is drawn in, made from the one
        they have unpicked: gold, its lines wide, a solid hatch filled
        gold and a line hatch not filled. None for text on its own, whose
        frame is drawn round each picked one; text in a group is just gold
        (see _shows_text_frame)."""
        flat = look[4]
        if flat == "text" and _shows_text_frame(obj):
            return None
        gold = (theme.HELD_SELECTION_COLOR if self.selection.held
                else theme.SELECTION_COLOR)
        solid = flat == "hatch" and bool(getattr(obj.shape, "solid", False))
        key = (id(look), solid, gold)
        cached = self._picked_looks.get(key)
        if cached is not None and cached[0] is look:
            return cached[1]
        if flat == "hatch":
            fill = gold if solid else None
        elif flat == "text":
            fill = gold
        else:
            fill = theme.shaded_fill(gold)
        picked = (fill, (*gold, 1.0), 2.2, (*gold, 0.55), flat, look[5],
                  True, False)
        self._picked_looks[key] = (look, picked)
        return picked

    def _carried_look(self, look, matrix):
        """The same look for a run a drag carries by `matrix`: kept apart
        from runs it does not carry, and drawn by the matrix of the moment
        (see _batch_matrices)."""
        key = (id(look), id(matrix))
        cached = self._picked_looks.get(key)
        if cached is not None and cached[0] is look:
            return cached[1]
        carried_look = look[:7] + (True,)
        if len(self._picked_looks) > 4096:
            self._picked_looks.clear()  # a matrix a frame, frame after frame
        self._picked_looks[key] = (look, carried_look)
        return carried_look

    def _batch_look(self, obj, locked, mode, darken,
                    lettering=False) -> tuple:
        """(fill, edges, edge width, isocurves, flat, rank, picked,
        carried): the colours the object loop works out, for an object with
        nothing special about it. Text is filled flat in the colour of its
        lines, whatever the mode. A line's rank, a picked run's gold and a
        run carried by a drag are filled in after (see _batch_plan,
        _picked_look and _carried_look)."""
        color = self.scene.color_of(obj)
        if locked:
            grey = (color[0] + color[1] + color[2]) / 3 * 0.55 + 0.18
            color = (grey, grey, grey)
        line = color
        if self._target is not None and not locked:
            line = tuple(self.scene.print_color_of(obj))   # as it prints
        elif darken:
            line = (min(color[0], 0.3), min(color[1], 0.3),
                    min(color[2], 0.33))
        edge = ((*line, 1.0) if obj.kind == "curve"
                else face_edge_color(line, obj.kind))
        iso = (*color, 0.55) if mode == "wireframe" else (
            color[0] * 0.30, color[1] * 0.30, color[2] * 0.30, 0.8)
        fill = theme.shaded_fill(color)
        if mode in PLASTER_MODES and not locked:
            if mode == "plaster" or max(color) <= 0.0:
                fill = theme.PLASTER_FILL
            if obj.kind != "curve":
                edge = theme.PLASTER_EDGE
        if lettering:
            fill = line
        return (fill, edge, self._pen_px(obj), iso,
                "text" if lettering else None, None, False, False)

    def _hatch_batch_look(self, obj, locked, darken) -> tuple:
        """The same for a hatch, as the object loop draws one: filled flat
        in its ink when solid, else in its background if it has one (a
        fill of None draws none), and its lines in ink."""
        color = self.scene.color_of(obj)
        if locked:
            grey = (color[0] + color[1] + color[2]) / 3 * 0.55 + 0.18
            color = (grey, grey, grey)
        ink, ground = self.scene.hatch_look_of(obj)
        own_ink = False
        if ink is not None and not locked:
            color = tuple(ink)
            own_ink = True
        if self._target is not None and not locked:
            color = tuple(self.scene.print_color_of(obj))
            own_ink = True
        line = color
        if darken and not own_ink:
            line = (min(color[0], 0.3), min(color[1], 0.3),
                    min(color[2], 0.33))
        fill = (color if obj.shape.solid
                else tuple(ground) if ground is not None else None)
        return (fill, (*line, 1.0), self._pen_px(obj), None, "hatch", None,
                False, False)

    def _batch_matrices(self, batch, mvp, view, clips, live) -> tuple:
        """(mvp, view, clips) a batch is drawn with: from its anchor, or
        carried by the matrix a drag moves its objects by."""
        anchor = batch.gpu.anchor
        model = (live.get(batch.id) if live and batch.id is not None
                 else None)
        if model is not None:
            return carried(mvp, view, clips, anchor, model)
        return (self._anchored(mvp, anchor), self._anchored(view, anchor),
                anchored_clips(clips, anchor))

    def _draw_batch(self, batch, mvp, view, fill_alpha, show_edges, show_isos,
                    clips=(), hatch_fills=None, behind=None, live=None):
        """A batch, as the object loop would draw each object in it: from
        its anchor, when its objects are far from home, with the clip
        planes re-expressed around it. A run of hatches adds its fill to
        `hatch_fills`, for the depth laid once they are all down. A picked
        run always shows its lines, and adds them to `behind`."""
        gpu = batch.gpu
        fill, edge, width, iso, flat = batch.look[:5]
        if flat == "hatch":
            self._draw_hatch_batch(batch, mvp, view, show_edges, clips,
                                   hatch_fills, behind, live)
            return
        if flat:
            fill_alpha = 1.0
        if gpu.tri_count:
            self._nudge_curves(False)
        mvp, view, oclips = self._batch_matrices(batch, mvp, view, clips,
                                                 live)
        if clips:
            self._want_clips(oclips)
        if fill_alpha > 0 and gpu.tri_count:
            prog = self._mesh_prog
            self._use(prog)
            self._set_mvp(prog, mvp)
            self._set_view(prog, view)
            GL.glUniform1i(self._uloc(prog, "uFlat"), 1 if flat else 0)
            GL.glUniform3f(self._uloc(prog, "uColor"), *fill)
            GL.glUniform1f(self._uloc(prog, "uAlpha"), fill_alpha)
            GL.glUniform1f(self._uloc(prog, "uMetallic"), 0.0)
            GL.glUniform1f(self._uloc(prog, "uRoughness"), 0.55)
            GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
            # lettering in front of the plane it stands on
            GL.glPolygonOffset(*((-2.0, -2.0) if flat else (1.0, 1.0)))
            if vao_guard.valid(gpu.tri_vao, "batch"):
                GL.glBindVertexArray(gpu.tri_vao)
                GL.glDrawElements(GL.GL_TRIANGLES, gpu.tri_count,
                                  GL.GL_UNSIGNED_INT, ctypes.c_void_p(0))
            GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
            if (self._ao_draws is not None and fill_alpha >= 1.0
                    and not flat):
                self._ao_draws.append((gpu.tri_vao, gpu.tri_count, mvp,
                                       list(oclips)))
        if gpu.line_count and (batch.picked or show_edges
                               or not gpu.tri_count):
            self._draw_edges(gpu, mvp, edge, width,
                             rank=getattr(batch, "rank", 0))
            if batch.picked and behind is not None:
                behind.append((gpu, mvp, oclips, edge,
                               getattr(batch, "rank", 0), False))
        if gpu.iso_count and show_isos:
            self._draw_isos(gpu, mvp, iso)

    def _draw_hatch_batch(self, batch, mvp, view, show_edges, clips,
                          hatch_fills, behind=None, live=None):
        """A run of hatches, as the object loop draws one: its fill writing
        no depth, set back behind the lines, then its lines."""
        gpu = batch.gpu
        fill, edge, width, _iso, _flat = batch.look[:5]
        self._nudge_curves(False)
        mvp, view, oclips = self._batch_matrices(batch, mvp, view, clips,
                                                 live)
        if clips:
            self._want_clips(oclips)
        if fill is not None and gpu.tri_count:
            prog = self._mesh_prog
            self._use(prog)
            self._set_mvp(prog, mvp)
            self._set_view(prog, view)
            GL.glUniform1i(self._uloc(prog, "uFlat"), 1)
            GL.glUniform3f(self._uloc(prog, "uColor"), *fill)
            GL.glUniform1f(self._uloc(prog, "uAlpha"), 1.0)
            GL.glUniform1f(self._uloc(prog, "uMetallic"), 0.0)
            GL.glUniform1f(self._uloc(prog, "uRoughness"), 0.55)
            GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
            GL.glPolygonOffset(2.0, 2.0)
            GL.glDepthMask(False)
            if vao_guard.valid(gpu.tri_vao, "hatch batch"):
                GL.glBindVertexArray(gpu.tri_vao)
                GL.glDrawElements(GL.GL_TRIANGLES, gpu.tri_count,
                                  GL.GL_UNSIGNED_INT, ctypes.c_void_p(0))
                if hatch_fills is not None:
                    hatch_fills.append((gpu.tri_vao, gpu.tri_count, mvp,
                                        oclips))
            GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
            GL.glDepthMask(True)
            self._nudge_curves(False)
        if gpu.line_count and (batch.picked or show_edges
                               or not gpu.tri_count):
            self._draw_edges(gpu, mvp, edge, width, hatch=True,
                             rank=getattr(batch, "rank", 0))
            if batch.picked and behind is not None:
                behind.append((gpu, mvp, oclips, edge,
                               getattr(batch, "rank", 0), True))

    def _draw_section_caps(self, mvp, view, clips, objects, locked_layers,
                           mode):
        """Close every solid a live clipping plane cuts with a cap, in its
        section's fill (see ui/section_caps.py for how), and edge every
        solid, surface and mesh it cuts in the plane's own colour.

        After the objects, so a cap is hidden behind whatever is in front
        of it; on the stencil, so only the inside of a solid is capped.
        """
        if not self._cap_prog or self._cap_quad is None:
            return
        planes = _caps.cap_planes(self._clip_frames())
        faced = []
        for obj in objects:
            gpu = self._gpu.get(obj.id)
            if (obj.kind in CUT_EDGE_KINDS and obj.clip_plane is None
                    and gpu is not None and gpu.tri_count
                    and obj.mesh_ready and obj.mesh.bounds() is not None):
                faced.append((obj, gpu))
        if not planes or not faced:
            self._cut_lines.end_frame()
            return
        boxes = [obj.mesh.bounds() for obj, _gpu in faced]
        lows = np.array([b[0] for b in boxes], float)
        highs = np.array([b[1] for b in boxes], float)
        colors = self._clip_plane_colors()
        # Measured in the picture being made, along its own right: a
        # detail's, not the pane's or the model camera's.
        target = self._draw_target()
        width, height = target.width * target.ratio, target.height * target.ratio
        right = np.asarray(view, float)[0, :3]
        GL.glEnable(GL.GL_STENCIL_TEST)
        # The clips the last object drawn asked for would replace this
        # pass's own on every bind: a picked or dragged plane is drawn
        # last, and far from home it took the cut lines with it.
        wanted, self._clips_wanted = self._clips_wanted, None
        try:
            for i, plane in enumerate(planes):
                through = _caps.straddling(lows, highs, plane.origin,
                                           plane.normal)
                crossed = [faced[k] for k in np.flatnonzero(through)]
                if not crossed:
                    continue
                cut = [(obj, gpu) for obj, gpu in crossed
                       if obj.kind == "solid"]
                others = [p.equation for j, p in enumerate(planes) if j != i]
                if cut:
                    self._cap_solids(mvp, plane, others, cut, right,
                                     (width, height), locked_layers, mode)
                edge = colors.get((tuple(plane.origin), tuple(plane.normal)),
                                  theme.CLIP_NORMAL)
                self._draw_cut_lines(mvp, plane, others, crossed, edge)
            self._draw_slab_middles(mvp, planes, faced, lows, highs)
        finally:
            self._clips_wanted = wanted
            self._cut_lines.end_frame()
            GL.glDisable(GL.GL_STENCIL_TEST)
            GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
            GL.glColorMask(True, True, True, True)
            GL.glDepthMask(True)
            GL.glEnable(GL.GL_DEPTH_TEST)
            # the clip distances as the objects had them, for _end_clips
            for k in range(_caps.MAX_PLANES):
                (GL.glEnable if k < len(clips) else GL.glDisable)(
                    GL.GL_CLIP_DISTANCE0 + k)

    def _cap_solids(self, mvp, plane, others, cut, right, size,
                    locked_layers, mode):
        """The caps one plane lays over the solids it cuts: a stencil pass
        for every look they share. `right` is the picture's own, which the
        hatch's spacing is measured along."""
        ppu = _caps.pixels_per_unit(mvp, plane.origin, right, *size)
        reach = max(float(np.linalg.norm(
            np.asarray(corner, float) - np.asarray(plane.origin)))
            for obj, _gpu in cut for corner in obj.mesh.bounds())
        extent = reach * 1.5 + 1.0
        by_id = {obj.id: (obj, gpu) for obj, gpu in cut}
        looks = [(obj.id, _caps.cap_style(
            self.scene.section_fill_of(obj),
            self._cap_color(obj, locked_layers, mode)))
            for obj, _gpu in cut]
        for style, ids in _caps.group_by_style(looks):
            gpus = [by_id[oid][1] for oid in ids]
            self._count_into_stencil(mvp, plane, gpus)
            self._lay_cap(mvp, plane, others, style, ppu, extent)
            if self._ao_caps is not None:
                self._ao_caps.append((mvp, plane, gpus, others, style, ppu,
                                      extent))

    def _cap_color(self, obj, locked_layers, mode):
        """The colour a cap shades from: the object's, greyed on a locked
        layer the way its faces are, and its render colour when rendered."""
        locked = obj.locked or obj.layer_id in locked_layers
        color = self.scene.color_of(obj)
        if locked:
            grey = (color[0] + color[1] + color[2]) / 3 * 0.55 + 0.18
            return (grey, grey, grey)
        if mode == "rendered":
            return self.scene.render_color_of(obj)
        if mode == "plaster":
            return theme.PLASTER_FILL
        return color

    def _count_into_stencil(self, mvp, plane, gpus):
        """How many of these solids each pixel of the plane lies inside, on
        the stencil: only this plane cutting, every face counted whether
        anything hides it or not, a back face one up and a front face one
        down."""
        GL.glClear(GL.GL_STENCIL_BUFFER_BIT)
        GL.glColorMask(False, False, False, False)
        GL.glDepthMask(False)
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glStencilFunc(GL.GL_ALWAYS, 0, 0xFF)
        GL.glStencilOpSeparate(GL.GL_FRONT, GL.GL_KEEP, GL.GL_KEEP,
                               GL.GL_DECR_WRAP)
        GL.glStencilOpSeparate(GL.GL_BACK, GL.GL_KEEP, GL.GL_KEEP,
                               GL.GL_INCR_WRAP)
        GL.glEnable(GL.GL_CLIP_DISTANCE0)
        for k in range(1, _caps.MAX_PLANES):
            GL.glDisable(GL.GL_CLIP_DISTANCE0 + k)
        prog = self._count_prog
        self._use(prog)
        GL.glUniform1i(self._uloc(prog, "uClipCount"), 1)
        for gpu in gpus:
            GL.glUniformMatrix4fv(self._uloc(prog, "uMVP"), 1, GL.GL_TRUE,
                                  anchored(mvp, gpu.anchor))
            GL.glUniform4fv(self._uloc(prog, "uClips"), 1, np.asarray(
                anchored_clips([plane.equation], gpu.anchor), np.float32))
            if not vao_guard.valid(gpu.tri_vao, "section count"):
                continue
            GL.glBindVertexArray(gpu.tri_vao)
            GL.glDrawElements(GL.GL_TRIANGLES, gpu.tri_count,
                              GL.GL_UNSIGNED_INT, ctypes.c_void_p(0))

    def _lay_cap(self, mvp, plane, others, style, ppu, extent):
        """The sheet over the plane where the stencil says solid, cut by
        every other plane, hidden by anything nearer. Set back a touch, the
        way a face is, so its cut line lies on it the way an edge does."""
        GL.glColorMask(True, True, True, True)
        GL.glDepthMask(True)
        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
        GL.glPolygonOffset(1.0, 1.0)
        GL.glStencilFunc(GL.GL_NOTEQUAL, 0, 0xFF)
        GL.glStencilOp(GL.GL_KEEP, GL.GL_KEEP, GL.GL_KEEP)
        for k in range(_caps.MAX_PLANES):
            (GL.glEnable if k < len(others) else GL.glDisable)(
                GL.GL_CLIP_DISTANCE0 + k)
        origin = np.asarray(plane.origin, float)
        # laid out from the middle of the picture, so the hatch is counted
        # in small numbers wherever on the plane the view is
        middle = _caps.sheet_middle(mvp, origin, plane.normal)
        at = (np.zeros(2) if middle is None else
              np.array([(middle - origin) @ plane.u,
                        (middle - origin) @ plane.v]))
        middle = origin + plane.u * at[0] + plane.v * at[1]
        extent = extent + float(np.linalg.norm(at))
        parallel = np.allclose(np.asarray(mvp, float)[3, :3], 0.0)
        if parallel and ppu > 0:
            w, h = self._target_size()
            extent = min(extent, 2.0 * math.hypot(w, h) / ppu)
        prog = self._cap_prog
        self._use(prog)
        GL.glUniformMatrix4fv(self._uloc(prog, "uMVP"), 1, GL.GL_TRUE,
                              anchored(mvp, middle))
        GL.glUniform3f(self._uloc(prog, "uU"), *plane.u)
        GL.glUniform3f(self._uloc(prog, "uV"), *plane.v)
        GL.glUniform1i(self._uloc(prog, "uClipCount"), len(others))
        if others:
            GL.glUniform4fv(self._uloc(prog, "uClips"), len(others),
                            np.asarray(anchored_clips(others, middle),
                                       np.float32))
        period = self._cap_period(style.spacing_mm, ppu)
        pattern = style.pattern if period else _caps.PLAIN
        if period:
            shift, fam_c = _caps.hatch_shifts(at, period, style.angle,
                                              style.families)
            GL.glUniform2f(self._uloc(prog, "uShift"), *shift)
            GL.glUniform2fv(self._uloc(prog, "uFamC"), _caps.MAX_FAMILIES,
                            fam_c)
        GL.glUniform1i(self._uloc(prog, "uPattern"), pattern)
        GL.glUniform1f(self._uloc(prog, "uPeriod"), period or 1.0)
        GL.glUniform1f(self._uloc(prog, "uAngle"), style.angle)
        GL.glUniform3f(self._uloc(prog, "uFill"), *style.fill)
        GL.glUniform4f(self._uloc(prog, "uLine"), *style.line)
        if pattern == _caps.FAMILIES:
            fam_a, fam_b, dashes = _caps.family_uniforms(style.families)
            GL.glUniform1i(self._uloc(prog, "uFamilyCount"),
                           len(style.families))
            GL.glUniform4fv(self._uloc(prog, "uFamA"), _caps.MAX_FAMILIES,
                            fam_a)
            GL.glUniform4fv(self._uloc(prog, "uFamB"), _caps.MAX_FAMILIES,
                            fam_b)
            GL.glUniform1fv(self._uloc(prog, "uDash"), len(dashes), dashes)
        self._cap_quad.draw(extent)
        GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)

    def _draw_slab_middles(self, mvp, planes, faced, lows, highs):
        """While a plane with a thickness is dragged, where its middle
        meets the model, as a thin line in the plane's colour: the slab
        shows what is kept, the line where the plane itself lies."""
        middles = self._dragged_slab_middles()
        if not middles:
            return
        others = [p.equation for p in planes]
        GL.glDisable(GL.GL_STENCIL_TEST)
        GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
        GL.glPolygonOffset(0.0, -2.0)
        try:
            for plane, o, n in middles:
                (middle,) = _caps.cap_planes([(o, n, True)])
                through = _caps.straddling(lows, highs, o, n)
                parts = [self._cut_lines.segments(obj.id, obj.mesh, middle)
                         for obj, _gpu in (faced[k] for k in
                                           np.flatnonzero(through))]
                parts = [s for s in parts if len(s)]
                if not parts:
                    continue
                origin = np.asarray(o, float)
                for k in range(_caps.MAX_PLANES):
                    (GL.glEnable if k < len(others) else GL.glDisable)(
                        GL.GL_CLIP_DISTANCE0 + k)
                self._set_clip_uniforms(self._thick_prog,
                                        anchored_clips(others, origin))
                color = (*(float(c) for c in
                           self.scene.color_of(plane)[:3]), 1.0)
                self._draw_thick_segments(
                    (np.concatenate(parts) - origin).astype(np.float32),
                    anchored(mvp, origin), color, 1.5)
        finally:
            GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
            GL.glEnable(GL.GL_STENCIL_TEST)

    def _draw_cut_lines(self, mvp, plane, others, cut, color):
        """The edge one plane leaves on everything it cuts, where it meets
        each object's faces, in the plane's own `color`: a solid's in the
        width its section says (#82), in the colour it says if it says one,
        and none where the width is none; a surface's or a mesh's in the
        width a section has by default. `cut` is (object, gpu) for every
        object the plane passes through.

        Not on the stencil: half the line's width lies outside the cap.
        Cut by every other plane, as the cap is, but not by this one: the
        line lies on it, and would come and go with the rounding. Drawn a
        hair nearer than it is, so an edge or an isocurve that happens to
        lie on the plane too goes under it rather than through it in
        dashes. About the plane's origin, as the cap is, so a model far
        from the world's origin still draws in small float32 numbers. In a
        detail, at its print width on the sheet (#94).
        """
        groups: dict = {}
        px_per_mm = self._draw_target().px_per_mm
        for obj, _gpu in cut:
            fill = (self.scene.section_fill_of(obj) if obj.kind == "solid"
                    else None)
            style = _caps.cut_line_style(fill, px_per_mm)
            if style is not None and (fill is None
                                      or fill.cut_line_color is None):
                # ink, the default, is the plane's colour; a colour the
                # section names is its own
                style = ((*(float(c) for c in color[:3]), 1.0), style[1])
            if self._looks_selected(obj.id):
                # A picked solid shows where it is cut, in gold: on a
                # sheet the cut can be all there is to see of it, and its
                # own edges are gone with the half the plane took away.
                width = max(2.2, style[1] if style is not None else 0.0)
                style = ((*self._selection_color(obj.id), 1.0), width)
            if style is None:
                continue
            segs = self._cut_lines.segments(obj.id, obj.mesh, plane)
            if len(segs):
                groups.setdefault(style, []).append(segs)
        if not groups:
            return
        origin = np.asarray(plane.origin, float)
        GL.glDisable(GL.GL_STENCIL_TEST)
        GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)      # the wide line's quads
        GL.glPolygonOffset(0.0, -2.0)
        try:
            for k in range(_caps.MAX_PLANES):
                (GL.glEnable if k < len(others) else GL.glDisable)(
                    GL.GL_CLIP_DISTANCE0 + k)
            self._set_clip_uniforms(self._thick_prog,
                                    anchored_clips(others, origin))
            for (color, width), parts in groups.items():
                self._draw_thick_segments(
                    (np.concatenate(parts) - origin).astype(np.float32),
                    anchored(mvp, origin), color, width)
        finally:
            GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
            GL.glEnable(GL.GL_STENCIL_TEST)

    def _draw_point_markers(self, mvp, points, rim, selected: bool,
                            anchor=None, fill=(1.0, 1.0, 1.0, 1.0)):
        """Point objects as white discs in a thin `rim`, a fixed number of
        pixels across whatever the zoom, and never hidden."""
        pts = np.asarray(rebased(points, anchor), np.float32).reshape(-1, 3)
        self._preview.update(pts)
        self._draw_markers_in(self._preview, mvp, rim, selected, fill=fill)

    def _plain_point_marker(self, obj) -> bool:
        """A point object that is only its marker, drawn like every other
        one, so it can share a single draw with them."""
        if obj.kind != "point" or obj.annotation or not obj.mesh_ready:
            return False
        gpu = self._gpu.get(obj.id)
        return (gpu is not None and not getattr(gpu, "tri_count", 0)
                and not getattr(gpu, "line_count", 0)
                and not getattr(gpu, "cloud_count", 0)
                and len(obj.mesh.local_points) > 0
                and not self._looks_selected(obj.id))

    def _draw_marker_batch(self, objects, mvp, clips):
        """The markers of all plain point objects in one draw. The buffer is
        only filled again when the set of points changes."""
        key = tuple(self._gpu[o.id].mesh_key for o in objects)
        if key != self._markers_key:
            pts = np.concatenate([np.asarray(o.mesh.points, np.float64)
                                  .reshape(-1, 3) for o in objects])
            centre = (pts.min(axis=0) + pts.max(axis=0)) * 0.5
            anchor = (centre if float(np.abs(centre).max()) > ANCHOR_NEAR
                      else None)
            self._markers.update(rebased(pts, anchor))
            self._markers_key = key
            self._markers_anchor = anchor
        anchor = self._markers_anchor
        self._nudge_depth(0.0)
        if clips:
            self._want_clips(anchored_clips(clips, anchor))
        self._draw_markers_in(self._markers, anchored(mvp, anchor),
                              (0.0, 0.0, 0.0, 1.0), False, hidden=True)
        if clips and anchor is not None:
            self._want_clips(clips)

    def _draw_markers_in(self, batch, mvp, rim, selected: bool,
                         hidden: bool = False, fill=(1.0, 1.0, 1.0, 1.0)):
        """Markers in `batch`. `hidden`: what is in front of them covers
        them, so you can tell which points lie behind the scan."""
        prog = self._marker_prog
        self._use(prog)
        if hidden:
            to, pull = marker_pull(mvp)
        else:
            to, pull = (0.0, 0.0, 0.0, 0.0), 0.0
        GL.glUniform4f(self._uloc(prog, "uPullTo"), *to)
        GL.glUniform1f(self._uloc(prog, "uPull"), pull)
        ratio = self._draw_target().ratio
        size = (11.0 if selected else 8.0) * ratio
        self._set_mvp(prog, mvp)
        self._set_color4(prog, rim)
        GL.glUniform4f(self._uloc(prog, "uFill"), *fill)
        GL.glUniform1f(self._uloc(prog, "uSize"), size)
        GL.glUniform1f(self._uloc(prog, "uRim"),
                       (2.5 if selected else 1.75) * ratio)
        if hidden:
            GL.glDepthMask(False)
        else:
            GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glBindVertexArray(batch.vao)
        GL.glDrawArrays(GL.GL_POINTS, 0, batch.count)
        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glDepthMask(True)

    def _draw_picked_cloud_points(self, obj, gpu, mvp, picked):
        """The points picked out of a scan, larger and in the selection
        colour, over the scan they belong to."""
        held = self._cloud_pick_gl.get(obj.id)
        if held is None or held[0] is not picked:
            cloud = obj.shape
            pts = rebased(cloud.to_world(cloud.local[picked]), gpu.anchor)
            if held is None:
                batch = _LineBatch(pts, dynamic=True)
            else:
                batch = held[1]
                batch.update(pts)
            held = self._cloud_pick_gl[obj.id] = (picked, batch)
        batch = held[1]
        prog = self._point_prog
        self._use(prog)
        self._set_mvp(prog, mvp)
        GL.glUniform1f(self._uloc(prog, "uPointSize"),
                       self.point_size * 2.0 + 1.0)
        GL.glUniform3f(self._uloc(prog, "uColor"), *theme.SELECTION_COLOR)
        GL.glUniform1f(self._uloc(prog, "uColorMix"), 1.0)
        GL.glDepthFunc(GL.GL_LEQUAL)
        GL.glBindVertexArray(batch.vao)
        GL.glDrawArrays(GL.GL_POINTS, 0, batch.count)
        GL.glDepthFunc(GL.GL_LESS)

    def _end_clips(self, clips):
        self._clips_wanted = None
        for i in range(len(clips)):
            GL.glDisable(GL.GL_CLIP_DISTANCE0 + i)
        for prog in (self._mesh_prog, self._line_prog, self._thick_prog,
                     self._point_prog, self._marker_prog):
            self._set_clip_uniforms(prog, [])

    # ------------------------------------------------------------ point clouds

    def _cloud_budget(self, objects) -> int:
        """Which LOD levels this frame draws of the clouds in `objects`,
        and a note in the status bar when that is not all of them."""
        counts = []
        for obj in objects:
            gpu = self._gpu.get(obj.id)
            if gpu is not None and getattr(gpu, "cloud_count", 0):
                counts.append((gpu.cloud_levels, gpu.cloud_count))
        if not counts:
            if self.cloud_lod is not None:
                self.cloud_lod = None
            return 2
        level = cloud_level_budget(counts, self.point_budget)
        total = sum(c_all for _, c_all in counts)
        drawn = sum((c[level] if c is not None else c_all)
                    for c, c_all in counts)
        lod = (level, drawn, total)
        if lod != self.cloud_lod:
            self.cloud_lod = lod
            self._say_cloud_lod()
        return level

    def cloud_lod_note(self) -> str:
        """What the frame is doing about the point budget, for people."""
        lod = self.cloud_lod
        if lod is None or lod[1] >= lod[2]:
            return ""
        return (f"Point clouds thinned to level {lod[0]}: drawing "
                f"{lod[1]:,} of {lod[2]:,} points")

    def _say_cloud_lod(self):
        note = self.cloud_lod_note()
        win = self.window()
        bar = getattr(win, "statusBar", None)
        if bar is None or win is self:
            return
        try:
            if note:
                bar().showMessage(note, 6000)
            else:
                bar().clearMessage()
        except Exception:                                # noqa: BLE001
            pass                    # a status line is never worth a frame

    def _draw_cloud(self, gpu, obj, mvp, color, selected: bool,
                    max_level: int):
        count = gpu.cloud_count
        if gpu.cloud_levels is not None:
            count = gpu.cloud_levels[min(max_level, len(gpu.cloud_levels) - 1)]
        if count:
            self._clouds_in_frame = True
            prog = self._point_prog
            self._use(prog)
            self._set_mvp(prog, mvp)
            GL.glUniform1f(self._uloc(prog, "uPointSize"),
                           self.point_size * (1.5 if selected else 1.0))
            GL.glUniform3f(self._uloc(prog, "uColor"), *color)
            # Coloured points keep their colour, tinted when selected so
            # the scan still reads as a scan; uncoloured ones take the
            # object's colour, or the selection colour outright.
            if selected:
                mix = 0.6 if gpu.cloud_colored else 1.0
            else:
                mix = 0.0 if gpu.cloud_colored else 1.0
            GL.glUniform1f(self._uloc(prog, "uColorMix"), mix)
            GL.glBindVertexArray(gpu.cloud_vao)
            GL.glDrawArrays(GL.GL_POINTS, 0, int(count))
        picked = self.selection.cloud_points.get(obj.id)
        if picked is not None and len(picked):
            self._draw_picked_cloud_points(obj, gpu, mvp, picked)
        if selected:
            mn, mx = obj.bbox()
            segs = rebased(_bbox_segments(mn, mx), gpu.anchor)
            self._preview.update(segs)
            self._draw_lines(self._preview, mvp,
                             (*self._selection_color(obj.id), 1.0))

    def _draw_ground_shadow(self, mvp, objects):
        """Flatten object triangles onto z=0 as a soft dark stamp."""
        squash = np.eye(4)
        squash[2, 2] = 0.0
        squash[2, 3] = 0.01                 # hair above the plane
        # squash flattens in world space, so it goes on before each
        # object's anchor is folded back in — the anchor's own z has to
        # flatten with the geometry's.
        base = np.asarray(mvp, np.float64) @ squash
        smvp = base.astype(np.float32)
        self._use(self._line_prog)
        # through _set_mvp, so the squashed matrix is recorded as what the
        # program holds — the edge pass after this one has to know to put the
        # real one back
        self._set_color4(self._line_prog, (0.02, 0.02, 0.03, 0.30))
        GL.glDepthMask(False)
        # The picture's alpha stays opaque: Qt lays the pane over the window
        # by it, and a stamp that thinned it let the window show through as
        # a pale patch.
        GL.glBlendFuncSeparate(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA,
                               GL.GL_ZERO, GL.GL_ONE)
        for obj in objects:
            gpu = self._gpu.get(obj.id)
            if gpu is None or not gpu.tri_count:
                continue
            b = obj.mesh.bounds() if obj.mesh_ready else None
            if b is None or b[0][2] < -1e-6:
                continue                    # below the plane: no stamp
            self._set_mvp(self._line_prog,
                          smvp if gpu.anchor is None
                          else anchored(base, gpu.anchor))
            if not vao_guard.valid(gpu.tri_vao, "shadow stamp"):
                continue
            GL.glBindVertexArray(gpu.tri_vao)
            GL.glDrawElements(GL.GL_TRIANGLES, gpu.tri_count,
                              GL.GL_UNSIGNED_INT, ctypes.c_void_p(0))
        GL.glDepthMask(True)
        _blend_over()

    def _draw_text_background(self, text, mvp, anchor, light: bool):
        """The patch of drawing colour text sits on, hiding what lies
        behind it: pulled towards the eye past the nearest curve rank, so
        it covers every line in its own plane, with the lettering a hair
        further still."""
        a, b, c, d = text.frame_box()
        tris = rebased(np.array([a, b, c, a, c, d]), anchor)
        colour = (1.0, 1.0, 1.0) if light else theme.TEXT_BACKGROUND
        self._preview.update(tris)
        self._set_line_uniforms(mvp, (*colour, 1.0))
        self._nudge_depth(TEXT_BACKGROUND_NUDGE)
        GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
        GL.glPolygonOffset(-1.0, -1.0)
        GL.glBindVertexArray(self._preview.vao)
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, len(tris))
        GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
        self._nudge_curves(False)

    def _text_frame_dots(self, corners, mvp) -> np.ndarray:
        """The dotted frame round picked text, through its frame's
        `corners` as `mvp` takes them, its dots a fixed number of pixels
        apart however far the view is zoomed."""
        from ..core.text_object import dotted_frame
        clip = np.c_[corners, np.ones(len(corners))] @ np.asarray(
            mvp, float).T
        if (clip[:, 3] <= 1e-12).any():
            return np.zeros((0, 2, 3))    # a corner behind the eye
        width, height = self._target_size()
        screen = clip[:, :2] / clip[:, 3:] * (width / 2, height / 2)
        return dotted_frame(corners, screen, TEXT_FRAME_DOT_GAP_PX,
                            TEXT_FRAME_DOT_PX)

    def _draw_thick_segments(self, segments, mvp, color, width: float):
        """Fresh segments at an honest pixel width, capped drivers or not.

        The same uniforms _draw_edges sets on the thick program, minus
        the static mesh buffer.
        """
        if not len(segments):
            return
        self._preview_thick.update(np.asarray(segments, np.float32))
        self._draw_wide(self._preview_thick.vao, self._preview_thick.count,
                        mvp, color, width)

    def _draw_wide(self, vao, count, mvp, color, width: float):
        """Segment quads through the smooth line shader: `width` pixels
        wide, faded over a pixel at the edges rather than stepped."""
        prog = self._thick_prog
        self._use(prog)
        # one array per matrix, or a fresh one every object defeated
        # _set_mvp entirely
        self._set_mvp(prog, self._as_f32(mvp))
        self._set_uniform(prog, "uViewport", GL.glUniform2f,
                          *self._target_size())
        self._set_uniform(prog, "uWidthPx", GL.glUniform1f, float(width))
        self._set_uniform(prog, "uPixel", GL.glUniform1f, self._pixel_size())
        self._set_color4(prog, color)
        if not vao_guard.valid(vao, "wide lines"):
            return
        GL.glBindVertexArray(vao)
        GL.glDrawElements(GL.GL_TRIANGLES, count, GL.GL_UNSIGNED_INT,
                          ctypes.c_void_p(0))

    def _pen_px(self, obj) -> float:
        """The pixels an object's lines are drawn with: its screen width in
        the model, and on a sheet the millimetres it plots at, at the zoom
        the sheet is seen at, so the sheet shows the plot it prints as."""
        target = self._target
        if target is None or not target.px_per_mm:
            return self.scene.screen_width_of(obj)
        from ..core.layout import PLOT_HATCH_MM, PLOT_LINE_MM, plot_mm
        default = PLOT_HATCH_MM if obj.kind == "hatch" else PLOT_LINE_MM
        return plot_mm(self.scene.print_width_of(obj), default)             * target.px_per_mm

    def _pixel_size(self) -> float:
        """One pixel of the picture in the pixels widths are given in."""
        ratio = (self._target.ratio if self._target is not None
                 else self._pane_ratio)
        return 1.0 / ratio if ratio > 0 else 1.0

    def _lay_hatch_depth(self, fills, clips):
        """Write the depth of the hatch fills just drawn, and nothing else.
        They drew writing none, so that of two in one plane the one drawn
        last is seen; once all are down, what stands behind them must
        still be hidden by them. Set back as they were drawn, so the lines
        drawn over them keep in front."""
        self._nudge_curves(False)
        self._use(self._mesh_prog)
        GL.glColorMask(False, False, False, False)
        GL.glDepthMask(True)
        GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
        GL.glPolygonOffset(2.0, 2.0)
        try:
            for vao, count, omvp, oclips in fills:
                if clips:
                    self._want_clips(oclips)
                self._set_mvp(self._mesh_prog, omvp)
                if not vao_guard.valid(vao, "hatch fill"):
                    continue
                GL.glBindVertexArray(vao)
                GL.glDrawElements(GL.GL_TRIANGLES, count,
                                  GL.GL_UNSIGNED_INT, ctypes.c_void_p(0))
        finally:
            GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
            GL.glColorMask(True, True, True, True)
            if clips:
                self._want_clips(clips)

    @staticmethod
    def _ghost_occludes(obj) -> bool:
        """Whether `obj`'s faces hide what is behind them in ghosted: a
        model's faces, not a drawing's fills, lettering or a clip plane."""
        from ..core.dimension import DimensionShape
        from ..core.level import LevelShape
        from ..core.text_object import TextShape
        return (obj.kind not in ("hatch", "picture")
                and obj.clip_plane is None
                and not isinstance(obj.shape,
                                   (TextShape, DimensionShape, LevelShape)))

    def _lay_ghost_depth(self, objects, mvp, view, clips, live):
        """The depth of the nearest face at every pixel, and no colour:
        ghosted faces write none of their own, so without it nothing knows
        what stands in front of what."""
        GL.glColorMask(False, False, False, False)
        GL.glDepthMask(True)
        GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
        GL.glPolygonOffset(1.0, 1.0)
        self._use(self._mesh_prog)
        try:
            for obj in objects:
                if isinstance(obj, _Batch) or not self._ghost_occludes(obj):
                    continue
                gpu = self._gpu.get(obj.id)
                if gpu is None or not gpu.tri_count \
                        or not vao_guard.valid(gpu.tri_vao, obj.kind):
                    continue
                model = live.get(obj.id)
                if model is not None:
                    omvp, _view, oclips = carried(mvp, view, clips,
                                                  gpu.anchor, model)
                else:
                    omvp = (np.asarray(mvp, np.float32) if gpu.anchor is None
                            else anchored(mvp, gpu.anchor))
                    oclips = anchored_clips(clips, gpu.anchor)
                if clips:
                    self._want_clips(oclips)
                self._set_mvp(self._mesh_prog, omvp)
                GL.glBindVertexArray(gpu.tri_vao)
                GL.glDrawElements(GL.GL_TRIANGLES, gpu.tri_count,
                                  GL.GL_UNSIGNED_INT, ctypes.c_void_p(0))
        finally:
            GL.glColorMask(True, True, True, True)
            GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
            if clips:
                self._want_clips(clips)

    @staticmethod
    def _draw_ghost_hidden(draw):
        """`draw` only where a nearer face hides it, writing no depth."""
        GL.glDepthFunc(GL.GL_GREATER)
        GL.glDepthMask(False)
        try:
            draw()
        finally:
            GL.glDepthMask(True)
            GL.glDepthFunc(GL.GL_LESS)

    def _draw_selected_behind(self, behind, clips):
        """The outlines of what is selected, faint and thin, where something
        in front hides them: a picked solid behind a wall is still seen to
        be picked, and where it is. Only the hidden part, so what is in
        sight keeps its own full outline."""
        if not behind:
            return
        GL.glDepthFunc(GL.GL_GREATER)
        GL.glDepthMask(False)
        try:
            for gpu, omvp, oclips, color, rank, hatch in behind:
                if clips:
                    self._want_clips(oclips)
                self._draw_edges(gpu, omvp, (*color[:3], HIDDEN_SELECTION_ALPHA),
                                 HIDDEN_SELECTION_WIDTH, hatch=hatch, rank=rank)
        finally:
            GL.glDepthMask(True)
            GL.glDepthFunc(GL.GL_LESS)
            if clips:
                self._want_clips(clips)

    def _draw_part_hover(self, mvp, view, clips, drawn, live):
        """The face or edge a click would take, over the finished model, so
        that moving along it never takes an object out of its batch. The
        outline shows through what stands in front: in the other panes the
        part is often behind something."""
        if self._part_hover is None:
            return
        obj_id, kind, index = self._part_hover
        obj = next((o for o in drawn if o.id == obj_id), None)
        gpu = self._gpu.get(obj_id)
        if (obj is None or gpu is None or not obj.mesh_ready
                or obj.mesh.uid != self._part_mesh
                or self.selection.rebuilding == obj_id):
            return
        key = (self._part_mesh, kind, index)
        if self._part_drawn is None or self._part_drawn[0] != key:
            self._part_drawn = (key, part_outline(obj.mesh, kind, index))
        fill, outline = self._part_drawn[1]
        model = live.get(obj_id)
        if model is not None:
            omvp, _view, oclips = carried(mvp, view, clips, gpu.anchor, model)
        else:
            omvp = self._anchored(mvp, gpu.anchor)
            oclips = anchored_clips(clips, gpu.anchor)
        if clips:
            self._want_clips(oclips)
        self._nudge_curves(False)
        if len(fill):
            pts = uploadable(obj.mesh, fill, gpu.anchor)
            self._preview.update(pts)
            self._set_line_uniforms(omvp, (*theme.PART_HOVER_COLOR, 0.35))
            GL.glBindVertexArray(self._preview.vao)
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, len(pts))
        if len(outline):
            segs = uploadable(obj.mesh, outline, gpu.anchor)
            GL.glDisable(GL.GL_DEPTH_TEST)
            self._draw_thick_segments(segs, omvp, theme.CONTROL_POINT_EDGE,
                                      PART_HOVER_HALO_PX)
            self._draw_thick_segments(
                segs, omvp, (*theme.PART_HOVER_COLOR, 1.0), PART_HOVER_PX)
            GL.glEnable(GL.GL_DEPTH_TEST)
        if self._part_dot is not None:
            self._draw_point_markers(omvp, np.array([self._part_dot], float),
                                     theme.CONTROL_POINT_EDGE, True,
                                     anchor=gpu.anchor)
        if clips:
            self._want_clips(clips)

    def _draw_clashes(self, mvp, view, clips, live):
        """The edges of parts that run into others, in red over all."""
        ids = getattr(self.selection, "clashes", None)
        if not ids or self._target is not None:
            return
        red = (*theme.CLASH_COLOR, 1.0)
        GL.glDisable(GL.GL_DEPTH_TEST)
        for oid in ids:
            gpu = self._gpu.get(oid)
            if gpu is None:
                continue
            model = live.get(oid)
            omvp = (self._anchored(mvp, gpu.anchor) if model is None else
                    carried(mvp, view, clips, gpu.anchor, model)[0])
            self._draw_edge_lines(gpu, omvp, red, JOINT_PART_PX)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def _draw_joint(self, mvp, view, clips, drawn, live):
        """The lit joint over the finished model: the edges of the part
        that moves, and the axis it moves on."""
        joint_id = getattr(self.selection, "joint_lit", None)
        if joint_id is None or self._target is not None:
            return
        key = (joint_id, self.scene.revision)
        if self._joint_kept is None or self._joint_kept[0] != key:
            from ..core import joints
            self._joint_kept = (key, joints.lit(self.scene, joint_id))
        if self._joint_kept[1] is None:
            return
        ids, base_id, axis = self._joint_kept[1]
        gold = (*theme.PART_HOVER_COLOR, 1.0)
        GL.glDisable(GL.GL_DEPTH_TEST)
        for obj in drawn:
            gpu = self._gpu.get(obj.id) if obj.id in ids else None
            if gpu is None:
                continue
            model = live.get(obj.id)
            omvp = (self._anchored(mvp, gpu.anchor) if model is None else
                    carried(mvp, view, clips, gpu.anchor, model)[0])
            self._draw_edge_lines(gpu, omvp, gold, JOINT_PART_PX)
        carry = live.get(base_id)
        if carry is not None:
            axis = axis @ carry[:3, :3].T + carry[:3, 3]
        segs = rebased(axis, self._frame_anchor).reshape(-1, 2, 3)
        self._draw_thick_segments(segs, mvp, theme.CONTROL_POINT_EDGE,
                                  PART_HOVER_HALO_PX)
        self._draw_thick_segments(segs, mvp, (*theme.SELECTION_COLOR, 1.0),
                                  PART_HOVER_PX)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def _draw_edges(self, gpu, mvp, color, width: float,
                    hatch: bool = False, rank: int = 0,
                    figure: bool = False):
        """Object edges at a given pixel width, through the screen-space
        quad shader: smooth, and as wide as asked on any driver.

        A curve, whose lines are all there is of it, is drawn a hair
        nearer than it is: lying exactly on a mesh's edge or a face's, the
        two fought for the same depth and the curve came and went. A
        touch, so a face a real distance in front still hides it.

        A hatch's lines are not: on a flat drawing every line lies in the
        same plane, and a hatch nudged as far as the outlines and glazing
        over it took every crossing it happened to be drawn first at,
        leaving them dashed. Lines lie over hatches, as on paper.

        A dimension's arrowheads are triangles, but it is lines all the
        same, and is nudged by its rank like any curve (`figure`)."""
        self._nudge_curves(not hatch and (figure or not getattr(
            gpu, "tri_count", 0)), rank)
        if hatch:
            GL.glDepthMask(False)      # see _drawn_objects
            try:
                self._draw_edge_lines(gpu, mvp, color, width)
            finally:
                GL.glDepthMask(True)
            return
        self._draw_edge_lines(gpu, mvp, color, width)

    @staticmethod
    def _lead_indices(obj, gpu) -> int:
        """How many triangle indices a hatch's own face takes, ahead of its
        dots: counted once per upload and kept on it."""
        lead = getattr(gpu, "_lead_indices", None)
        if lead is None or lead[0] != gpu.mesh_key:
            faces = obj.mesh.face_of_triangle
            n = int(np.count_nonzero(faces == 0)) * 3 if len(faces) else 0
            lead = gpu._lead_indices = (gpu.mesh_key, n)
        return lead[1]

    def _line_ranks(self) -> dict:
        """Which line lies over which where they coincide: a dimension over
        every other line, then the heavier pen, and between equal pens the
        layer higher in the list. A rank per
        object, 0 at the bottom; hatches have none, being under every line.

        Only what is in sight is ranked: every rank brings a line nearer,
        and ranks spent on switched-off layers brought the top ones so far
        forward that curves showed through the faces in front of them.

        Worked out once per change to the drawing's looks, objects or
        layers, not per frame and not for a move: a frame only looks the
        ranks up."""
        scene = self.scene
        layers = scene.layers.all()
        key = (SceneObject.look_epoch, SceneObject.structure_epoch,
               len(scene.objects), scene.showing_only,
               tuple((layer.id, layer.lineweight, layer.screen_pinned,
                      layer.visible, layer.parent) for layer in layers))
        cached = scene.line_ranks       # on the scene, for every pane
        if cached is not None and cached[0] == key:
            return cached[1]
        from ..core.dimension import DimensionShape
        place = {layer.id: i for i, layer in enumerate(layers)}
        keys = {o.id: (isinstance(o.shape, DimensionShape),
                       scene.screen_width_of(o), -place.get(o.layer_id, 0))
                for o in scene.visible_objects() if o.kind != "hatch"}
        order = {k: i for i, k in enumerate(sorted(set(keys.values())))}
        ranks = {oid: min(order[k], MAX_LINE_RANK)
                 for oid, k in keys.items()}
        scene.line_ranks = (key, ranks)
        return ranks

    def _nudge_curves(self, on, rank: int = 0):
        """Draw what follows a hair nearer (a curve) or as it is. Switched
        only when it changes: set per object, it was two GL calls each. So
        whatever draws faces switches it off first, or faces after a curve
        come forward too, over their own edges and what stands before them.

        The higher its rank (_line_ranks), the nearer: two lines lying on
        each other, a wall's outline on a pane's, fought pixel by pixel for
        a depth the rounding made a little different along each, and came
        out dashed. Each rank is a few steps of the depth buffer apart,
        more than the rounding, so the order holds."""
        self._nudge_depth(line_nudge(rank) if on else 0.0)

    def _nudge_depth(self, amount: float):
        """Draw what follows `amount` of the depth buffer nearer, the same
        amount at every depth. Narrowing the range from the far end alone
        moved a thing by `amount` times its own depth: with the near plane
        drawn up to the nearest object, a roof's depth was next to nothing
        and so was every nudge on it, and a hatch a rank below came through
        the one above as a smudge that came and went with the zoom."""
        amount = min(amount, DEPTH_HEADROOM)
        if getattr(self, "_curves_nudged", 0.0) == amount:
            return
        GL.glDepthRange(DEPTH_HEADROOM - amount, 1.0 - amount)
        self._curves_nudged = amount

    def _draw_edge_lines(self, gpu, mvp, color, width: float):
        if gpu.thick_count:
            self._draw_wide(gpu.thick_vao, gpu.thick_count, mvp, color, width)
            return
        self._set_line_uniforms(mvp, color)
        self._line_width(width)
        GL.glBindVertexArray(gpu.line_vao)
        GL.glDrawArrays(GL.GL_LINES, 0, gpu.line_count)

    def _draw_isos(self, gpu, mvp, color):
        if gpu.iso_thick_count:
            self._draw_wide(gpu.iso_thick_vao, gpu.iso_thick_count, mvp,
                            color, 1.0)
            return
        self._set_line_uniforms(mvp, color)
        self._line_width(1.0)
        GL.glBindVertexArray(gpu.iso_vao)
        GL.glDrawArrays(GL.GL_LINES, 0, gpu.iso_count)

    def _drawing_through(self):
        """The detail the running command is drawing through, or None.

        Never for a paper command: one of those inside a detail is still
        writing on the paper. A curve command says "any" and means it — in a
        detail it draws in the model, on bare paper it draws on the sheet — so
        the entered detail is what decides for it. Everything that has to turn
        one space into the other asks this, so there is one answer.
        """
        if self.space == "model" or self.point_space == "paper":
            return None
        return self.layout_view._entered()

    def active_cplane(self):
        """The plane being drawn on right now.

        Inside a detail that is the plane the detail looks at, because that is
        where its picks land: on the world plane instead, a rectangle drawn in
        a front view has both corners on one line of it and comes out
        degenerate, and a circle comes out lying flat, edge-on to the view it
        was drawn in.
        """
        detail = self._drawing_through()
        if detail is None:
            return self.cplane
        from .layout_view import detail_plane
        return detail_plane(detail)

    def _detail_eye(self):
        """The detail everything is being seen through, as a camera, or None.

        Unlike `_drawing_through` this does not care what a running command
        wants: picking an object inside a detail is looking at the model
        whether anything is running or not.
        """
        if self.space == "model":
            return None
        detail = self.layout_view._entered()
        if detail is None:
            return None
        from .layout_view import DetailEye
        return DetailEye(self.layout_view, detail)

    def _eye(self):
        """What screen positions are measured through: a detail, or the
        camera. Everything that projects to pick or to snap asks this."""
        return self._detail_eye() or self.camera

    def _live_gumball(self):
        """The gumball a press, a hover or a keystroke is talking to.

        On bare paper what is picked is a sheet item, and the sheet's own
        gumball moves it in millimetres. Anywhere else — the model window, or
        inside a detail, where what is picked is a model object — it is the
        model's. One question, asked in every place that routes to a handle,
        so the three of them can never disagree about which one is live.
        """
        if self.space != "model" and self.layout_view._entered() is None:
            return self.layout_view.gumball
        return self.gumball

    def _pick_mode(self) -> str:
        """The display mode picking should believe.

        Inside a detail that is the detail's own: a wireframe view has no
        faces to hit, whatever the model window behind it is set to.
        """
        if self.space != "model":
            detail = self.layout_view._entered()
            if detail is not None:
                return detail.display_mode
        return self.display_mode

    def _on_paper(self, pts) -> np.ndarray:
        """Points as paper millimetres, wherever they came from.

        A model point picked through a detail has to come back out through
        the same window it went in, or it lands on the sheet at the model's
        own numbers.
        """
        arr = np.asarray(pts, float).reshape(-1, 3)
        entered = self._drawing_through()
        if entered is None:
            return arr
        from ..core.layout import detail_project
        out = np.zeros_like(arr)
        for i, p in enumerate(arr):
            out[i, :2] = detail_project(entered, p)
        return out

    def _world_per_pixel(self, point) -> float:
        """How long one screen pixel is in the model, at `point`."""
        cam = self.camera
        h = max(self.height(), 1)
        tan = math.tan(math.radians(cam.fov) / 2.0)
        if cam.projection == "parallel":
            return 2.0 * cam.distance * tan / h
        forward = np.asarray(cam.target, float) - np.asarray(cam.position,
                                                             float)
        norm = float(np.linalg.norm(forward)) or 1.0
        depth = float(np.dot(np.asarray(point, float)
                             - np.asarray(cam.position, float),
                             forward / norm))
        return 2.0 * max(depth, 1e-9) * tan / h

    def _snap_to_draw(self):
        """The snap to mark: the one under a point being picked, or under a
        grip or sheet item being dragged, which lands where a pick would."""
        if self.point_mode or (self.space != "model"
                               and self.layout_view.dragging()):
            return self._active_snap
        return None

    def _snap_off_axis(self):
        """With a direction held, the snap that set the distance and the
        point it puts on the axis, when the two lie apart."""
        if self.space != "model" or not self.point_mode:
            return None
        snap = self._active_snap
        locked = self._locked_axis() or self.point_axis
        if snap is None or locked is None:
            return None
        base, axis = (np.asarray(v, float) for v in locked)
        unit = normalize(axis)
        at = np.asarray(snap[0], float)
        on = base + float(np.dot(at - base, unit)) * unit
        if np.linalg.norm(at - on) <= self._world_per_pixel(at):
            return None
        return at, on

    def _marked_snap(self):
        snap = self._snap_to_draw()
        # a gumball or a control point being dragged lands where a pick would
        if snap is None and (
                getattr(getattr(self, "gumball", None), "drag", None)
                is not None or getattr(self, "_cv_drag", None) is not None):
            snap = self._active_snap
        return snap

    def _draw_preview(self, mvp):
        pts = self._preview_data
        markers = self._marker_points
        if self.space != "model" and self._drawing_through() is not None:
            pts = self._on_paper(pts) if len(pts) else pts
            markers = [self._on_paper([m])[0] for m in markers]
        snap = self._marked_snap()
        # An elevator standing before the first point has no leg drawn
        # against it, so without the axis itself on screen Ctrl looks like
        # it did nothing at all.
        held = (self._locked_axis()
                if self.point_mode and self.space == "model" else None)
        guides = (self.snaps.guides if self.point_mode and self.space == "model"
                  else [])
        if (len(pts) == 0 and not markers and snap is None and held is None
                and not guides):
            return
        off = self._snap_off_axis()
        segs = [pts] if len(pts) else []
        size = (5.0 / max(self.layout_view.px_per_mm, 1e-6)
                if self.space != "model" else self.camera.distance * 0.008)
        GL.glDisable(GL.GL_DEPTH_TEST)
        if held is not None:
            # under everything else, and faint: it is the rule being drawn
            # against, not a thing being drawn
            self._preview.update(rebased(
                _axis_guide(held[0], held[1], self.camera.distance * 4.0),
                self._frame_anchor))
            self._draw_lines(self._preview, mvp,
                             (*theme.SELECTION_COLOR, 0.35), 1.0)
        if off is not None:
            # from the snap across to where it puts the point on the axis
            self._preview.update(rebased(
                np.asarray(off, float), self._frame_anchor))
            self._draw_lines(self._preview, mvp,
                             (*theme.SELECTION_COLOR, 0.8), 1.2)
        if guides:
            if self._guide_rails:
                # a line between two guides is a whole line, run out of view
                drawn = [_axis_guide(a, np.subtract(b, a),
                                     self.camera.distance * 4.0)
                         if a in guides and b in guides
                         else np.asarray((a, b), float)
                         for a, b in self._guide_rails]
                self._preview.update(rebased(
                    np.asarray(drawn, float).reshape(-1, 3),
                    self._frame_anchor))
                self._draw_lines(self._preview, mvp,
                                 (*theme.SELECTION_COLOR, 0.5), 1.0)
            axes = self.camera.right_up()
            self._preview.update(rebased(np.concatenate(
                [_guide_marker(np.asarray(g, float), *axes, size)
                 for g in guides]), self._frame_anchor))
            self._draw_lines(self._preview, mvp,
                             (*theme.SELECTION_COLOR, 0.9), 1.6)
        if segs:
            allpts = np.concatenate(segs)
            color = ((1.0, 1.0, 1.0, 0.95) if self._preview_tangent
                     else (*theme.SELECTION_COLOR, 0.9))
            self._preview.update(rebased(allpts, self._frame_anchor))
            self._draw_lines(self._preview, mvp, color, 1.6)
        # The snap itself is named in the draw readout; only a
        # projected one is drawn, as a faint line down to a plain point
        # marker where the point will land.
        if snap is not None and self._projecting():
            if self.space != "model":
                # a snap inside a detail is a model point drawn on the
                # paper, so bring it back through the window
                if self._drawing_through() is not None:
                    at = self._on_paper([snap[0]])[0]
                else:
                    at = np.asarray(snap[0], float)
                axes = (np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0]))
            else:
                at = np.asarray(snap[0], float)
                axes = self.camera.right_up()
                # a fixed number of pixels where the snap is, not a share
                # of the distance to the camera's target
                size = self._world_per_pixel(at) * SNAP_MARKER_PX
            down = np.asarray(self.snaps.projected(snap[0]), float)
            if self.space != "model":
                down = self._on_paper([down])[0]
            self._preview.update(rebased(np.stack([at, down]),
                                         self._frame_anchor))
            self._draw_lines(self._preview, mvp,
                             (*theme.SELECTION_COLOR, 0.35), 1.0)
            r, u = (np.asarray(a, np.float32) * size * 0.5 for a in axes)
            segs = np.concatenate([np.stack([down - r, down + r]),
                                   np.stack([down - u, down + u])])
            self._preview.update(rebased(segs, self._frame_anchor))
            self._draw_lines(self._preview, mvp,
                             _snap_marker_color(self.space), 2.0)
        if markers:
            # the picked points as the points they are, over their legs
            self._draw_point_markers(mvp, markers,
                                     (*theme.SELECTION_COLOR, 0.85), False,
                                     anchor=self._frame_anchor)
        if snap is not None:
            self._draw_point_markers(mvp, [self._as_drawn(snap[0])],
                                     (*theme.SELECTION_COLOR, 1.0), False,
                                     anchor=self._frame_anchor)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def _draw_control_points(self, mvp):
        if self._add_point is not None:
            # an undo, a command or points off since the cursor last moved
            oid = self._add_point[0]
            obj = self.scene.get(oid)
            kept = self._places_cache.get(oid)
            if (self.point_mode or oid not in self.cv_enabled or obj is None
                    or kept is None or kept.shape is not obj.shape):
                self._add_point = None
        if not self.cv_enabled:
            return
        w, h = self.width(), self.height()
        right, up = self.camera.right_up()
        GL.glDisable(GL.GL_DEPTH_TEST)
        for obj_id in list(self.cv_enabled):
            obj = self.scene.get(obj_id)
            if obj is None:
                self.cv_enabled.discard(obj_id)
                continue
            pts, grid = self._cv_entry(obj)
            if pts is None or len(pts) < 2:
                continue
            # control polygon (or control net for surfaces)
            segs = []
            if grid is not None and grid[0] == "points":
                pass
            elif grid is None:
                segs.append(np.stack([pts[:-1], pts[1:]], axis=1))
            elif grid[0] == "ring":           # a trimmed face's outline
                ring = pts[:grid[1]]
                segs.append(np.stack([ring, np.roll(ring, -1, axis=0)], axis=1))
            else:
                nu, nv = grid
                net = pts.reshape(nu, nv, 3)
                for i in range(nu):
                    segs.append(np.stack([net[i, :-1], net[i, 1:]], axis=1))
                for j in range(nv):
                    segs.append(np.stack([net[:-1, j], net[1:, j]], axis=1))
            if segs:
                poly = np.concatenate(segs).reshape(-1, 3)
                self._preview.update(rebased(poly, self._frame_anchor))
                self._draw_lines(self._preview, mvp, theme.CONTROL_NET, 1.0)
            # Each point is a small square facing the screen, at the same size
            # on the glass wherever it is, with a dark border round it so it
            # reads on a pale object as well as against the background. The
            # held ones are gold and larger, so you can see which of them the
            # gumball has hold of.
            picked = set(self.selection.subobjects_of(obj_id, "cv"))
            for held in (False, True):
                keep = [i for i in range(len(pts)) if (i in picked) == held]
                if not keep:
                    continue
                at = pts[keep]
                half = cv_marker_size(at, self.camera, w, h,
                                      CV_HELD_PX if held else CV_MARK_PX)
                fill = (theme.SELECTION_COLOR + (1.0,) if held
                        else theme.CONTROL_POINT + (1.0,))
                quads = cv_marker_quads(at, right, up, half)
                self._preview.update(rebased(quads, self._frame_anchor))
                self._set_line_uniforms(mvp, fill)
                GL.glBindVertexArray(self._preview.vao)
                GL.glDrawArrays(GL.GL_TRIANGLES, 0, len(quads))
                edge = cv_marker_outline(at, right, up, half)
                self._preview.update(rebased(edge, self._frame_anchor))
                self._draw_lines(self._preview, mvp,
                                 theme.CONTROL_POINT_EDGE, 1.5)
        if self._add_point is not None and not self._capturing:
            self._draw_point_markers(
                mvp, np.array([self._add_point[1].point], float),
                theme.CONTROL_POINT_EDGE, True, anchor=self._frame_anchor)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def _draw_held_points(self, mvp):
        """The points a Ctrl+Shift click holds, as a held control point is
        drawn: a gold square the same size on the glass wherever it is."""
        held = [(oid, i) for oid, kind, i in self.selection.subobjects
                if kind == "vertex"]
        at = []
        for oid, i in held:
            obj = self.scene.get(oid)
            if obj is None:
                continue
            pts = self.held_points(obj)
            if 0 <= i < len(pts):
                at.append(pts[i])
        if at:
            at = np.asarray(at, float)
            w, h = self.width(), self.height()
            right, up = self.camera.right_up()
            half = cv_marker_size(at, self.camera, w, h, CV_HELD_PX)
            GL.glDisable(GL.GL_DEPTH_TEST)
            quads = cv_marker_quads(at, right, up, half)
            self._preview.update(rebased(quads, self._frame_anchor))
            self._set_line_uniforms(mvp, theme.SELECTION_COLOR + (1.0,))
            GL.glBindVertexArray(self._preview.vao)
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, len(quads))
            edge = cv_marker_outline(at, right, up, half)
            self._preview.update(rebased(edge, self._frame_anchor))
            self._draw_lines(self._preview, mvp, theme.CONTROL_POINT_EDGE,
                             1.5)
            GL.glEnable(GL.GL_DEPTH_TEST)
        # a held edge seen end on has no length to draw, and what a list
        # row points at, a point or such an edge, is the same round disc
        discs = self._held_edges_end_on()
        pointed = getattr(self, "_hover_point", None)
        if pointed is not None:
            discs.append(np.asarray(pointed, float))
        if discs:
            self._draw_point_markers(
                mvp, np.asarray(discs, float), theme.CONTROL_POINT_EDGE,
                True, anchor=self._frame_anchor,
                fill=(*theme.SELECTION_COLOR, 1.0))

    def _held_edges_end_on(self) -> list:
        """Where each held edge that is drawn as a point lies."""
        if self.space != "model":
            return []
        eye = lifted(self._eye())
        w, h = self.width(), self.height()
        out = []
        for entry in self.selection.subobjects:
            if entry[1] != "edge":
                continue
            obj = self.scene.get(entry[0])
            if (obj is None or not obj.mesh_ready
                    or self._end_on_spot(obj, entry[2], eye, w, h) is None):
                continue
            at = self._end_on_point(entry)
            if at is not None:
                out.append(at)
        return out

    def _draw_combs(self, mvp):
        """Curvature combs: quills perpendicular to the curve, length
        proportional to curvature."""
        if not self.comb_enabled:
            return
        from ..core import geometry as _g
        from OCP.BRepLProp import BRepLProp_CLProps
        GL.glDisable(GL.GL_DEPTH_TEST)
        for obj_id in list(self.comb_enabled):
            obj = self.scene.get(obj_id)
            if obj is None or obj.kind != "curve":
                self.comb_enabled.discard(obj_id)
                continue
            quills = []
            envelope = []
            max_k = 1e-12
            samples = []
            for edge in _g.edges_of(obj.shape):
                ad = _g.occ.edge_adaptor(edge)
                t0, t1 = ad.FirstParameter(), ad.LastParameter()
                props = BRepLProp_CLProps(ad, 2, 1e-9)
                for i in range(81):
                    t = t0 + (t1 - t0) * i / 80
                    props.SetParameter(t)
                    p = props.Value()
                    k = props.Curvature()
                    n = _g.gp_Dir()
                    if k > 1e-12:
                        try:
                            props.Normal(n)
                        except Exception:
                            k = 0.0
                    samples.append((np.array([p.X(), p.Y(), p.Z()]),
                                    np.array([n.X(), n.Y(), n.Z()]), k))
                    max_k = max(max_k, k)
            scale = self.camera.distance * 0.12 / max_k
            prev_tip = None
            for (p, n, k) in samples:
                tip = p - n * k * scale
                quills.append(np.stack([p, tip]))
                if prev_tip is not None:
                    envelope.append(np.stack([prev_tip, tip]))
                prev_tip = tip
            for segs, color, width in (
                    (quills, (0.9, 0.45, 0.85, 0.55), 1.0),
                    (envelope, (0.9, 0.45, 0.85, 0.9), 1.4)):
                if segs:
                    arr = rebased(np.concatenate(segs),
                                  self._frame_anchor)
                    self._preview.update(arr)
                    self._draw_lines(self._preview, mvp, color, width)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def _draw_shown_edges(self, mvp):
        """ShowEdges: every edge, the naked ones, or both, drawn on top
        in the colour its panel set. Naked edges go wider, so they still
        stand out when all edges are on."""
        scene = self.scene
        if not scene.edges_shown:
            return
        if not (scene.edges_show_all or scene.edges_show_naked):
            return
        color = (*scene.edges_color[:3], 1.0)
        everything, naked = [], []
        for obj_id in list(scene.edges_shown):
            obj = scene.get(obj_id)
            if obj is None:
                scene.edges_shown.discard(obj_id)
                continue
            if not getattr(obj, "visible", True):
                continue
            all_segs, naked_segs = self._shown_edges_entry(obj)
            if scene.edges_show_all and len(all_segs):
                everything.append(all_segs)
            if scene.edges_show_naked and len(naked_segs):
                naked.append(naked_segs)
        GL.glDisable(GL.GL_DEPTH_TEST)
        for parts, width in ((everything, 2.0), (naked, 3.5)):
            if parts:
                segs = rebased(np.concatenate(parts).reshape(-1, 3),
                               self._frame_anchor)
                self._draw_thick_segments(segs.reshape(-1, 2, 3), mvp,
                                          color, width)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def _shown_edges_entry(self, obj) -> tuple:
        """(all, naked) as (N, 2, 3) segments, kept until the shape
        changes."""
        mesh = getattr(obj, "mesh", None)
        key = getattr(mesh, "uid", None)
        entry = self._shown_edges_cache.get(obj.id)
        if entry is None or entry[0] != key or key is None:
            entry = (key, *shown_edge_segments(obj.shape))
            self._shown_edges_cache[obj.id] = entry
        return entry[1], entry[2]

    def _draw_direction_arrows(self, mvp):
        """Which way each curve runs, and which way each surface faces.

        Rhino's Dir, and always on paths. The arrows are a fixed length
        on the glass, like the control point markers, so a curve receding
        from you does not end up with hedgehogs at the near end and specks
        at the far one.
        """
        from ..core import toolpath
        for obj_id in list(self.dir_enabled):
            if self.scene.get(obj_id) is None:
                self.dir_enabled.discard(obj_id)
        shown = [self.scene.get(i) for i in self.dir_enabled]
        shown += [o for o in self.scene.shown_with_text()
                  if toolpath.is_path(o) and o.id not in self.dir_enabled]
        if not shown:
            return
        w, h = self.width(), self.height()
        right, up = self.camera.right_up()
        fwd = np.cross(right, up)
        GL.glDisable(GL.GL_DEPTH_TEST)
        for obj in shown:
            arrows = self._dir_entry(obj)
            if not len(arrows):
                continue
            if obj.kind == "curve":
                fit = arrows_that_fit(arrows[:, 0], self.camera, w, h,
                                      ARROW_GAP_PX)
                if fit != len(arrows):
                    arrows = self._dir_entry(obj, fit)
                    if not len(arrows):
                        continue
            at, way = arrows[:, 0], arrows[:, 1]
            color, px = theme.DIRECTION_ARROW, ARROW_PX
            if obj.id == self.scene.turned:
                # evenly spaced, so turned round they stand where they stood
                way, color = -way, (*theme.PART_HOVER_COLOR, 0.95)
                px = ARROW_PX * 1.4
            length = cv_marker_size(at, self.camera, w, h, px)
            segs = arrow_segments(at, way, fwd, right, length)
            self._preview.update(rebased(segs, self._frame_anchor))
            self._draw_lines(self._preview, mvp, color, 1.5)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def _draw_missed_points(self, mvp):
        """The points of paths a robot run cannot reach, in red."""
        missed = getattr(self.selection, "missed_points", None)
        if not missed:
            return
        self._draw_point_markers(mvp, np.asarray(missed, float),
                                 theme.CONTROL_POINT_EDGE, False,
                                 anchor=self._frame_anchor,
                                 fill=(*theme.CLASH_COLOR, 1.0))

    def _draw_tcp_rings(self, mvp):
        """Each tool centre point drawn as the tools along a path are, a
        ring at the top of its line, and a dot where it works."""
        from ..core import toolpath
        shown = [o for o in self.scene.shown_with_text() if toolpath.is_tcp(o)]
        if not shown:
            return
        live = self._live_preview()
        segs, dots = [], []
        for obj in shown:
            try:
                ring = toolpath.tcp_ring(obj)
                dot = toolpath.tcp_of(obj)[0].reshape(1, 3)
            except Exception:                              # noqa: BLE001
                continue
            if obj.id in live:
                # carried by a drag, as the line they sit on is
                m = np.asarray(live[obj.id], float)
                ring = ring @ m[:3, :3].T + m[:3, 3]
                dot = dot @ m[:3, :3].T + m[:3, 3]
            segs.append(ring)
            dots.append(dot)
        if not segs:
            return
        color = (*toolpath.TOOLS_COLOR, 0.95)
        self._preview.update(rebased(np.concatenate(segs),
                                     self._frame_anchor))
        self._draw_lines(self._preview, mvp, color, 1.5)
        self._draw_point_markers(mvp, np.concatenate(dots),
                                 theme.CONTROL_POINT_EDGE, False,
                                 anchor=self._frame_anchor,
                                 fill=(*toolpath.TOOLS_COLOR, 1.0))

    def _draw_path_tools(self, mvp):
        """The tool along each selected path, as ToolAngle leaves
        it. Not for more than a few at once: each is worked out from the
        parts around it the first time it is seen."""
        from ..core import toolpath
        picked = [o for o in self.scene.shown_with_text()
                  if self.selection.is_selected(o.id) and toolpath.is_path(o)]
        if not picked or len(picked) > PATH_TOOLS_MOST:
            return
        segs = []
        for obj in picked:
            key = (obj.mesh.uid, toolpath.angles(obj))
            entry = self._tools_cache.get(obj.id)
            if entry is None or entry[0] != key:
                try:
                    found = toolpath.tools_of(self.scene, obj)
                except Exception:                          # noqa: BLE001
                    found = np.zeros((0, 3))
                entry = self._tools_cache[obj.id] = (key, found)
            segs.append(entry[1])
        segs = np.concatenate(segs) if segs else np.zeros((0, 3))
        if not len(segs):
            return
        self._preview.update(rebased(segs, self._frame_anchor))
        self._draw_lines(self._preview, mvp, (*theme.SELECTION_COLOR, 0.95),
                         1.5)

    def _clip_frames_in_sight(self) -> list:
        """The shown clipping planes whose middle is in sight: not cut away
        by another plane, and not covered by a face in front. A plane out
        of sight takes its arrow with it."""
        cutting = [(np.asarray(o, float), np.asarray(n, float))
                   for o, n, on in self._clip_frames() if on][:4]
        frames = [f for f in self._clip_frames(shown=True)
                  if not _cut_away_by_another(f, cutting)]
        hidden = self._cover_test(self.camera, self.display_mode,
                                  self._clip_vectors()) if frames else None
        if hidden is None:
            return frames
        return [f for f in frames if not hidden(f[0])]

    def _draw_clip_normals(self, mvp):
        """One arrow per clipping plane, pointing toward the visible side.

        A clipping plane is a rectangle and a rectangle looks the same from
        both sides, so until this was drawn there was nothing on screen that
        said which half of the model the plane was about to take. Drawn over
        the top of everything, because a plane lying flat against a face is
        exactly when you need to be told, unless an object in front hides
        the plane (`_clip_frames_in_sight`). Seen head on, a ring with a
        cross or a dot stands in for the arrow (`clip_end_on_marks`).
        """
        frames = self._clip_frames_in_sight()
        if not frames:
            return
        w, h = self.width(), self.height()
        passes = clip_normal_arrows(frames, self.camera, w, h)
        passes += [(segs, color) for _kind, segs, color
                   in clip_end_on_marks(frames, self.camera, w, h)]
        GL.glDisable(GL.GL_DEPTH_TEST)
        for segs, color in passes:
            # Through the screen-space quad shader: macOS and llvmpipe cap
            # glLineWidth at one pixel, and a hairline ring is no sign.
            self._draw_thick_segments(
                rebased(segs, self._frame_anchor).reshape(-1, 2, 3),
                mvp, color, CLIP_MARK_LINE_PX)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def _draw_selection_box(self, w, h):
        if not self._box_active or self._press_pos is None \
                or self._box_end is None:
            return
        def ndc(px, py):
            return (2 * px / max(w, 1) - 1, 1 - 2 * py / max(h, 1), 0.0)
        a = ndc(self._press_pos.x(), self._press_pos.y())
        b = ndc(self._box_end.x(), self._box_end.y())
        corners = np.array([
            a, (b[0], a[1], 0), (b[0], a[1], 0), b,
            b, (a[0], b[1], 0), (a[0], b[1], 0), a,
        ], np.float32)
        crossing = self._box_end.x() < self._press_pos.x()
        color = ((0.9, 0.9, 0.9, 0.8) if crossing
                 else (*theme.SELECTION_COLOR, 0.9))
        GL.glDisable(GL.GL_DEPTH_TEST)
        self._preview.update(corners)
        self._draw_lines(self._preview, np.eye(4, dtype=np.float32),
                         color, 1.0)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def _draw_frame_guides(self, w, h):
        """Cinema aspect-ratio frame guides with dimmed letterbox."""
        if not self.frame_aspect:
            return
        margin = 0.04
        avail_w = w * (1 - 2 * margin)
        avail_h = h * (1 - 2 * margin)
        if avail_w / avail_h > self.frame_aspect:
            fh = avail_h
            fw = fh * self.frame_aspect
        else:
            fw = avail_w
            fh = fw / self.frame_aspect
        x0, x1 = (w - fw) / 2, (w + fw) / 2
        y0, y1 = (h - fh) / 2, (h + fh) / 2

        def ndc(px, py):
            return (2 * px / w - 1, 1 - 2 * py / h, 0.0)

        GL.glDisable(GL.GL_DEPTH_TEST)
        # dim outside the frame
        quads = [
            (0, 0, w, y0), (0, y1, w, h),
            (0, y0, x0, y1), (x1, y0, w, y1),
        ]
        for (qx0, qy0, qx1, qy1) in quads:
            a, b = ndc(qx0, qy0), ndc(qx1, qy0)
            c, d = ndc(qx1, qy1), ndc(qx0, qy1)
            tris = np.array([a, b, c, a, c, d], np.float32)
            self._preview.update(tris)
            self._set_line_uniforms(np.eye(4, dtype=np.float32),
                                    (0.02, 0.02, 0.03, 0.55))
            GL.glBindVertexArray(self._preview.vao)
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, 6)
        # frame outline + centre cross
        corners = [ndc(x0, y0), ndc(x1, y0), ndc(x1, y1), ndc(x0, y1)]
        segs = []
        for i in range(4):
            segs.append(np.array([corners[i], corners[(i + 1) % 4]]))
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        cross = min(fw, fh) * 0.03
        segs.append(np.array([ndc(cx - cross, cy), ndc(cx + cross, cy)]))
        segs.append(np.array([ndc(cx, cy - cross), ndc(cx, cy + cross)]))
        pts = np.concatenate(segs).astype(np.float32)
        self._preview.update(pts)
        self._draw_lines(self._preview, np.eye(4, dtype=np.float32),
                         (0.95, 0.85, 0.55, 0.9), 1.4)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def _draw_axis_triad(self, view, w, h):
        """Small world-axis indicator in the bottom-left corner (NDC space)."""
        rot = view[:3, :3]
        size = 0.055
        aspect = w / max(h, 1)
        cx, cy = -0.92, -0.86
        origin = np.array([cx, cy, 0.0], np.float32)
        segs, colors = [], []
        for axis, color in (((1, 0, 0), theme.GRID_AXIS_X),
                            ((0, 1, 0), theme.GRID_AXIS_Y),
                            ((0, 0, 1), (0.35, 0.55, 0.9, 0.9))):
            d = rot @ np.asarray(axis, np.float32)
            tip = origin + np.array([d[0] * size / aspect, d[1] * size, 0.0],
                                    np.float32)
            segs.append(np.stack([origin, tip]))
            colors.append(color)
        GL.glDisable(GL.GL_DEPTH_TEST)
        identity = np.eye(4, dtype=np.float32)
        for seg, color in zip(segs, colors):
            self._preview.update(seg.astype(np.float32))
            self._draw_lines(self._preview, identity, color, 2.0)
        GL.glEnable(GL.GL_DEPTH_TEST)

    # ------------------------------------------------------------- public API

    def set_ghost(self, shape):
        """Translucent preview of a pending command result (or None).

        A pending detail view is a window onto the model rather than a shape,
        so there is nothing to tessellate: the sheet draws it the way it draws
        the details already on it.
        """
        from ..core.layout import (DetailView, Hatch, NorthArrow, ScaleBar,
                                   TextNote)
        from ..core.picture import PictureShape
        from ..core.text_object import TextShape
        self._ghost_texts = ([shape] if isinstance(shape, TextShape)
                             else list(getattr(shape, "texts", ())))
        had_picture = (self._ghost_picture is not None
                       or self.layout_view._ghost_picture is not None)
        self._ghost_picture = None
        self.layout_view._ghost_picture = None
        had_note = (self.layout_view._ghost_note is not None
                    or self.layout_view._ghost_hatch is not None
                    or self.layout_view._ghost_symbol is not None)
        self.layout_view._ghost_note = None
        self.layout_view._ghost_hatch = None
        self.layout_view._ghost_symbol = None
        if isinstance(shape, (NorthArrow, ScaleBar)):
            self.layout_view.set_ghost_detail(None)
            self.layout_view._ghost_symbol = shape
            self._ghost = None
            self.update()
            return
        if isinstance(shape, Hatch):
            # a sheet's hatch, about to be placed: drawn the way it will be
            self.layout_view.set_ghost_detail(None)
            self.layout_view._ghost_hatch = shape
            self._ghost = None
            self.update()
            return
        if isinstance(shape, TextNote):
            self.layout_view.set_ghost_detail(None)
            self.layout_view._ghost_note = shape
            self._ghost = None
            self.update()
            return
        if isinstance(shape, DetailView):
            self.layout_view.set_ghost_detail(shape)
            self._update_draw_readout()   # the frame's size is the readout
            self.update()
            return
        self.layout_view.set_ghost_detail(None)
        if isinstance(shape, PictureShape):
            self._ghost = None
            plane = dict(shape.plane)
            plane["alpha"] = float(shape.plane.get("alpha", 1.0)) * 0.55
            ghost = PictureShape(plane)
            if (self.space != "model"
                    and self.layout_view.entered_detail is None):
                self.layout_view._ghost_picture = ghost
            else:
                self._ghost_picture = plane
            self.update()
            return
        if shape is None:
            _forget_ghost_mesh()
            if self._ghost is not None or had_picture or had_note:
                self._ghost = None
                self.update()
            return
        # A solid hatch about to be placed is ghosted as a fill as strong
        # as the lines of any other, not as a tint: it is what it will be.
        from ..core.hatch import HatchGroup, HatchShape
        self._ghost_solid = (isinstance(shape, (HatchShape, HatchGroup))
                             and shape.solid) or isinstance(shape, TextShape)
        self._ghost = _ghost_mesh(shape)
        self.update()

    def _clip_frames(self, view: str | None = None, shown: bool = False):
        """The clipping planes as `view` sees them, the one being drawn
        unless another is named: see clip_plane_frames.

        A plane cuts whether it is shown or not: hiding it, or its layer,
        gets it out of the way of the model it is cutting, and pausing it
        is what stops it. `shown` asks for the ones on screen alone, which
        are the ones to draw an arrow on.

        Native plane geometry is read once a revision, shared by the cut
        and its arrow and by every view that asks; a sheet asks once for
        each detail on it, every frame. Layer visibility can change
        without a scene revision, as can a temporary pick offering hidden
        objects, so both are part of the key the arrows are kept under.
        """
        owners, per_view = self._clip_owners()
        view = self._view_drawn() if view is None else view
        lone = self._lone_section() if view == self.cut_key else None
        frames = per_view.get((view, shown, lone))
        if frames is None:
            if lone is not None:        # ahead of the four a view can take
                owners = sorted(owners, key=lambda f: f[0].id != lone)
            frames = [(o, n, plane.id == lone
                       or _clipping.cuts_in(plane, view))
                      for plane, o, n, seen in owners
                      if not shown
                      or seen and not _clipping.is_section(plane)]
            per_view[(view, shown, lone)] = frames
        return frames

    def _clip_owners(self):
        """`[(plane, origin, normal, shown)]` for every cut, and the dict
        its frames are kept in by view. A plane a drag is carrying cuts
        where the drag shows it, so the cut follows the mouse; its
        thickness is laid on after the drag's matrix, as it is after
        the drag."""
        key = (self.scene.revision, self._visible_layers(),
               self.scene.showing_only)
        cache = getattr(self, "_clip_frames_cache", None)
        if cache is None or cache[0] != key:
            planes = [o for o in self.scene.all() if o.clip_plane]
            visible = ({o.id for o in self.scene.visible_objects()}
                       if planes else set())
            middles = [(plane, o, n, plane.id in visible) for plane in planes
                       for _s, o, n in _plane_middles([plane])]
            cache = (key, middles, _sided(middles), {})
            self._clip_frames_cache = cache
        live = self._live_preview()
        if not live or not any(m[0].id in live for m in cache[1]):
            return cache[2], cache[3]
        held = getattr(self, "_clip_live", None)
        if held is None or held[0] is not live or held[1] is not cache:
            middles = [(p, *_moved_frame(o, n, live[p.id]), seen)
                       if p.id in live else (p, o, n, seen)
                       for p, o, n, seen in cache[1]]
            held = (live, cache, _sided(middles), {}, middles)
            self._clip_live = held
        return held[2], held[3]

    def _dragged_slab_middles(self, view: str | None = None) -> list:
        """`(plane, origin, normal)` of each plane with a thickness a drag
        is carrying that cuts `view`: where its middle meets the model is
        drawn while it moves."""
        live = self._live_preview()
        held = getattr(self, "_clip_live", None)
        if not live or held is None or held[0] is not live:
            return []
        view = self._view_drawn() if view is None else view
        return [(p, o, n) for p, o, n, _seen in held[4]
                if p.id in live and _clipping.thickness(p.clip_plane)
                and _clipping.cuts_in(p, view)]

    def _own_clips(self, plane) -> list:
        """The clip equations this clipping plane object makes."""
        owners, _ = self._clip_owners()
        return [clip_equation(o, n)
                for owner, o, n, _seen in owners if owner.id == plane.id]

    def _clip_plane_colors(self) -> dict:
        """Each clipping plane's colour, by its (origin, normal): asked
        afresh, since a layer's colour changes without a revision."""
        owners, _ = self._clip_owners()
        return {(o, n): self.scene.color_of(plane)
                for plane, o, n, _seen in owners}

    def _clip_vectors(self, view: str | None = None) -> list:
        """vec4 clip equations from the planes that cut `view`, the one
        being drawn unless another is named. Keeps the half-space behind
        each plane's normal."""
        frames = self._clip_frames(view)
        cache = getattr(self, "_clip_cache", None)
        if cache is not None and cache[0] is frames:
            return cache[1]
        # Same frames the arrows are drawn from, so what the arrow promises
        # is what the shader does. Four is all the hardware guarantees.
        vecs = [clip_equation(o, n)
                for o, n, on in frames
                if on][:4]
        self._clip_cache = (frames, vecs)
        return vecs

    def _view_drawn(self) -> str:
        """The view being drawn, to a clipping plane: the detail while one
        is, this pane otherwise."""
        target = self._target
        if target is not None and target.view is not None:
            return target.view
        return self.cut_key

    @property
    def cut_key(self) -> str:
        """What this pane goes by to the clipping planes: the section it
        shows, or else the pane itself."""
        return self.view_key if self.section is None \
            else _clipping.section_key(self.section)

    def pane_settings(self) -> dict:
        """What the drawing keeps of this pane (core/view_settings.py)."""
        from ..core.view_settings import PaneLook
        return {"camera": self.camera.state(),
                "background": self.background.copy(),
                "look": PaneLook(grid=self.grid_visible,
                                 grid_axes=self.grid_axes_visible,
                                 world_axes=self.world_axes_visible,
                                 locked=self.camera.locked,
                                 position_locked=self.camera.position_locked,
                                 target_locked=self.camera.target_locked,
                                 display_mode=self.display_mode,
                                 section=self.section or "")}

    def apply_pane_settings(self, pane: dict, background=None):
        """Look the way a drawing kept this pane; what it did not keep goes
        back to the defaults. `background`, when given, is the one every
        pane shares."""
        from ..core.view_settings import Background, PaneLook
        look = pane.get("look") or PaneLook()
        self.grid_visible = look.grid
        self.grid_axes_visible = look.grid_axes
        self.world_axes_visible = look.world_axes
        bg = background if background is not None else pane.get("background")
        self.background = bg.copy() if bg is not None else Background()
        if pane.get("camera"):
            self.restore_view({**pane["camera"], "section": look.section})
        self.camera.locked = look.locked
        self.camera.position_locked = look.position_locked
        self.camera.target_locked = look.target_locked
        if look.display_mode in self.DISPLAY_MODES:
            self.set_display_mode(look.display_mode)
        self.update()

    def clip_view(self) -> str | None:
        """The view a clipping plane is switched on or off in from this
        pane: the pane's own in the model, the detail you are inside on a
        sheet, and on bare paper none at all."""
        if self.space == "model":
            return self.cut_key
        detail = self.layout_view._entered()
        return None if detail is None else detail.id

    def is_cut(self) -> bool:
        """Whether a clipping plane cuts this model pane, in sight or not:
        what the pane's title says, since a hidden plane cuts with nothing
        on screen to show it. A sheet's details are cut to be drawn so."""
        return self.space == "model" and any(
            _clipping.cuts_in(plane, self.cut_key)
            for plane, *_where in self._clip_owners()[0])

    def _set_clip_uniforms(self, prog, clips):
        wanted, self._clips_wanted = self._clips_wanted, None
        self._use(prog)
        self._clips_wanted = wanted
        self._upload_clips(prog, clips)

    def _clip_give(self) -> float:
        """How far past a clipping plane the card still draws: the rounding
        of its floats, or what is drawn in a slanted cut breaks up in it."""
        box = self.camera.drawing_bounds
        if box is None:
            return 1e-6
        lo, hi = (np.asarray(c, float) for c in box)
        far = min(float(np.abs([lo, hi]).max()), ANCHOR_NEAR)
        return 1e-6 + 4e-7 * (far + float(np.linalg.norm(hi - lo)))

    def _upload_clips(self, prog, clips):
        """Set the bound program's clip planes."""
        GL.glUniform1i(self._uloc(prog, "uClipCount"),
                       len(clips))
        if clips:
            eqs = np.array(clips, float)
            eqs[:, 3] += self._clip_give()
            GL.glUniform4fv(self._uloc(prog, "uClips"),
                            len(clips), eqs.astype(np.float32))
        self._clips_held[prog] = clips

    def _ghost_geometry(self):
        """The pending result's triangles and lines, where they are drawn.

        The same journey the rubber band makes: a ghost of model geometry
        drawn through a detail has to come back out through that detail, or
        it lands on the sheet at the model's own numbers.
        """
        dm = self._ghost
        if dm is None:
            return None, None
        tris, segs = _ghost_corners(dm)
        if self.space != "model" and self._drawing_through() is not None:
            tris = None if tris is None else self._on_paper(tris)
            segs = None if segs is None else self._on_paper(segs)
        return tris, segs

    def _draw_ghost(self, mvp):
        if self._preview is None:
            return
        tris, segs = self._ghost_geometry()
        if tris is None and segs is None:
            return
        gold = theme.SELECTION_COLOR
        # on a sheet everything is flat at z=0, so the order it is drawn in is
        # the only thing that says what is on top — same reason the rubber
        # band stops testing depth
        flat = self.space != "model"
        on_top = flat or self.ghost_on_top
        if on_top:
            GL.glDisable(GL.GL_DEPTH_TEST)
        if tris is not None:
            pts = rebased(tris, self._frame_anchor)
            self._preview.update(pts)
            self._set_line_uniforms(mvp, (*gold, 0.85 if getattr(
                self, "_ghost_solid", False) else 0.22))
            GL.glDepthMask(False)
            GL.glBindVertexArray(self._preview.vao)
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, len(pts))
            GL.glDepthMask(True)
        if segs is not None:
            segs = rebased(segs, self._frame_anchor)
            self._preview.update(segs)
            if self.ghost_faint:
                self._draw_lines(self._preview, mvp,
                                 theme.FAINT_GHOST_COLOR, 1.0)
            else:
                self._draw_lines(self._preview, mvp, (*gold, 0.85), 1.6)
        if not flat:
            for text in getattr(self, "_ghost_texts", ()):
                corners = rebased(text.frame_box(), self._frame_anchor)
                dots = self._text_frame_dots(corners.astype(float), mvp)
                if len(dots):
                    self._draw_thick_segments(dots, mvp, (*gold, 1.0), 2.0)
        if on_top:
            GL.glEnable(GL.GL_DEPTH_TEST)

    def _moved_from(self) -> frozenset:
        """The objects a gumball drag has carried off from where they
        stood, empty when nothing has moved yet."""
        live = self._live_preview()
        carried = getattr(self.selection, "live_from", None)
        if not live or not carried:
            return frozenset()
        known = self.scene.pane_work.get("carried")
        if (known is not None and known[0] is live and known[1] is carried):
            return known[2]
        # a plan is carried by one matrix, not looked at once per object
        still = {id(m) for m in {id(m): m for m in live.values()}.values()
                 if np.allclose(m, np.eye(4), atol=1e-12)}
        moved = frozenset(oid for oid in carried
                          if oid in live and id(live[oid]) not in still)
        self.scene.pane_work["carried"] = (live, carried, moved)
        return moved

    def _origin_segments(self, moved=None):
        """The edges of what a gumball drag carries (`moved`, or all of it),
        where they stood before the drag. None when there are none."""
        if moved is None:
            moved = self._moved_from()
        if not moved:
            return None
        key = (self.scene.revision, moved)
        if self._origin_ghost is None or self._origin_ghost[0] != key:
            meshes = [o.mesh for o in map(self.scene.get, sorted(moved))
                      if o is not None]
            parts = [np.asarray(m.edge_segments, float).reshape(-1, 3)
                     for m in meshes if len(m.local_edges)]
            self._origin_ghost = (key, np.concatenate(parts) if parts
                                  else None)
            self._origin_lines_stale = True
        return self._origin_ghost[1]

    def _standing_look(self, batch):
        """The look a carried batch has when nothing of it is picked."""
        at = self._plan_index.get(batch.id)
        kept = self._batch_plan_kept
        return None if at is None or kept is None else kept[2][at][2]

    def _draw_origin_ghost(self, mvp):
        """Where a gumball drag carried objects from, as faint outlines.

        The batches it carries are drawn once more where they are on the
        card, unmoved. Only what draws on its own has its lines put
        together, once a drag: a whole plan's took seconds a frame."""
        if self._preview is None or self.space != "model":
            return
        moved = self._moved_from()
        if not moved:
            self._origin_ghost = None
            return
        color = theme.ORIGIN_GHOST_COLOR
        # copies being pulled off: what they are copied from stays
        stays = getattr(self.selection, "live_copies", False)
        if stays:
            color = CARRIED_ORIGIN_COLOR
        batches = []
        if self.display_mode != "technical":
            batches = [b for b in self._carried_items
                       if isinstance(b, _Batch)]
            moved = {o.id for o in self._carried_items
                     if not isinstance(o, _Batch) and o.id in moved}
        self._nudge_curves(False)
        mvp64 = (self.camera.proj_matrix(self.width(), self.height())
                 @ self.camera.view_matrix())
        for batch in batches:
            if batch.gpu.line_count:
                look = self._standing_look(batch) if stays else None
                self._draw_edge_lines(
                    batch.gpu, self._anchored(mvp64, batch.gpu.anchor),
                    *(look[1:3] if look else (color, 1.2)))
        segs = self._origin_segments(moved)
        if segs is None or not len(segs):
            return
        if self._origin_lines is None:
            self._origin_lines = _LineBatch(np.zeros((0, 3), np.float32),
                                            dynamic=True)
            self._origin_lines_stale = True
        if self._origin_lines_stale:
            self._origin_anchor = segs[0].copy()
            self._origin_lines.update(rebased(segs, self._origin_anchor))
            self._origin_lines_stale = False
        self._draw_lines(self._origin_lines,
                         anchored(mvp64, self._origin_anchor), color, 1.2)

    def _draw_ghost_points(self, mvp):
        """The ghost's free vertices, last of all, so that no snap marker or
        axis drawn for the same pick lies over the point being placed."""
        if self._preview is None or self._ghost is None:
            return
        points = self._ghost.points
        if not len(points):
            return
        if self.space != "model" and self._drawing_through() is not None:
            points = self._on_paper(points)
        gold = theme.SELECTION_COLOR
        # Free vertices have no face or edge to draw. Use the same marks as
        # placed point objects, after taking model points onto paper.
        if self.space != "model":
            from .layout_view import point_marks
            marks = point_marks(points, self.layout_view._point_mark_size())
            self._preview.update(rebased(marks.reshape(-1, 3),
                                         self._frame_anchor))
            GL.glDisable(GL.GL_DEPTH_TEST)
            self._draw_lines(self._preview, mvp, (*gold, 0.85), 1.8)
            GL.glEnable(GL.GL_DEPTH_TEST)
        else:
            self._draw_point_markers(mvp, points, (*gold, 0.85), False,
                                     anchor=self._frame_anchor)
        self._line_width(1.0)

    def _draw_pending(self, mvp):
        """What the running command would make, and where you are drawing it.

        One call, because a paint path that draws the rubber band and forgets
        the ghost turns a rectangle into a line from corner to corner.
        """
        self._draw_origin_ghost(mvp)
        self._draw_ghost(mvp)
        self._draw_preview(mvp)
        self._draw_script_preview(mvp)
        self._draw_wyrm_preview(mvp)
        self._draw_crosshair()
        self._draw_cursor_point(mvp)
        self._draw_ghost_points(mvp)

    def _draw_cursor_point(self, mvp):
        """Where the pick would land, as a point, in the gap of the drawn
        crosshair. A point's own ghost already is that point."""
        at = self._hover_world
        if getattr(self, "_cursor_shape", None) != "drawn" or at is None:
            return
        g = self._ghost
        if (g is not None and len(g.points)
                and not (g.has_faces and len(g.triangles))
                and not len(g.edge_segments)):
            return
        self._draw_point_markers(mvp, [self._as_drawn(at)],
                                 (*theme.SELECTION_COLOR, 0.85),
                                 False, anchor=self._frame_anchor)

    def _as_drawn(self, point):
        """Where a picked point is drawn: inside a detail a model point is
        brought out onto the paper it is seen through."""
        if self.space != "model" and self._drawing_through() is not None:
            return self._on_paper([point])[0]
        return np.asarray(point, float)

    def _draw_crosshair(self):
        """The crosshair a point ghost is placed with (see _update_cursor):
        white, in screen space, with a gap round the point."""
        at = self._hover_px
        if getattr(self, "_cursor_shape", None) != "drawn" or at is None:
            return
        w, h = max(self.width(), 1), max(self.height(), 1)
        x, y = at.x(), at.y()
        gap, arm = 7.0, 17.0
        ends = []
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ends += [(x + dx * gap, y + dy * gap), (x + dx * arm, y + dy * arm)]
        ndc = np.array([(2.0 * px / w - 1.0, 1.0 - 2.0 * py / h, 0.0)
                        for px, py in ends], np.float32)
        self._preview.update(ndc)
        GL.glDisable(GL.GL_DEPTH_TEST)
        # two pixels, so that a line centred on the cursor, which lies on a
        # pixel boundary as the point does, fills both of them in full; over
        # a dark edge, so it reads on pale paper as on a dark model view
        ratio = self.devicePixelRatioF()
        self._draw_lines(self._preview, np.eye(4, dtype=np.float32),
                         (0.0, 0.0, 0.0, 0.55), 4.0 * ratio)
        self._draw_lines(self._preview, np.eye(4, dtype=np.float32),
                         (1.0, 1.0, 1.0, 1.0), 2.0 * ratio)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def _draw_script_preview(self, mvp):
        """Script reviews are independent from the active command's ghost.

        The scene owns this transient overlay, so new/reopened viewports see
        the same preview and no hidden pane can retain an obsolete copy.
        """
        overlay = getattr(self.scene, "script_preview", None)
        if overlay is None:
            return
        for geometry, color in zip(overlay, ((.43, .87, .69), (.95, .40, .35))):
            self._draw_overlay(mvp, geometry, color)

    def _draw_wyrm_preview(self, mvp):
        """What the Wyrm graph makes, until it is baked. Kept on the scene
        for the same reason as the script preview."""
        # what Custom Previews show, each in its own style
        for geometry, style in getattr(self.scene, "wyrm_styled", None) or ():
            c = style.colour
            e = getattr(style, "edge_colour", None) or c
            opacity = style.opacity
            self._draw_overlay(mvp, geometry,
                               (c.red / 255, c.green / 255, c.blue / 255),
                               fill=opacity, opacity=opacity,
                               width=(style.thickness
                                      or getattr(style, "edge_width", None)),
                               edge_color=(e.red / 255, e.green / 255,
                                           e.blue / 255))
        overlay = getattr(self.scene, "wyrm_preview", None)
        if overlay is not None:
            self._draw_overlay(mvp, overlay, (.62, .55, 1.0))
        # what the components selected in Wyrm make, in green, as in
        # Grasshopper: you see what you picked
        selected = getattr(self.scene, "wyrm_selected", None)
        if selected is not None:
            self._draw_overlay(mvp, selected, (.44, .81, .48))

    def _cloud_splat_offset(self) -> float:
        """Polygon offset factor that evens a surface with this frame's
        point clouds, 0 without any. A point is a square at its centre's
        depth, so at a slant its outer half stands in front of the surface
        it lies on by that surface's slope."""
        if not self._clouds_in_frame:
            return 0.0
        return -0.5 * self.point_size

    def _draw_overlay(self, mvp, geometry, color, fill=.24, opacity=.92,
                      width=None, edge_color=None):
        """Triangles at `fill`, the rest at `opacity`; lines `width` pixels
        wide, or the preview's own hairline when None."""
        if self.space != "model" or self._preview is None:
            return
        tris, segs, points = geometry[:3]
        glyphs = geometry[3] if len(geometry) > 3 else ()
        backdrops = geometry[4] if len(geometry) > 4 else ()
        if opacity <= 0:
            return
        if len(backdrops):
            ground = ((1.0, 1.0, 1.0) if self.display_mode in PLASTER_MODES
                      else theme.TEXT_BACKGROUND)
            self._preview.update(rebased(backdrops, self._frame_anchor))
            self._set_line_uniforms(mvp, (*ground, opacity))
            GL.glDepthMask(False)
            GL.glBindVertexArray(self._preview.vao)
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, len(backdrops))
            GL.glDepthMask(True)
        if len(glyphs):
            self._preview.update(rebased(glyphs, self._frame_anchor))
            self._set_line_uniforms(mvp, (*color, opacity))
            GL.glDepthMask(False)
            GL.glBindVertexArray(self._preview.vao)
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, len(glyphs))
            GL.glDepthMask(True)
        if len(tris) and fill > 0:
            self._preview.update(rebased(tris, self._frame_anchor))
            self._set_line_uniforms(mvp, (*color, fill))
            GL.glDepthMask(False)
            offset = self._cloud_splat_offset()
            if offset:
                GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
                GL.glPolygonOffset(offset, -1.0)
            GL.glBindVertexArray(self._preview.vao)
            GL.glDrawArrays(GL.GL_TRIANGLES, 0, len(tris))
            if offset:
                GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
            GL.glDepthMask(True)
        if len(segs):
            GL.glDisable(GL.GL_DEPTH_TEST)
            line = edge_color or color
            if width is None:
                self._preview.update(rebased(segs, self._frame_anchor))
                self._draw_lines(self._preview, mvp, (*line, opacity), 1.8)
            else:
                self._draw_thick_segments(
                    rebased(segs, self._frame_anchor).reshape(-1, 2, 3),
                    mvp, (*line, opacity), width)
            GL.glEnable(GL.GL_DEPTH_TEST)
        if len(points):
            # as large as the model's own points, rimmed in the preview colour
            self._draw_point_markers(mvp, points, (*color, min(opacity, .9)),
                                     False, anchor=self._frame_anchor)

    def set_preview(self, segments: np.ndarray | None,
                    markers: list | None = None, labels: list | None = None,
                    readout: str | None = None, tangent: bool = False):
        """Segments: (K,2,3) rubber-band lines; markers: picked points;
        labels: text by each marker, "" for none; readout: text written at
        the end of the last segment in place of its length; tangent: the
        lines are directions and are drawn white."""
        self._preview_tangent = tangent
        self._draw_text = readout if segments is not None else None
        if segments is None or len(segments) == 0:
            self._preview_data = np.zeros((0, 3))
            self._draw_span = None
        else:
            # float64 until rebased: float32 out at survey coordinates is
            # a grid half a metre wide, and a short leg falls onto one node
            arr = np.asarray(segments, float)
            # the last leg runs from the newest picked point to the cursor:
            # that is the length worth showing while you draw
            self._draw_span = (arr[-1][0].copy(), arr[-1][1].copy())
            self._preview_data = arr.reshape(-1, 3)
        self._marker_points = list(markers or [])
        self._marker_labels = list(labels or [])
        # A leg and a frame are two answers to the same question, so setting
        # either one puts the other away. This is the one every command comes
        # through, and it runs first.
        self._draw_frame = None
        # move the label with the preview that owns it, so it is already in
        # the right place when the frame goes out; paintGL repeats this only
        # to follow the camera when the view moves mid-pick
        self._update_draw_readout()
        self.update()

    def set_frame_readout(self, sides, at):
        """The sides of a box being dragged out, to read at the corner `at`.

        What a rubber band would have said, for the commands that cannot have
        one: their ghost is already under the cursor, so a band could only cut
        across it, and its length would measure a diagonal rather than the
        thing being drawn.
        """
        self._draw_frame = ((tuple(sides), at)
                            if sides and at is not None
                            and all(s > 1e-9 for s in sides) else None)
        self._update_draw_readout()

    def _update_cursor(self):
        """A crosshair while a point is wanted. In the model the frame draws
        it itself, with the point being picked in its gap: the system cursor
        goes over everything, and is placed by its own rounding and scaling
        rather than by the projection the point is drawn with."""
        if not self.point_mode:
            shape = "busy" if self.command_active else "arrow"
        else:
            shape = "drawn"
        if shape == getattr(self, "_cursor_shape", None):
            return
        self._cursor_shape = shape
        if shape == "busy":
            self.setCursor(_arrowhead_cursor(self.devicePixelRatioF()))
            return
        self.setCursor(QCursor(Qt.CursorShape.BlankCursor if shape == "drawn"
                               else Qt.CursorShape.ArrowCursor))

    def set_readout_visible(self, on: bool):
        """Whether this pane writes the number, as against drawing the band.

        The pane the cursor is in. See `_update_draw_readout` for why the
        other three are better off without it.
        """
        on = bool(on)
        if on != self._readout_wanted:
            self._readout_wanted = on
            self._update_draw_readout()

    def set_command_active(self, on: bool):
        self.command_active = bool(on)
        self._update_cursor()

    def set_point_mode(self, on: bool):
        self.point_mode = on
        self._update_cursor()
        if not on:
            self.set_preview(None)
            self.dir_lock = None
            self._lock_owner = None

    @staticmethod
    def _same_point(a, b) -> bool:
        if a is None or b is None:
            return a is None and b is None
        return bool(np.allclose(np.asarray(a, float),
                                np.asarray(b, float), atol=1e-9))

    def tap_guide(self, px: float, py: float) -> bool:
        """Drop a guide at the pixel, or take back the one already there.

        It lands wherever a click would, so a guide tapped on the end of a
        line is on that end. Returns whether anything changed.
        """
        snaps = self.snaps
        if not self.point_mode or self.space != "model":
            return False
        near = snaps.near_guide(self.camera, px, py, self.width(),
                                self.height())
        if near is not None:
            del snaps.guides[near]
        else:
            pt = self.world_point_at(px, py)
            if self._active_snap is None and not self.face_start:
                # on a face it lands on the face, as a first point does,
                # not on the CPlane hidden under it
                self.face_start = True
                try:
                    pt = self.world_point_at(px, py) or pt
                finally:
                    self.face_start = False
            if pt is None:
                return False
            snaps.guides.append(tuple(float(c) for c in pt))
        self.world_point_at(px, py)         # the marker, without a mouse move
        return True

    def _start_warming_snaps(self, *_):
        self.snaps.rewarm()
        self._snap_warmer.start()

    def _warm_snaps(self):
        """One idle moment of the snaps' preparation; see warm_step.

        Only while the mouse and the wheel are at rest: one text read from
        a file is laid out letter by letter the first time, longer than a
        frame, and taken between two frames of a pan it was a jolt. The
        panes warm the same snaps, so they share the moment, and a mouse
        busy in one of them holds up all."""
        views = [v for v in self._sibling_views() if v.isVisible()] or [self]
        last = max(v._input_at for v in views)
        busy = (time.monotonic() - last < SNAP_WARM_REST_S
                or QApplication.mouseButtons() != Qt.MouseButton.NoButton)
        if busy:
            self._snap_warmer.setInterval(100)
            return
        self._snap_warmer.setInterval(0)
        if self.snaps.warm_step(0.008 / len(views)):
            self._snap_warmer.stop()

    def _snap_at(self, px: float, py: float):
        """What the pixel lands on in the model, your own guides first."""
        near = self.snaps.near_guide(self.camera, px, py, self.width(),
                                     self.height())
        if near is not None:
            return (self.snaps.guides[near], "guide")
        clip = self._clip_vectors(self.cut_key)
        return self.snaps.find(self.camera, px, py, self.width(),
                               self.height(), base_point=self.snap_base,
                               pending_points=self.pending_points,
                               picked_points=self.picked_points,
                               clip=clip, on_curve=self.snap_on,
                               exclude_ids=self._unseen(self.cut_key),
                               hidden=self.snap_hider(clip),
                               shown_points=self.shown_control_points())

    def _flat_face_at(self, px: float, py: float):
        """The plane of the flat face under the pixel, as a CPlane facing
        the viewer, or None. Its Y runs up the face, as the CPlane's normal
        leans across it, and its X stays the CPlane's on a level face."""
        hit = self.pick_subobject(px, py, only="face", with_locked=True)
        self._face_pick = None if hit is None else (hit[0], hit[2])
        if hit is None:
            return None
        frame = self._flat_frame(hit[0], hit[2])
        if frame is None:
            return None
        _origin, direction = self.camera.ray_through(px, py, self.width(),
                                                     self.height())
        point, n = frame
        if float(np.dot(n, direction)) > 0:
            n = -n
        from ..core.cplane import CPlane
        cp = self.cplane
        up = np.asarray(cp.normal, float)
        y = up - n * float(up @ n)
        if np.linalg.norm(y) > 1e-6:
            xdir = np.cross(y, n)
        else:
            xdir = np.asarray(cp.xdir, float)
        o = np.asarray(cp.origin, float)
        o = o + n * float(n @ (point - o))
        return CPlane(origin=o, normal=n, xdir=xdir, name="Face")

    def _flat_frame(self, obj_id, index):
        """(point, outward normal) of a flat face of a BREP, or None."""
        key = (self.scene.revision, obj_id, index)
        held = self._face_held
        if held is not None and held[0] == key:
            return held[1]
        from ..core import geometry as g
        obj = self.scene.get(obj_id)
        faces = g.faces_of(obj.shape) if obj is not None else []
        frame = None
        if 0 <= index < len(faces):
            try:
                found = g.mate_frame(faces[index])
            except Exception:                              # noqa: BLE001
                found = None
            if found is not None and found[0] == "plane":
                frame = (np.asarray(found[1], float),
                         normalize(np.asarray(found[2], float)))
        self._face_held = (key, frame)
        return frame

    def take_face_plane(self) -> bool:
        """Draw on the face the first point landed on until the command
        ends; without one, on the plane there was before. The grid stays
        where it was."""
        plane = self._face_plane
        if plane is None:
            self.drop_face_plane()
            return False
        if self._face_from is None:
            self._face_from = self.cplane
        self.cplane = self._face_cplane = plane
        self.update()
        return True

    def drop_face_plane(self):
        if self._face_from is not None and self.cplane is self._face_cplane:
            self.cplane = self._face_from
            self.update()
        self._face_from = self._face_cplane = None

    def _faces_meet_at(self, point) -> bool:
        """Whether another face, of this object or another, meets the face
        under the cursor at `point`: a corner or edge they share says
        nothing about which of them to draw on. A face lying in the same
        plane is no other plane, and the free edge of a surface is its own."""
        pick = self._face_pick
        if pick is None:
            return False
        key = (self.scene.revision, pick,
               tuple(round(float(c), 6) for c in point))
        held = self._face_shared
        if held is not None and held[0] == key:
            return held[1]
        answer = self._faces_meet_at_of(pick, np.asarray(point, float))
        self._face_shared = (key, answer)
        return answer

    def _faces_meet_at_of(self, pick, point) -> bool:
        from ..core import geometry as g
        from ..core.tolerance import tol
        own = self._flat_frame(*pick)
        if own is None:
            return False
        near = 10.0 * tol()
        obj_id, index = pick
        obj = self.scene.get(obj_id)
        try:
            face = g.faces_of(obj.shape)[index]
            rim = g.make_compound(g.edges_of(face))
            if g.distance_point_to_shape(rim, tuple(point)) > near:
                return False                  # inside the face
        except (g.GeometryError, IndexError, AttributeError):
            return False

        def other_plane(f) -> bool:
            try:
                found = g.mate_frame(f)
            except Exception:                              # noqa: BLE001
                return True
            if found is None or found[0] != "plane":
                return True
            n = normalize(np.asarray(found[2], float))
            if abs(abs(float(n @ own[1])) - 1.0) > 1e-6:
                return True
            return abs(float(own[1] @ (np.asarray(found[1], float)
                                       - own[0]))) > near

        for other in self._shown_here():
            if other.kind not in ("solid", "surface"):
                continue
            try:
                lo, hi = (np.asarray(v, float) for v in other.bbox())
                if ((point < lo - near) | (point > hi + near)).any():
                    continue
                for i, f in enumerate(g.faces_of(other.shape)):
                    if other.id == obj_id and i == index:
                        continue
                    if (g.distance_point_to_shape(f, tuple(point)) <= near
                            and other_plane(f)):
                        return True
            except (g.GeometryError, AttributeError):
                continue
        return False

    def _on_face(self, point) -> bool:
        plane = self._face_plane
        if plane is None or point is None:
            return False
        w = plane.from_world(point)[2]
        return abs(w) <= same_place_tolerance(
            float(np.linalg.norm(np.asarray(point, float))) + 1.0)

    def _locked_axis(self):
        """The held direction, if it still belongs to the point being picked.

        The lock remembers which point it was taken for rather than being
        cleared by whoever moves on, so a command that picks a run of points
        does not have to know the lock exists: the moment it sets a new base
        the old direction stops applying. An elevator taken before the first
        point remembers having had no base at all, which is a state the
        command leaves as soon as it takes one.
        """
        if self.dir_lock is None:
            return None
        if not self._same_point(self._lock_owner, self.snap_base):
            self.dir_lock = None
            self._lock_owner = None
            return None
        return self.dir_lock

    def locked_direction(self):
        """The held direction, for whoever is not the viewport.

        The command line needs it to turn a typed length into a point.
        """
        return self._locked_axis()

    def aim_direction(self, px: float | None = None,
                      py: float | None = None):
        """Where the rubber band is pointing, for a typed length to run along.

        Rhino's distance constraint. The base point and the cursor between
        them already say which way, so a number only has to say how far —
        which is how you draw a line 3400 long after clicking its start.
        Unlike Tab this freezes nothing: it answers for the number being
        typed now, and the next cursor move gives a different answer.

        Taken off `world_point_at` rather than the raw pixel, so the aim is
        the direction on screen: an object snap, the grid, and ortho have
        all had their say by then.
        """
        if self.snap_base is None:
            return None
        if px is None:
            if self._last_mouse is None:
                return None
            px, py = self._last_mouse.x(), self._last_mouse.y()
        aim = self.world_point_at(px, py)
        if aim is None:
            return None
        base = np.asarray(self.snap_base, float)
        d = np.asarray(aim, float) - base
        if np.linalg.norm(d) < 1e-9:
            return None                     # cursor is on the base point
        return (tuple(base), tuple(normalize(d)))

    def lock_elevation(self, px: float | None = None,
                       py: float | None = None) -> bool:
        """Stand an axis up from the CPlane point under the cursor.

        Tab locks the direction you are already aiming in. This locks the one
        you cannot aim in at all, because a point above the CPlane has no
        cursor position that means it — which is why Rhino gives the job its
        own modifier. What it leaves behind is an ordinary lock, so the
        height comes from the mouse, or from a typed number, exactly as the
        distance along a Tab lock does.
        """
        if self.point_axis is not None and not self.point_lift_ok:
            return False                    # the command owns its direction
        if px is None:
            if self._last_mouse is None:
                return False
            px, py = self._last_mouse.x(), self._last_mouse.y()
        # take the base off the CPlane, not off whatever is already held:
        # standing a second axis up from a point on the first one is a way
        # to get lost, and Rhino does not offer it either
        held, self.dir_lock = self.dir_lock, None
        base = self.world_point_at(px, py)
        if base is None:
            self.dir_lock = held
            return False
        self.dir_lock = (tuple(base), tuple(normalize(self.cplane.normal)))
        self._lock_owner = self.snap_base
        self.update()
        return True

    def toggle_direction_lock(self, px: float | None = None,
                              py: float | None = None) -> bool:
        """Freeze (or release) the direction from the base to the cursor.

        Ortho covers the four CPlane directions; this covers the one the
        cursor is actually in, which is what drawing off an existing wall
        needs. Returns True if a direction is now locked.
        """
        if self._locked_axis() is not None:
            self.dir_lock = None
            self._lock_owner = None
            self.update()
            return False
        # a command that picks along its own axis already owns the
        # direction — there is nothing left for Tab to decide
        if self.snap_base is None or self.point_axis is not None:
            return False
        if px is None:
            if self._last_mouse is None:
                return False
            px, py = self._last_mouse.x(), self._last_mouse.y()
        aim = self.world_point_at(px, py)
        if aim is None:
            return False
        base = np.asarray(self.snap_base, float)
        d = np.asarray(aim, float) - base
        if np.linalg.norm(d) < 1e-9:
            return False                    # cursor is on the base point
        self.dir_lock = (tuple(base), tuple(normalize(d)))
        self._lock_owner = self.snap_base
        self.update()
        return True

    DISPLAY_MODES = ("shaded", "wireframe", "ghosted", "zebra",
                     "curvature", "technical", "draft", "rendered", "plaster",
                     "plastercolor")

    def set_display_mode(self, mode: str):
        if mode not in self.DISPLAY_MODES:
            raise ValueError(f"Unknown display mode '{mode}'")
        if mode == "curvature":
            from ..core import tessellate as _tess
            if not _tess.curvature_enabled():
                _tess.set_curvature_enabled(True)
            # cached meshes without curvature data must regenerate
            for obj in self.scene.all():
                m = obj._mesh
                if m is not None and m.has_faces and not m.has_curvature:
                    obj._mesh = None
        self.display_mode = mode
        self.displayModeChanged.emit()
        self.update()

    # -- what the mode draws, and what the user says instead --

    #: Modes that leave surface isocurves off unless asked. Rendered: a
    #: render showing the wire cage of every surface is not a render, and
    #: it is what GitHub #5 was looking at. Plaster, for the same reason.
    #: Shaded too: the faces say where a surface is, and its isocurves over
    #: a survey drawing are a grid of noise.
    _ISO_OFF_MODES = ("shaded", "rendered", "plaster", "plastercolor")

    def shows_isocurves(self, mode: str | None = None) -> bool:
        """Whether surface isocurves are drawn in this pane.

        The mode decides until somebody says otherwise, and then they do.
        `mode` is for a detail on a sheet, which draws in its own mode
        rather than the pane's; the override is still the pane's own.
        """
        if self._iso_override is not None:
            return self._iso_override
        return (mode or self.display_mode) not in self._ISO_OFF_MODES

    def shows_edges(self, mode: str | None = None) -> bool:
        """Whether surface and mesh edges are drawn in this pane. Every mode
        wants them; the override is there for the odd render that doesn't."""
        return True if self._edge_override is None else self._edge_override

    #: Modes shaded with ambient occlusion while it is switched on.
    AO_MODES = PLASTER_MODES

    def shows_ambient_occlusion(self, mode: str | None = None) -> bool:
        return (self.ambient_occlusion and not self._ao_failed
                and (mode or self.display_mode) in self.AO_MODES)

    def set_ambient_occlusion(self, on: bool):
        self.ambient_occlusion = bool(on)
        self.displayModeChanged.emit()
        self.update()

    def set_isocurves(self, on: bool | None):
        """True or False to overrule the mode, None to follow it again."""
        self._iso_override = None if on is None else bool(on)
        self.displayModeChanged.emit()
        self.update()

    def set_edges(self, on: bool | None):
        self._edge_override = None if on is None else bool(on)
        self.displayModeChanged.emit()
        self.update()

    def _aspect(self) -> float:
        """The window's width over its height, which the fit needs: a wide
        window has room at the sides that a square one does not."""
        return self.width() / max(self.height(), 1)

    def _zooms_the_sheet(self):
        """The layout view, when a zoom means what is on screen and not the
        camera.

        On a sheet the camera is the one thing you cannot see, so a zoom that
        drove it moved nothing and looked broken. Answered here rather than in
        each command, because everything that zooms — the commands, the RPC,
        opening a file — comes through these three methods.
        """
        return None if self.space == "model" else self.layout_view

    def zoom_extents(self):
        lv = self._zooms_the_sheet()
        if lv is not None and lv.zoom_extents():
            return
        box = self.scene.bbox()
        if self._elsewhere(self.cut_key):
            boxes = [o.bbox() for o in self._shown_here()]
            box = (tuple(np.min([b[0] for b in boxes], axis=0)),
                   tuple(np.max([b[1] for b in boxes], axis=0))) \
                if boxes else None
        self.camera.zoom_extents(box, self._aspect())
        self.update()

    def _subobject_points(self):
        """World positions of the held sub-objects, or None.

        A held control point, point, edge or face, and points picked out
        of a scan, are a selection the way a whole object is, and Zoom
        Selected used to answer "Nothing selected" over the top of a
        gumball standing on one. Control points follow
        the gumball's rule: only points a pane is showing count, because
        PointsOff leaves the selection as it found it.
        """
        out = []
        for oid, kind, idx in getattr(self.selection, "subobjects", []):
            obj = self.scene.get(oid)
            if obj is None:
                continue
            if kind == "cv":
                if oid not in self.cv_enabled:
                    continue
                pts = self._cv_points(obj)
                if pts is not None and 0 <= idx < len(pts):
                    out.append(np.asarray(pts[idx], float).reshape(1, 3))
            elif kind == "vertex":
                pts = self.held_points(obj)
                if 0 <= idx < len(pts):
                    out.append(np.asarray(pts[idx], float).reshape(1, 3))
            elif kind == "edge":
                mask = obj.mesh.edge_of_segment == idx
                if mask.any():
                    out.append(np.asarray(
                        obj.mesh.edge_segments[mask], float).reshape(-1, 3))
            elif kind == "face":
                tris = obj.mesh.triangles[obj.mesh.face_of_triangle == idx]
                if len(tris):
                    out.append(np.asarray(
                        obj.mesh.vertices[tris.ravel()], float))
        for oid, picked in getattr(self.selection, "cloud_points",
                                   {}).items():
            obj = self.scene.get(oid)
            if obj is None or not len(picked):
                continue
            local = obj.shape.local[picked]
            out.append(obj.shape.to_world(
                np.array([local.min(axis=0), local.max(axis=0)], float)))
        return np.concatenate(out) if out else None

    def selected_bbox(self):
        """The selection's model-space bounds, None when nothing is picked.

        Whole objects and held sub-objects both count, framed together.
        """
        objs = [o for i in self.selection.ids
                if (o := self.scene.get(i)) is not None]
        # o.bbox(), not geometry.bbox(o.shape): objects remember their own
        # bounds, and zooming to a whole drawing would otherwise measure
        # every one of them again.
        corners = [np.array(o.bbox(), float) for o in objs]
        held = self._subobject_points()
        if held is not None:
            corners.append(np.array([held.min(axis=0), held.max(axis=0)]))
        if not corners:
            return None
        boxes = np.array(corners)
        return (tuple(boxes[:, 0].min(axis=0)),
                tuple(boxes[:, 1].max(axis=0)))

    def zoom_selected(self) -> bool:
        """Frame the selection. False when nothing is selected."""
        lv = self._zooms_the_sheet()
        if lv is not None:
            return lv.zoom_selected()
        box = self.selected_bbox()
        if box is None:
            return False
        self.camera.zoom_extents(box, self._aspect())
        self.update()
        return True

    def zoom_to_points(self, p1, p2):
        """Frame the axis-aligned window spanned by two picked points."""
        lv = self._zooms_the_sheet()
        if lv is not None and lv.zoom_window(p1, p2):
            return
        mn = np.minimum(np.asarray(p1, float), np.asarray(p2, float))
        mx = np.maximum(np.asarray(p1, float), np.asarray(p2, float))
        pad = max(float(np.linalg.norm(mx - mn)) * 0.05, 0.5)
        self.camera.zoom_extents((tuple(mn - pad), tuple(mx + pad)),
                                 self._aspect())
        self.update()

    def zoom_steps(self, steps: float):
        """Zoom in or out about the middle of the view, as the wheel does."""
        lv = self._zooms_the_sheet()
        if lv is not None and lv.zoom_steps(steps):
            return
        self.camera.zoom(steps)
        self.update()

    def set_view(self, name: str):
        if self.camera.locked or self.camera.position_locked:
            return
        if self.section is not None:
            self._drop_section()
        self.camera.set_standard_view(name)
        self._view_name = name
        self._take_the_views_plane(name)
        self.viewChanged.emit(name)
        self.update()

    # -- section views --------------------------------------------------------

    def view_title(self) -> str:
        """The view this pane shows, as it is written out."""
        section = self.scene.get(self.section) if self.section else None
        return self._view_name.capitalize() if section is None \
            else section.name

    def view_state(self) -> dict:
        """Where this pane looks from, and through which section."""
        state = self.camera.state()
        if self.section is not None:
            state["section"] = self.section
        return state

    def restore_view(self, state: dict):
        """Look as `view_state` found it; a section since deleted is just
        the camera it was seen with."""
        section = state.get("section") or None
        if section != self.section:
            if section is None or not self._enter_section(section):
                self._drop_section()
        self.camera.restore(state)
        self.update()

    def open_section(self, section_id: str) -> bool:
        """Show a section's own view: looking square at it, cut by it and
        drawing on it. False when the view is locked or there is none."""
        cam = self.camera
        if cam.locked or cam.position_locked or cam.target_locked:
            return False
        self._flight = None
        self._flight_tick.stop()
        if not self._enter_section(section_id):
            return False
        cam.azimuth, cam.elevation = _clipping.facing(self._section_at[1])
        cam.projection = "parallel"
        boxes = [o.bbox() for o in self.scene.visible_objects()
                 if not o.clip_plane]
        if not boxes:
            boxes = [self.scene.get(section_id).bbox()]
        lo = np.min([b[0] for b in boxes], axis=0)
        hi = np.max([b[1] for b in boxes], axis=0)
        cam.zoom_extents((tuple(lo), tuple(hi)), self._aspect())
        self.viewChanged.emit(self.view_title())
        self.update()
        return True

    def leave_section(self) -> bool:
        """Back to the view the section was opened from, as it was."""
        if self.section is None or self.camera.locked:
            return False
        state = self._section_from[0]
        self._drop_section()
        self.camera.restore(state)
        self.viewChanged.emit(self.view_title())
        self.update()
        return True

    def _enter_section(self, section_id: str) -> bool:
        """Cut and draw as a section's view does; the camera stays."""
        obj = self.scene.get(section_id)
        middles = _plane_middles([obj]) if _clipping.is_section(obj) else []
        if not middles:
            return False
        if self.section is None:
            self._section_from = (self.camera.state(), self.cplane,
                                  self._own_cplane)
        self.section = section_id
        self._section_at = middles[0][1:]
        self._draw_on_the_section()
        return True

    def _drop_section(self):
        if self.section is None:
            return
        _state, self.cplane, self._own_cplane = self._section_from
        self.section = self._section_from = None
        self._section_at = self._section_plane = None

    def _draw_on_the_section(self):
        """The construction plane in the cut, its axes across the view and
        up it, its origin the world's, so heights read true."""
        from ..core.cplane import CPlane
        from .camera import Camera
        middle, normal = (np.asarray(v, float) for v in self._section_at)
        cam = Camera()
        cam.azimuth, cam.elevation = _clipping.facing(normal)
        self._section_plane = self.cplane = CPlane(
            origin=normal * float(normal @ middle), normal=normal,
            xdir=cam.right_up()[0], name="Section")

    def _follow_section(self):
        """Keep facing the section when it is moved or turned, and go back
        to the view before when it is gone."""
        if self.section is None:
            return
        obj = self.scene.get(self.section)
        middles = _plane_middles([obj]) if _clipping.is_section(obj) else []
        if not middles:
            state = self._section_from[0]
            self._drop_section()
            self.camera.restore(state)
            self.viewChanged.emit(self.view_title())
            return
        at = middles[0][1:]
        if at == self._section_at:
            return
        from ..core.cplane import CPlane
        was, now = self._section_at, at
        cam = self.camera
        target = np.asarray(cam.target, float)
        n0, n1 = np.asarray(was[1], float), np.asarray(now[1], float)
        if np.allclose(n0, n1, atol=1e-9):
            cam.target = target + n1 * float(
                n1 @ (np.asarray(now[0]) - np.asarray(was[0])))
        else:
            facing = np.allclose((cam.azimuth, cam.elevation), _clipping.facing(n0),
                                 atol=1e-6)

            def frame(middle, normal):
                az = _clipping.facing(normal)[0]
                return CPlane(origin=middle, normal=normal,
                              xdir=(-math.sin(az), math.cos(az), 0.0))
            cam.target = np.asarray(frame(now[0], n1).to_world(
                *frame(was[0], n0).from_world(target)), float)
            if facing:
                cam.azimuth, cam.elevation = _clipping.facing(n1)
        mine = self.cplane is self._section_plane
        kept = self.cplane
        self._section_at = at
        self._draw_on_the_section()
        if not mine:
            self.cplane = kept

    def _take_the_views_plane(self, name: str):
        """Draw on the plane this view faces.

        A pane looking along the world XY plane sends its pick ray straight
        down it, parallel, never meeting it, so a Front or a Right pane could
        not name a point at all: the cursor moved and nothing was emitted, the
        click landed and there was nothing to place. Half a four-pane layout
        was somewhere you could look but not draw. Facing the plane you are
        drawing on is also what gives a line begun in Top and finished in
        Front its height, and what puts a grid in those panes instead of the
        world grid seen edge-on as a line.

        A plane set by hand is a decision already made and is left alone; the
        `cplane` command's World is how you hand the choice back to the view.
        """
        from ..core.cplane import PRESETS
        if self._own_cplane:
            return
        make = PRESETS.get(name)
        self.cplane = make() if make is not None else PRESETS["world"]()

    def screenshot(self, path: str) -> bool:
        img = self.grabFramebuffer()
        return img.save(path)

    # the longest side a capture is drawn at: past this a frame, its
    # samples and the image read back from it run to gigabytes
    CAPTURE_MAX_SIDE = 12000

    def capture_size(self, scale: float = 1.0) -> tuple[int, int]:
        """The pixels a capture at `scale` times the pane's own comes to."""
        ratio = self.devicePixelRatioF() * float(scale)
        return (max(1, int(round(self.width() * ratio))),
                max(1, int(round(self.height() * ratio))))

    def capture_max_scale(self) -> float:
        w, h = self.capture_size(1.0)
        limit = self.CAPTURE_MAX_SIDE
        self.makeCurrent()
        try:
            limit = min(limit, int(GL.glGetIntegerv(
                GL.GL_MAX_RENDERBUFFER_SIZE)))
        except Exception:                                  # noqa: BLE001
            pass
        finally:
            self.doneCurrent()
        return max(0.1, limit / max(w, h))

    def capture_image(self, scale: float = 1.0):
        """The pane as it stands, drawn at `scale` times its own resolution.

        The whole frame, grid and gumball and all, drawn afresh into a
        buffer of its own the way a detail is (DrawTarget): lines keep
        their width against the picture, so a capture at 2 looks like the
        pane on a screen of twice the density, not like a zoomed one. A
        sheet paints through QPainter onto the pane itself, so it is taken
        as the pane shows it and scaled.
        """
        from PySide6.QtCore import Qt
        from PySide6.QtOpenGL import (QOpenGLFramebufferObject,
                                      QOpenGLFramebufferObjectFormat)
        px_w, px_h = self.capture_size(scale)
        if self.space != "model":
            img = self.grabFramebuffer()
            if (img.width(), img.height()) != (px_w, px_h):
                img = img.scaled(px_w, px_h,
                                 Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
            return img
        ratio = self.devicePixelRatioF() * float(scale)
        self.makeCurrent()
        old_target, old_ratio = self._target, self._pane_ratio
        try:
            fmt = QOpenGLFramebufferObjectFormat()
            fmt.setAttachment(
                QOpenGLFramebufferObject.Attachment.CombinedDepthStencil)
            fmt.setSamples(4)
            fbo = QOpenGLFramebufferObject(px_w, px_h, fmt)
            if not fbo.isValid():
                return None
            fbo.bind()
            GL.glViewport(0, 0, px_w, px_h)
            self._target = DrawTarget(float(self.width()),
                                      float(self.height()), ratio)
            self._pane_ratio = ratio
            self._capturing = True
            try:
                self._paint_frame()
            finally:
                self._capturing = False
                self._target, self._pane_ratio = old_target, old_ratio
            img = fbo.toImage()
            fbo.release()
            return img
        except Exception:                                  # noqa: BLE001
            traceback.print_exc()
            return None
        finally:
            self._target, self._pane_ratio = old_target, old_ratio
            GL.glBindFramebuffer(GL.GL_FRAMEBUFFER,
                                 self.defaultFramebufferObject())
            dpr = self.devicePixelRatioF()
            GL.glViewport(0, 0, int(self.width() * dpr),
                          int(self.height() * dpr))
            self.doneCurrent()

    def render_model_image(self, camera, px_w: int, px_h: int):
        """Render the model through `camera` at any size, offscreen.

        The turntable and the replay renderer draw here: same shaders,
        same theme, same display mode as the pane, at whatever resolution
        the clip wants rather than whatever size the window happens to be.
        """
        from PySide6.QtOpenGL import QOpenGLFramebufferObject
        self.makeCurrent()
        try:
            fbo = QOpenGLFramebufferObject(
                px_w, px_h,
                QOpenGLFramebufferObject.Attachment.CombinedDepthStencil)
            fbo.bind()
            GL.glViewport(0, 0, px_w, px_h)
            vao_guard.begin_frame(self)
            self._reset_gl_state()
            GL.glEnable(GL.GL_BLEND)
            _blend_over()
            GL.glEnable(GL.GL_DEPTH_TEST)
            self._paint_background(px_w, px_h)
            self._sync_gpu()
            proj = camera.proj_matrix(px_w, px_h)
            view = camera.view_matrix()
            mvp64 = proj @ view
            self._draw_objects(mvp64, view)
            img = fbo.toImage()
            fbo.release()
            ratio = self.devicePixelRatioF()
            GL.glViewport(0, 0, int(self.width() * ratio),
                          int(self.height() * ratio))
            return img
        except Exception:                                  # noqa: BLE001
            return None
        finally:
            self.doneCurrent()

    def render_detail_image(self, detail, px_w: int, px_h: int):
        """Render a detail's 3D content offscreen (for PDF export)."""
        from PySide6.QtOpenGL import QOpenGLFramebufferObject
        self.makeCurrent()
        try:
            fbo = QOpenGLFramebufferObject(
                px_w, px_h,
                QOpenGLFramebufferObject.Attachment.CombinedDepthStencil)
            fbo.bind()
            GL.glViewport(0, 0, px_w, px_h)
            GL.glClearColor(0.98, 0.98, 0.97, 1.0)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
            GL.glEnable(GL.GL_DEPTH_TEST)
            self._reset_gl_state()        # a different target, a fresh start
            vao_guard.begin_frame(self)
            self._sync_gpu()
            proj, view = self.layout_view.detail_matrices(detail, px_w, px_h)
            mvp64 = proj @ view
            # A raster for the PDF, so its own pixels are what a line is
            # measured in, and a sheet's millimetre is the detail's width
            # in them over its width on the sheet.
            with self._into_detail(px_w, px_h, 1.0,
                                   None if detail.perspective
                                   else detail.scale_denom,
                                   px_w / max(detail.w, 1e-9), detail.id):
                self._draw_objects(mvp64, view,
                                   mode_override=detail.display_mode,
                                   light_background=True,
                                   hidden_layers=detail.hidden_layers,
                                   hidden_objects=detail.hidden_objects)
            self.draw_detail_pictures(detail, mvp64)
            img = fbo.toImage()
            fbo.release()
            ratio = self.devicePixelRatioF()
            GL.glViewport(0, 0, int(self.width() * ratio),
                          int(self.height() * ratio))
            return img
        except Exception:
            return None
        finally:
            self.doneCurrent()

    # -------------------------------------------------------------- picking

    def window_checkpoint(self, label: str, scope: str | None = None):
        if self.history is not None:
            self.history.checkpoint(label, scope)

    def window_discard_checkpoint(self):
        if self.history is not None:
            self.history.discard_checkpoint()

    def set_space(self, space: str):
        """Switch between model space and a layout (by id)."""
        self.space = space
        self.layout_view.entered_detail = None
        if space != "model":
            self.layout_view._fitted_for = None
        self.set_preview(None)
        self._update_cursor()
        self.update()

    def cursor_world(self):
        """The world point under the cursor, or None before it has moved."""
        if self._last_mouse is None:
            return None
        return self.world_point_at(self._last_mouse.x(), self._last_mouse.y())

    def world_point_at(self, px: float, py: float):
        """Point for the pixel: object snap if near one, else CPlane (z=0).

        On a sheet this is paper millimetres (x, y, 0) — except inside an
        entered detail, where a command asking for a model point gets the
        model point that detail is showing. `point_space` is what says which
        of the two the caller means. With Project on, a model point lands at
        the Project height, unless it is picked along a held axis: a box's
        height flattened to the plane would be no height at all."""
        point = self._point_at(px, py)
        if point is not None and self._drawing_in_the_section():
            middle, normal = (np.asarray(v, float) for v in self._section_at)
            p = np.asarray(point, float)
            point = tuple(float(c) for c in
                          p - normal * float(normal @ (p - middle)))
        return self.snaps.projected(point) if self._projecting() else point

    def _drawing_in_the_section(self) -> bool:
        """A point picked in a section's view lands in the cut, whatever
        depth the thing it snapped to is at, unless it is held to an axis
        or a plane of the command's own."""
        return (self.section is not None and self.space == "model"
                and (self._locked_axis() or self.point_axis) is None
                and self.point_plane is None
                and self.cplane is self._section_plane)

    def _projecting(self) -> bool:
        """Does Project move the point being picked now?"""
        if not self.snaps.project_enabled:
            return False
        if (self._locked_axis() or self.point_axis) is not None:
            return False
        if self.point_plane is not None or self.point_true_height:
            return False
        return self.space == "model" or self._drawing_through() is not None

    def snap_hider(self, clip=(), exclude_ids=None, moving=None):
        """A test of whether a snap point is covered by a face in front of
        it, or None where nothing covers anything: wireframe and ghosted
        show every edge, so every edge snaps. What is selected snaps even
        behind another object.

        `moving` is (meshes, shift): what a drag carries, covering from
        where it is shifted to."""
        hidden = self._cover_test(lifted(self._eye()), self._pick_mode(),
                                  clip, exclude_ids, moving)
        if hidden is not None:
            hidden.seen = set(self.selection.ids)
        return hidden

    def _occluders(self) -> tuple:
        """The objects whose faces hide what lies behind them, with their
        boxes as (N, 2, 3), kept until the scene, what is shown or the
        meshes that have arrived change. Only objects already meshed: one
        still on its way is drawn as a box, and meshing every object here
        froze the window on a large drawing."""
        key = (self.scene.revision, self._tess_epoch, self._visible_layers(),
               self.scene.showing_only, self.space,
               id(self.layout_view._entered()) if self.space != "model"
               else self.cut_key)
        held = getattr(self, "_occluders_held", None)
        if (held is None or held[0] != key
                or any(o.mesh_ready for o in held[3])):
            objs, boxes, waiting = [], [], []
            for obj in self._shown_here():
                if (obj.clip_plane is not None
                        or (obj.material or {}).get("opacity", 1.0) < 1.0):
                    continue
                if not obj.mesh_ready:
                    waiting.append(obj)
                    continue
                mesh = obj.mesh
                if mesh.is_cloud or not mesh.has_faces:
                    continue
                bounds = mesh.bounds()
                if bounds is None:
                    continue
                objs.append(obj)
                boxes.append(bounds)
            held = (key, objs, np.asarray(boxes, float).reshape(-1, 2, 3),
                    waiting)
            self._occluders_held = held
        return held[1], held[2]

    def _cover_test(self, eye, mode, clip=(), exclude_ids=None, moving=None):
        if mode in ("wireframe", "ghosted"):
            return None
        from ..core.snaps import in_sight
        w, h = self.width(), self.height()
        found = []

        def occluders():
            # asked for at the first point, after the snaps have meshed
            # what they look at
            if not found:
                objs, boxes = self._occluders()
                if exclude_ids:
                    keep = [i for i, o in enumerate(objs)
                            if o.id not in exclude_ids]
                    objs, boxes = [objs[i] for i in keep], boxes[keep]
                found.append((objs, boxes))
            return found[0]

        shift = None
        if moving is not None and len(moving[0]):
            carried, shift = moving
            shift = np.asarray(shift, float)
            carried_boxes = np.asarray(
                [np.asarray(m.bounds(), float) + shift for m in carried],
                float).reshape(-1, 2, 3)

        def covers(mesh, offset, origin, direction, px, py, reach, slack):
            sub = self._near_primitives(mesh.triangle_index(), px - 1, py - 1,
                                        px + 1, py + 1, w, h, offset)
            tris = mesh.triangles if sub is None else mesh.triangles[sub]
            if not len(tris):
                return False
            t = ray_triangle_hits(origin - offset, direction,
                                  mesh.local[tris[:, 0]].astype(float),
                                  mesh.local[tris[:, 1]].astype(float),
                                  mesh.local[tris[:, 2]].astype(float))
            t = t[t < reach - slack]
            if not len(t):
                return False
            if not clip:
                return True
            hits = origin[None, :] + t[:, None] * direction[None, :]
            return bool(in_sight(hits, clip).any())

        def hidden(point) -> bool:
            objs, boxes = occluders()
            if not objs and shift is None:
                return False
            p = np.asarray(point, float)
            px, py, depth = eye.project(p[None, :], w, h)[0]
            if depth <= 0:
                return False
            origin, direction = eye.ray_through(px, py, w, h)
            direction = np.asarray(direction, float)
            direction = direction / (np.linalg.norm(direction) or 1.0)
            reach = float(np.dot(p - origin, direction))
            # a face the point lies on, or a facet a few pixels off the true
            # surface, does not cover it
            right = np.asarray(eye.right_up()[0], float)
            step = eye.project((p + right * reach * 1e-3)[None, :], w, h)[0]
            pixels = math.hypot(step[0] - px, step[1] - py)
            per_pixel = reach * 1e-3 / pixels if pixels > 1e-9 else 0.0
            slack = max(4.0 * per_pixel, same_place_tolerance(reach))
            for i in _boxes_on_ray(boxes, origin, direction, reach):
                mesh = objs[i].mesh
                if covers(mesh, mesh.origin, origin, direction, px, py,
                          reach, slack):
                    return True
            if shift is not None:
                for i in _boxes_on_ray(carried_boxes, origin, direction,
                                       reach):
                    mesh = carried[i]
                    if covers(mesh, mesh.origin + shift, origin, direction,
                              px, py, reach, slack):
                        return True
            return False

        return hidden

    def _point_at(self, px: float, py: float):
        self._guide_rails = []
        self._face_plane = None
        if self.space != "model":
            self._active_snap = None
            x, y = self.layout_view.screen_to_paper(px, py)
            entered = self._drawing_through()
            if entered is not None:
                # Inside a detail you are picking in the model, so the model's
                # own features are what to land on — through the detail,
                # because that is where they appear on screen. Before the grid,
                # for the reason it is before it in the model: the grid is
                # where a point goes when nothing better is near it.
                snap = self.snaps.find(
                    self._eye(), px, py, self.width(), self.height(),
                    base_point=self.snap_base,
                    pending_points=self.pending_points,
                    picked_points=self.picked_points,
                    clip=self._clip_vectors(entered.id),
                    exclude_ids=self._elsewhere(entered.id),
                    on_curve=self.snap_on,
                    hidden=self.snap_hider(self._clip_vectors(entered.id)))
                if snap is not None:
                    self._active_snap = snap
                    return snap[0]
                from ..core.layout import detail_model_point
                return detail_model_point(
                    entered, x, y,
                    self.grid_snap_step if self.grid_snap else 0.0)
            snap = self.layout_view.note_snap(px, py, self.snaps)
            locked = self._locked_axis() or self.point_axis
            if locked is not None:
                base, axis = (np.asarray(v, float) for v in locked)
                unit = normalize(axis)
                hit = np.asarray(snap[0] if snap is not None else (x, y, 0.0))
                distance = float(np.dot(hit - base, unit))
                if snap is not None:
                    self._active_snap = snap
                elif self.grid_snap and self.grid_snap_step > 0:
                    distance = round(distance / self.grid_snap_step) * self.grid_snap_step
                return tuple(float(c) for c in base + distance * unit)
            if snap is not None:
                self._active_snap = snap
                return snap[0]
            if self.grid_snap and self.grid_snap_step > 0:
                step = self.grid_snap_step
                x, y = round(x / step) * step, round(y / step) * step
            shift = bool(QApplication.queryKeyboardModifiers()
                         & Qt.KeyboardModifier.ShiftModifier)
            if self.snap_base is not None and (self.ortho != shift):
                bx, by, _ = self.snap_base
                if self.point_frame:
                    x, y = square_corner(bx, by, x, y)
                else:
                    x, y, _free = angle_step_point(bx, by, x, y,
                                                   45.0 if shift else 90.0)
            return (float(x), float(y), 0.0)
        locked = self._locked_axis() or self.point_axis
        if locked is not None:
            base, axis = (np.asarray(v, float) for v in locked)
            unit = normalize(axis)
            # A held direction used to switch the object snaps off, which
            # left no way to run a line out to the height of something
            # already drawn. The snap cannot pull the point off the line,
            # but it can say where along it the thing it found sits.
            snap = self.snaps.find(self.camera, px, py, self.width(),
                                   self.height(), base_point=self.snap_base,
                                   pending_points=self.pending_points,
                                   picked_points=self.picked_points,
                                   clip=self._clip_vectors(self.cut_key),
                                   on_curve=self.snap_on,
                                   hidden=self.snap_hider(
                                       self._clip_vectors(self.cut_key)),
                                   along=(base, unit),
                                   exclude_ids=self._unseen(self.cut_key),
                                   shown_points=self.shown_control_points())
            if snap is not None:
                self._active_snap = snap
                t = float(np.dot(np.asarray(snap[0], float) - base, unit))
                return tuple(float(c) for c in base + t * unit)
            self._active_snap = None
            origin, direction = self.camera.ray_through(
                px, py, self.width(), self.height())
            t = ray_line_parameter(origin, direction, base, axis)
            if t is None:
                return None
            # the CPlane's own direction when the axis lies along it, so a
            # rail reads the same here as it does on a free pick; an axis
            # standing out of it has only the point nearest the ray
            cursor = None
            if abs(float(np.dot(unit, self.cplane.normal))) < 0.99:
                cursor = ray_plane_any(origin, direction, base,
                                       self.cplane.normal)
            if cursor is None:
                cursor = base + t * unit
            level, self._guide_rails = self.snaps.align_on_axis(
                self.camera, cursor, base, unit, px, py, self.width(),
                self.height())
            if level is not None:
                self._active_snap = (self._guide_rails[0][1], "track")
                return self._guide_rails[0][1]
            if self.grid_snap:
                t = round(t / self.grid_snap_step) * self.grid_snap_step
            return tuple(float(c) for c in base + t * unit)
        face = None
        if (self.face_start and self.point_plane is None
                and self.section is None and not self._projecting()):
            face = self._flat_face_at(px, py)
        snap = self._snap_at(px, py)
        track = None
        if snap is None or snap[1] == "near":
            track = self._guide_line_snap(px, py)
            if track is None or track[0][1] != "int":
                clip = self._clip_vectors(self.cut_key)
                track = self.snaps.rail_crossing(
                    self.cplane, self.camera, px, py, self.width(),
                    self.height(), clip=clip,
                    exclude_ids=self._unseen(self.cut_key),
                    hidden=self.snap_hider(clip)) or track
            # beside an edge Near would take the point off the line
            if snap is not None and track is not None \
                    and track[0][1] != "int":
                track = None
        if track is not None:
            self._guide_rails = [track[1]]
            self._active_snap = track[0]
            return track[0][0]
        if snap is not None:
            self._active_snap = snap
            self._face_plane = face
            if not self._on_face(snap[0]) or self._faces_meet_at(snap[0]):
                self._face_plane = None
            if snap[1] in ("mid", "perp"):
                line = self.snaps.guide_line_through(snap[0])
                if line is not None:
                    self._guide_rails = [line]
            return snap[0]
        self._active_snap = None
        origin, direction = self.camera.ray_through(px, py, self.width(),
                                                    self.height())
        if face is not None:
            hit = ray_plane(origin, direction, face.origin, face.normal)
            if hit is not None:
                self._face_plane = face
                if self.grid_snap:
                    hit = face.snap_to_grid(hit, self.grid_snap_step)
                return tuple(round(float(c), 9) for c in hit)
        plane = (self.cplane.origin, self.cplane.normal)
        if self.point_plane is not None:
            o, n = (np.asarray(v, float) for v in self.point_plane)
            n = n / (np.linalg.norm(n) or 1.0)
            if abs(abs(float(np.dot(n, normalize(self.cplane.normal))))
                   - 1.0) > 1e-9:
                # the command holds the pick to a plane of its own, turned
                # from the CPlane, which the grid and ortho, both about the
                # CPlane, have nothing to say on
                hit = ray_plane(origin, direction, o, n)
                return None if hit is None else tuple(float(c) for c in hit)
            # level with the CPlane, only raised: a rectangle begun on top
            # of a post stays up there, where the grid and ortho still hold
            plane = (o, n)
        hit = ray_plane(origin, direction, *plane)
        if hit is None:
            return None
        cursor = hit
        free = (True, True)                 # which of u, v a guide may set
        if self.grid_snap:
            hit = np.asarray(
                self.cplane.snap_to_grid(hit, self.grid_snap_step))
        # ortho constrains to the dominant CPlane axis from the base point;
        # Shift is the momentary override (toggles the persistent setting)
        shift = bool(QApplication.queryKeyboardModifiers()
                     & Qt.KeyboardModifier.ShiftModifier)
        if self.snap_base is not None and (self.ortho != shift):
            bu, bv, bw = self.cplane.from_world(self.snap_base)
            # read the cursor at the base's height: in perspective the hit
            # on the plane below a raised base lies off to one side of it
            # and would pick the axis the cursor is not pointing along
            level = ray_plane(origin, direction,
                              np.asarray(self.snap_base, float),
                              self.cplane.normal)
            if level is not None:
                hit = level
                if self.grid_snap:
                    hit = np.asarray(
                        self.cplane.snap_to_grid(hit, self.grid_snap_step))
            u, v, _w = self.cplane.from_world(hit)
            # the constrained point lies on an axis THROUGH the base, so
            # every coordinate but the driven one is the base's — `bw`,
            # not the hit's, or a line started on a snapped corner off
            # the plane runs level in this view and diagonal in the next
            if self.point_frame:
                # A frame's corner on an axis through its first one is a
                # frame with no width, a line. Square for a frame is equal
                # sides, as Shift gives in any drawing program.
                hit = np.asarray(self.cplane.to_world(
                    *square_corner(bu, bv, u, v), bw))
                free = (False, False)
            else:
                # Ortho holds to right angles, Shift alone also to the
                # diagonals between them
                step = 45.0 if shift else 90.0
                angle = self._step_angle_on_screen(px, py, step)
                if angle is not None:
                    c = math.cos(math.radians(angle))
                    s = math.sin(math.radians(angle))
                    along = c * self.cplane.xdir + s * self.cplane.ydir
                    base = np.asarray(self.snap_base, float)
                    t = ray_line_parameter(origin, direction, base, along)
                    if t is not None:
                        u, v = bu + t * c, bv + t * s
                        if self.grid_snap:
                            u, v, _w = self.cplane.from_world(
                                self.cplane.snap_to_grid(
                                    self.cplane.to_world(u, v, bw),
                                    self.grid_snap_step))
                u, v, free = angle_step_point(bu, bv, u, v, step, angle)
                hit = np.asarray(self.cplane.to_world(u, v, bw))
        hit, self._guide_rails = self.snaps.align(
            self.cplane, self.camera, cursor, hit, px, py, self.width(),
            self.height(), free)
        if self._guide_rails:
            self._active_snap = (hit, "track")
        return tuple(round(float(c), 9) for c in hit)

    def _step_angle_on_screen(self, px: float, py: float, step: float):
        """The multiple of `step` degrees in the CPlane, from the snap base,
        whose drawing on screen points closest to the cursor."""
        base = np.asarray(self.snap_base, float)
        w, h = self.width(), self.height()
        reach = max(float(np.linalg.norm(self.camera.position - base)),
                    1.0) * 1e-3
        angles = [k * step for k in range(int(round(360.0 / step)))]
        ends = [base]
        for a in angles:
            r = math.radians(a)
            ends.append(base + reach * (math.cos(r) * self.cplane.xdir
                                        + math.sin(r) * self.cplane.ydir))
        scr = self.camera.project(np.asarray(ends, float), w, h)
        if scr[0, 2] <= 0:
            return None
        tips = [p[:2] if p[2] > 0 else None for p in scr[1:]]
        i = step_on_screen(scr[0, :2], tips, (px, py))
        return None if i is None else angles[i]

    def _guide_line_snap(self, px: float, py: float):
        """On a line through two guides: (snap, rail), the snap being where
        the line crosses an edge near the cursor, else the point on it."""
        on_line = self.snaps.on_guide_line(self.camera, px, py, self.width(),
                                           self.height())
        if on_line is None:
            return None
        a, b = (np.asarray(g, float) for g in on_line[1])
        clip = self._clip_vectors(self.cut_key)
        crossing = self.snaps.find(
            self.camera, px, py, self.width(), self.height(),
            base_point=self.snap_base, clip=clip, along=(a, b - a),
            exclude_ids=self._unseen(self.cut_key),
            hidden=self.snap_hider(clip))
        if crossing is not None and crossing[1] == "int":
            return crossing, on_line[1]
        return (on_line[0], "track"), on_line[1]

    def _reject_boxes(self, boxes: list, x0, y0, x1, y1, w, h) -> np.ndarray:
        """Mask over `boxes`: True where one projects clear of the rect.

        Every box at once, in one projection, because clicking asks this of
        every object in the scene. Projecting eight corners is a few dozen
        flops wrapped in enough numpy call overhead to dwarf them, so done
        per object the overhead *is* the cost of the click — the same reason
        `_cull` tests the whole draw list in a single array operation.
        """
        if not len(boxes):
            return np.zeros(0, bool)
        return self._reject_extents(np.array([b[0] for b in boxes], float),
                                    np.array([b[1] for b in boxes], float),
                                    x0, y0, x1, y1, w, h)

    def _reject_extents(self, mins, maxs, x0, y0, x1, y1, w, h) -> np.ndarray:
        """The same test over boxes already in (N, 3) min/max arrays."""
        n = len(mins)
        if not n:
            return np.zeros(0, bool)
        corners = np.where(_BOX_CORNERS[None, :, :],
                           maxs[:, None, :], mins[:, None, :])
        eye = self._eye()
        scr = eye.project(corners.reshape(-1, 3), w, h).reshape(n, 8, 3)
        xs, ys = scr[:, :, 0], scr[:, :, 1]
        outside = ((xs.max(axis=1) < x0) | (xs.min(axis=1) > x1)
                   | (ys.max(axis=1) < y0) | (ys.min(axis=1) > y1))
        # a parallel view draws what is above its eye plane too
        behind = scr[:, :, 2] <= -parallel_lift(eye)
        # A box crossing the camera plane projects nonsense, so the screen
        # test above cannot be trusted for it and it has to be kept. One
        # wholly behind the camera is not that case: it cannot be under the
        # cursor at all. Working inside a model, that is most of the model.
        return (outside & ~behind.any(axis=1)) | behind.all(axis=1)

    def _extents_inside(self, mins, maxs, rect, w, h) -> np.ndarray:
        """Which (N, 3) boxes project wholly inside a screen rect, all eight
        corners in front of the eye."""
        n = len(mins)
        if not n:
            return np.zeros(0, bool)
        corners = np.where(_BOX_CORNERS[None, :, :],
                           maxs[:, None, :], mins[:, None, :])
        scr = lifted(self._eye()).project(corners.reshape(-1, 3), w,
                                          h).reshape(n, 8, 3)
        xs, ys = scr[:, :, 0], scr[:, :, 1]
        return ((scr[:, :, 2] > 0).all(axis=1)
                & (xs.min(axis=1) >= rect[0]) & (xs.max(axis=1) <= rect[2])
                & (ys.min(axis=1) >= rect[1]) & (ys.max(axis=1) <= rect[3]))

    def _pick_reject(self, mesh, x0, y0, x1, y1, w, h) -> bool:
        """True if the mesh's bbox projects fully outside a screen rect."""
        b = mesh.bounds()
        if b is None:
            return True
        return bool(self._reject_boxes([b], x0, y0, x1, y1, w, h)[0])

    def _pick_candidates(self, objects: list, x0, y0, x1, y1, w, h) -> list:
        """`objects`, minus the ones whose bounds project clear of the rect.

        Callers filter for selectability first: asking an object for its mesh
        tessellates it, and one that can never be picked should not be made
        to pay for that.
        """
        boxed = [(obj, _pick_bounds(obj)) for obj in objects]
        boxed = [(obj, b) for obj, b in boxed if b is not None]
        if not boxed:
            return []
        drop = self._reject_boxes([b for _, b in boxed], x0, y0, x1, y1, w, h)
        return [obj for (obj, _), d in zip(boxed, drop) if not d]

    def _pick_pool(self, with_locked: bool = False) -> tuple:
        """(objects, their box lows, their box highs) for every object that
        can be picked here, in drawing order: boxes that hold all a pick can
        catch of each, a text's frame included. `with_locked` is for a
        prompt that may aim at locked objects.

        Kept until the scene, a layer, a look or a mesh changes: gathering
        it object by object was most of a click on forty thousand."""
        scene = self.scene
        shown = self._shown_here()
        key = (scene.revision, scene.showing_only, self.cut_key,
               self._put_by_sections() if self.space == "model" else None,
               tuple((la.id, la.visible, la.locked, la.parent)
                     for la in scene.layers.all()),
               SceneObject.look_epoch)
        kept = (self._locked_pool_kept if with_locked
                else self._pick_pool_kept)
        if (kept is not None and kept[0] == key
                and kept[1] == SceneObject.geometry_epoch
                and len(kept[2]) == len(shown)
                and all(map(operator.is_, kept[2], shown))):
            return kept[3]
        from ..core.text_object import TextShape
        objects, lows, highs = [], [], []
        # what is shown is in sight on a visible layer already: only a lock
        # is left to ask about, and a layer is asked once
        locked = {}
        for obj in shown:
            held = locked.get(obj.layer_id)
            if held is None:
                held = locked[obj.layer_id] = scene.layers.is_locked(
                    obj.layer_id)
            if not with_locked and (held or scene._held(obj)):
                continue
            b = obj.mesh.bounds()
            shape = obj.shape
            if isinstance(shape, TextShape):
                # Only near enough to be worth the exact test, which
                # measures the frame for the few under the cursor.
                if b is None:
                    box = shape.frame_box()
                    b = box.min(axis=0), box.max(axis=0)
                else:
                    reach = shape.frame_reach
                    b = b[0] - reach, b[1] + reach
            elif b is None:
                continue
            lo, hi = b
            objects.append(obj)
            lows.append(lo)
            highs.append(hi)
        pool = (objects, np.array(lows, float).reshape(-1, 3),
                np.array(highs, float).reshape(-1, 3))
        # read after the meshes the boxes asked for were made
        entry = (key, SceneObject.geometry_epoch, shown, pool)
        if with_locked:
            self._locked_pool_kept = entry
        else:
            self._pick_pool_kept = entry
        return pool

    def _pick_near(self, x0, y0, x1, y1, w, h, keep=None,
                   with_locked=False) -> list:
        """The pickable objects whose bounds can reach a screen rect, those
        `keep` turns down left out."""
        objects, lows, highs = self._pick_pool(with_locked)
        drop = self._reject_extents(lows, highs, x0, y0, x1, y1, w, h)
        near = [objects[i] for i in np.flatnonzero(~drop)]
        return near if keep is None else [o for o in near if keep(o)]

    def _near_primitives(self, index, x0, y0, x1, y1, w, h, offset=None):
        """Which of an indexed mesh's primitives can reach a screen rect.

        Narrowing the drawing to the objects near the cursor does nothing
        when one object *is* the drawing — a scanned mesh of millions of
        triangles. Its chunks are rejected by exactly the test that rejects
        whole objects, so a chunk straddling the camera plane is kept for
        the same reason an object is.

        None means "all of them": either the mesh is small enough to have no
        index, or nothing was rejected and subsetting would be pure cost.
        """
        if index is None:
            return None
        # An index is built in the mesh's own coordinates; its boxes come
        # out to the world here, and there are hundreds of them where
        # there are millions of triangles.
        mins, maxs = index.mins, index.maxs
        if offset is not None and np.any(offset):
            mins, maxs = mins + offset, maxs + offset
        drop = self._reject_extents(mins, maxs, x0, y0, x1, y1, w, h)
        if not drop.any():
            return None
        return index.gather(~drop)

    def _near_triangles(self, mesh, x0, y0, x1, y1, w, h) -> tuple:
        """(triangles worth testing, where each sits in the mesh or None).

        The second half matters wherever the answer is an index — a winner
        found at position 3 of a narrowed set is not triangle 3 of the mesh.
        """
        sub = self._near_primitives(mesh.triangle_index(),
                                    x0, y0, x1, y1, w, h, mesh.origin)
        return (mesh.triangles if sub is None else mesh.triangles[sub]), sub

    def _near_segments(self, mesh, x0, y0, x1, y1, w, h) -> tuple:
        """(edge segments worth testing, where each sits in the mesh).

        In the world's coordinates, like everything that is about to be
        projected onto the screen. The narrowing happens in the mesh's
        own, where its index is, and only what survives is moved out:
        a handful of segments rather than a survey.
        """
        sub = self._near_primitives(mesh.segment_index(),
                                    x0, y0, x1, y1, w, h, mesh.origin)
        near = mesh.local_edges if sub is None else mesh.local_edges[sub]
        return mesh.to_world(near), sub

    def _near_segments_local(self, mesh, x0, y0, x1, y1, w, h) -> tuple:
        """The same, left in the mesh's own coordinates for a caller that
        works there (the pick moves the ray, not the mesh)."""
        sub = self._near_primitives(mesh.segment_index(),
                                    x0, y0, x1, y1, w, h, mesh.origin)
        return ((mesh.local_edges if sub is None
                 else mesh.local_edges[sub]), sub)

    def _selection_color(self, obj_id: str) -> tuple:
        """The gold to draw a selected object in: full, or dimmed while the
        selection is held because Properties is showing something else. The
        object chooser's row stays full gold, because it is what you are
        pointing at."""
        if self.selection.held and obj_id != self._choice_hover:
            return theme.HELD_SELECTION_COLOR
        return theme.SELECTION_COLOR

    def flash(self, ids):
        """Light these objects in the change colour for a moment, fading
        back to their own: what Join or Explode made, so it is seen."""
        now = time.monotonic()
        self._flashes.update({obj_id: now for obj_id in ids})
        self._flash_tick()

    def _flash_tick(self):
        now = time.monotonic()
        self._flashes = {i: t for i, t in self._flashes.items()
                         if now - t < theme.CHANGE_FLASH_SECONDS}
        self.update()
        if self._flashes:
            QTimer.singleShot(16, self, self._flash_tick)

    def _flash_amount(self, obj_id: str) -> float:
        """1 while the flash holds, then fading to 0 when it is over."""
        start = self._flashes.get(obj_id)
        if start is None:
            return 0.0
        elapsed = time.monotonic() - start
        if elapsed >= theme.CHANGE_FLASH_SECONDS:
            return 0.0
        fade = theme.CHANGE_FLASH_SECONDS - theme.CHANGE_FLASH_HOLD
        return min(1.0, 1.0 - (elapsed - theme.CHANGE_FLASH_HOLD) / fade)

    def _live_preview(self) -> dict:
        """{object id: 4x4} for what a gumball drag is carrying: drawn
        moved, not yet changed. Shared by every pane through the selection;
        a sheet draws the model as it stands."""
        if self._target is not None:
            return {}
        return getattr(self.selection, "live_preview", None) or {}

    def _looks_selected(self, obj_id: str) -> bool:
        """Drawn in the selection colour: either it is selected, or it is
        the row the object chooser is sitting on. Pointing at a row has to
        light the object itself, because a list of names does not tell you
        which of the things on screen is which."""
        return (self.selection.is_selected(obj_id)
                or obj_id == self._choice_hover)

    def set_choice_hover(self, obj_id: str | None):
        """Light one object as if it were selected, or nothing for None.

        In every pane, not just this one. The row you are pointing at is
        very often the object hidden behind the one in front, which in this
        view is exactly the object you cannot see: the Front pane is where
        it shows up, and lighting it there is the whole point.
        """
        for view in self._sibling_views():
            if obj_id != view._choice_hover:
                view._choice_hover = obj_id
                view.update()

    def set_part_finder(self, finder):
        """Light the face or edge under the cursor from now on, the one
        `finder(x, y)` names, or nothing any more for None."""
        if finder is None and self._part_finder is None:
            return
        self._part_finder = finder
        self._set_part_hover(None)
        self._aim_soon()

    def hold_part_chord(self, held: bool):
        """While Ctrl and Shift are held, light the face, edge or point
        a click would take."""
        if held != self._part_chord:
            self._part_chord = held
            self._set_part_hover(None)
            self._aim_soon()

    def _live_finder(self):
        """What names the part to light. Ctrl+Shift goes before a prompt's
        own, as its click does."""
        if (self._part_chord and not self.point_mode and self._hand is None
                and (self.space == "model"
                     or self.layout_view._entered() is not None)):
            return self._chord_part
        return self._part_finder

    def _chord_part(self, x, y):
        """What a Ctrl+Shift click takes, None where a press goes to a
        control point or the gumball."""
        gb = self._live_gumball()
        if (self._box_active or gb.drag is not None
                or getattr(gb, "relocating", False)
                or self._cv_hit(x, y) is not None
                or gb.hit_test(x, y) is not None):
            return None
        hit = self.pick_subobject(x, y)
        if hit is None:
            return None
        if hit[1] != "vertex":
            return hit, None
        points = self.held_points(self.scene.get(hit[0]))
        return hit, tuple(float(c) for c in points[hit[2]])

    def set_hand(self, hand):
        """Left drags go to `hand` from now on, None for as usual."""
        if hand is not self._hand:
            self._hand, self._hand_down, self._hand_text = hand, False, None
            self.update()

    def say_at(self, text: str | None, x: float, y: float):
        """Show `text` beside the cursor while a hand drags, None for
        nothing."""
        self._hand_text = None if text is None else (text, x, y)

    def _set_part_hover(self, part, dot=None):
        """In every pane, for the reason set_choice_hover is. A part an open
        list points at stays lit, though the cursor has left the pane and
        the keys are up."""
        listed = next((view._choice_part for view in self._sibling_views()
                       if view._choice_part is not None), None)
        if listed is not None:
            part, dot = listed, None
        obj = self.scene.get(part[0]) if part is not None else None
        mesh = obj.mesh.uid if obj is not None else None
        for view in self._sibling_views():
            if (part, mesh, dot) != (view._part_hover, view._part_mesh,
                                     view._part_dot):
                view._part_hover, view._part_mesh = part, mesh
                view._part_dot = dot
                view.update()

    def _aim_soon(self):
        """Look again at what is under the cursor, once for any number of
        moves, and less often where looking is slow."""
        if (self._live_finder() is not None and self._hover_px is not None
                and not self._part_timer.isActive()):
            self._part_timer.start(int(min(100.0, 2.0 * self._part_ms)))

    def _aim_at_part(self):
        finder = self._live_finder()
        if finder is None or self._hover_px is None:
            return
        start = time.perf_counter()
        found = finder(self._hover_px.x(), self._hover_px.y())
        self._part_ms = (time.perf_counter() - start) * 1000.0
        self._set_part_hover(*(found or (None,)))

    def _part_at(self, pos):
        """The face or edge a click at `pos` takes, if one is asked for."""
        if self._part_finder is None:
            return None
        found = self._part_finder(pos.x(), pos.y())
        return found[0] if found and found[0][1] not in HINT_KINDS else None

    def _sibling_views(self) -> list:
        """Every pane in this window, this one included, or just this one
        when there is no window to ask."""
        panes = getattr(self.window(), "all_viewports", None)
        views = panes() if panes is not None else [self]
        return views if self in views else [*views, self]

    def picture_border_at(self, px: float, py: float,
                          radius: float = PICK_RADIUS_PX) -> str | None:
        """The picture whose border, trimmed or whole, passes within
        `radius` pixels of the click: what a click on a picture's trim
        edge means, a picture having no edges of its own to pick."""
        from ..core import geometry as g, hlr
        best = None
        for obj in self._shown_here():
            if obj.kind != "picture":
                continue
            try:
                lines = hlr.edges_to_polylines(
                    g.edges_of(obj.shape.face()))
            except Exception:
                continue
            for line in lines:
                pts = np.asarray(line, float)
                if len(pts) < 2:
                    continue
                scr = self.camera.project(pts, self.width(), self.height())
                a, b = scr[:-1, :2], scr[1:, :2]
                ab = b - a
                length2 = np.einsum("ij,ij->i", ab, ab)
                t = np.clip(np.einsum("ij,ij->i", np.array([px, py]) - a, ab)
                            / np.where(length2 > 0, length2, 1.0), 0.0, 1.0)
                gap = np.linalg.norm(a + t[:, None] * ab - (px, py), axis=1)
                near = float(gap.min())
                if near <= radius and (best is None or near < best[0]):
                    best = (near, obj.id)
        return None if best is None else best[1]

    def pick_object(self, px: float, py: float) -> str | None:
        hits = self.pick_objects(px, py)
        return hits[0] if hits else None

    def point_on(self, obj_id: str, px: float, py: float):
        """The point on an object nearest the ray through a pixel, or None.

        Where a click landed on what it picked, for a command that needs
        to know which part was meant, trim above all (#31). Of the points
        the ray passes through, the nearest to the eye is the one seen.
        Asked only when a command wants it: an exact distance on a large
        solid is not free, and a plain click should not pay for it.
        """
        obj = self.scene.get(obj_id)
        if obj is None:
            return None
        shape = obj.shape
        if hasattr(shape, "face") and callable(shape.face):
            shape = shape.face()                  # a picture's own plane
        try:
            from OCP.BRepExtrema import BRepExtrema_DistShapeShape
            from OCP.gp import gp_Pnt
            from ..core import geometry as g
            origin, direction = self._eye().ray_through(
                px, py, self.width(), self.height())
            origin = np.asarray(origin, float)
            direction = np.asarray(direction, float)
            direction /= np.linalg.norm(direction) or 1.0
            lo, hi = drawn_box(obj)
            reach = (float(np.linalg.norm(np.subtract(hi, lo)))
                     + float(np.linalg.norm(np.add(lo, hi) / 2 - origin)) + 1.0)
            ray = g.make_line(tuple(origin), tuple(origin + direction * reach))
            dist = BRepExtrema_DistShapeShape(shape, ray)
            if not dist.IsDone() or dist.NbSolution() == 0:
                return None
            best, best_t = None, float("inf")
            for i in range(1, dist.NbSolution() + 1):
                p = dist.PointOnShape1(i)
                t = p.Distance(gp_Pnt(*origin))
                if t < best_t:
                    best, best_t = (p.X(), p.Y(), p.Z()), t
            return best
        except Exception:                                   # noqa: BLE001
            return None                 # a mesh, a cloud: no exact point

    def _pick_clip(self, obj=None) -> list:
        """The clip equations what is picked here is cut by: what a
        clipping plane took away is not there to click on. A plane itself
        is never cut, so it stays reachable."""
        if obj is not None and obj.clip_plane is not None:
            return []
        view = self.clip_view()
        return self._clip_vectors(view) if view is not None else []

    @staticmethod
    def _cut_hits(t, origin, direction, clip):
        """Ray hits `t`, those landing where a plane cut away put out of
        reach (np.inf)."""
        if not clip or not len(t):
            return t
        from ..core.snaps import in_sight
        t = np.array(t, float)
        hit = np.isfinite(t)
        if hit.any():
            at = (np.asarray(origin, float)[None, :]
                  + t[hit, None] * np.asarray(direction, float)[None, :])
            seen = in_sight(at, clip)
            t[np.flatnonzero(hit)[~seen]] = np.inf
        return t

    def _cut_segments(self, pts, clip, eye):
        """World segment ends (2N, 3) cut back to what is in sight, by the
        clipping planes and before the eye, and a mask of the segments with
        anything left."""
        from ..core.snaps import _clipped_segments, ahead_of_eye
        a, b, keep = pts[0::2], pts[1::2], np.ones(len(pts) // 2, bool)
        if clip:
            a, b, keep = _clipped_segments(a, b, clip)
        a, b = ahead_of_eye(a, b, eye, self.width(), self.height())
        out = np.empty((2 * len(a), 3))
        out[0::2], out[1::2] = a, b
        return out, keep

    def pick_objects(self, px: float, py: float) -> list[str]:
        """Every object under the pixel, nearest first."""
        return [obj_id for _depth, obj_id in self.pick_hits(px, py)]

    def pick_hits(self, px: float, py: float) -> list[tuple[float, str]]:
        """Every object under the pixel as (depth, id), nearest first.

        A click takes the first of these and always has. Holding the button
        still offers the whole list instead, so the thing behind the thing
        in front is reachable without hiding half the scene first. The
        depths come out with it because two objects in the same place are
        a different matter from one behind another, and only the numbers
        tell them apart (see ids_in_the_same_place).
        """
        w, h = self.width(), self.height()
        eye = self._eye()
        eye, origin, direction = _pick_ray(eye, px, py, w, h)
        found: list[tuple[float, str]] = []
        from ..core.dimension import DimensionShape
        from ..core.level import LevelShape
        from ..core.text_object import TextShape

        r = PICK_RADIUS_PX
        allows = self.selection.filter_allows
        for obj in self._pick_near(px - r, py - r, px + r, py + r, w, h,
                                   lambda o: allows(o.kind)):
            mesh = obj.mesh
            depth = np.inf
            hit = False
            cut = self._pick_clip(obj)
            if mesh.is_cloud:
                # Nearest point within the pick radius, over an even
                # sample of the cloud: a box test would select a room-sized
                # scan from anywhere inside it, which is everywhere.
                pt_depth = self._nearest_cloud_point(mesh, eye, px, py, w, h)
                if pt_depth is not None:
                    found.append((pt_depth, obj.id))
                continue
            shaded_faces = mesh.has_faces and (
                obj.kind in ("picture", "hatch")
                or self._pick_mode() != "wireframe")
            if shaded_faces:
                tris, _ = self._near_triangles(mesh, px - r, py - r,
                                               px + r, py + r, w, h)
                # The ray moves into the mesh's coordinates rather than
                # the mesh into the world's: a ray is three numbers and a
                # survey mesh is millions, and the distance along it,
                # which is the answer, is the same either way.
                here = origin - mesh.origin
                t = ray_triangle_hits(here, direction,
                                      mesh.local[tris[:, 0]].astype(float),
                                      mesh.local[tris[:, 1]].astype(float),
                                      mesh.local[tris[:, 2]].astype(float))
                t = self._cut_hits(t, origin, direction, cut)
                tmin = t.min() if len(t) else np.inf
                if np.isfinite(tmin):
                    depth = tmin
                    hit = True
            if not hit and isinstance(obj.shape, TextShape):
                # text is picked anywhere inside its frame, not only on
                # the letters
                box = obj.shape.frame_box()
                t = ray_triangle_hits(np.asarray(origin, float), direction,
                                      box[[0, 0]], box[[1, 2]], box[[2, 3]])
                t = self._cut_hits(t, origin, direction, cut)
                if np.isfinite(t.min()):
                    depth = float(t.min())
                    hit = True
            # A shaded object is clicked by its faces, but a flat one seen
            # edge on has none on screen: a clipping plane from the side
            # could only be caught with a band over a corner. When every
            # face near the click is edge on, a miss tries the edges as a
            # wireframe click does. Only then: a face in plain view that
            # missed has no claim on the click, or the surface beside a
            # seam, or the box beside a floor, would take it by its edge.
            # A dimension is its lines as much as its figures, which are
            # its only faces: a click on either picks it.
            # A hit object's own edge in front of its face is seen and
            # counts: a column trimmed flush with a slab is clicked by
            # the outline it leaves on the slab's top.
            edges_on_show = (not shaded_faces
                             or isinstance(obj.shape,
                                           (DimensionShape, LevelShape))
                             or (not hit and seen_edge_on(mesh.local, tris,
                                                          direction)))
            if len(mesh.local_edges) and shaded_faces and hit:
                edge_depth = self._edge_depth_at(mesh, eye, px, py, w, h, cut)
                if edge_depth is not None and edge_depth < depth:
                    depth = edge_depth
            elif len(mesh.local_edges) and edges_on_show:
                segs, _ = self._near_segments_local(mesh, px - r, py - r,
                                                    px + r, py + r, w, h)
                pts, kept = self._cut_segments(
                    mesh.to_world(segs.reshape(-1, 3)).astype(float), cut,
                    eye)
                scr = eye.project(pts, w, h)
                a, b = scr[0::2], scr[1::2]
                d2 = _point_segment_dist2(np.array([px, py]), a[:, :2],
                                          b[:, :2])
                near = ((d2 < PICK_RADIUS_PX ** 2) & kept
                        & (a[:, 2] > 0) & (b[:, 2] > 0))
                if near.any():
                    seg_depth = _depth_under(eye, px, py, a[near],
                                             b[near]).min()
                    if seg_depth > 0:
                        # small bias so curves on surfaces stay selectable
                        seg_depth *= 0.999
                        if seg_depth < depth:
                            depth = seg_depth
                        hit = True
            if (not shaded_faces and len(mesh.local_isos)
                    and self._target is None
                    and self.shows_isocurves(self._pick_mode())):
                # a wireframe surface is clicked by its isocurves too
                iso_depth = self._near_iso_depth(mesh, eye, px, py, w, h,
                                                 cut)
                if iso_depth is not None and iso_depth < depth:
                    depth = iso_depth
                    hit = True
            if len(mesh.local_points):
                pts = mesh.points.astype(float)
                scr = eye.project(pts, w, h)
                d2 = ((scr[:, 0] - px) ** 2 + (scr[:, 1] - py) ** 2)
                near = d2 < PICK_RADIUS_PX ** 2
                if cut:
                    from ..core.snaps import in_sight
                    near &= in_sight(pts, cut)
                if near.any():
                    pt_depth = scr[near, 2].min()
                    if pt_depth > 0:
                        # points win ties: they're drawn on top
                        pt_depth *= 0.998
                        if pt_depth < depth:
                            depth = pt_depth
                        hit = True
            if hit:
                found.append((depth, obj.id))
        if allows("surface"):
            there = {i for _depth, i in found}
            found += [hit for hit in self._sections_under(
                px, py, origin, direction) if hit[1] not in there]
        # by depth alone, so objects at the same distance keep scene order
        found.sort(key=lambda d: d[0])
        return found

    # How near a shaded object's edge has to be to count for it: the line
    # itself, not the pick radius around it, or a nearer solid's outline
    # takes clicks aimed past it.
    EDGE_ON_FACE_PX = 2.5

    def _edge_depth_at(self, mesh, eye, px, py, w, h, cut):
        """Depth of the object's own edge right under the cursor, measured
        where the cursor is along it, or None when none runs there."""
        r = self.EDGE_ON_FACE_PX
        segs, _ = self._near_segments_local(mesh, px - r, py - r,
                                            px + r, py + r, w, h)
        if not len(segs):
            return None
        pts, kept = self._cut_segments(
            mesh.to_world(segs.reshape(-1, 3)).astype(float), cut, eye)
        scr = eye.project(pts, w, h)
        a, b = scr[0::2], scr[1::2]
        d2 = _point_segment_dist2(np.array([px, py]), a[:, :2], b[:, :2])
        z = _depth_under(eye, px, py, a, b)
        near = (d2 < r * r) & kept & (a[:, 2] > 0) & (b[:, 2] > 0)
        if not near.any():
            return None
        # nearer by a hair, as a curve drawn on a surface is
        return float(z[near].min()) * 0.999

    def _near_iso_depth(self, mesh, eye, px, py, w, h, cut):
        """Depth of the isocurve nearest the cursor within the pick
        radius, or None when none is that close."""
        pts, kept = self._cut_segments(
            mesh.to_world(mesh.local_isos.reshape(-1, 3)).astype(float), cut,
            eye)
        if not len(pts):
            return None
        scr = eye.project(pts, w, h)
        a, b = scr[0::2], scr[1::2]
        d2 = _point_segment_dist2(np.array([px, py]), a[:, :2], b[:, :2])
        near = ((d2 < PICK_RADIUS_PX ** 2) & kept
                & (a[:, 2] > 0) & (b[:, 2] > 0))
        if not near.any():
            return None
        return float(_depth_under(eye, px, py, a[near], b[near]).min())

    # How many of a cloud's points a click or a band projects: enough that
    # a wall of points has one under the cursor, few enough to be instant.
    PICK_CLOUD_SAMPLE = 200_000

    def _cloud_pick_points(self, mesh) -> np.ndarray:
        """An even sample of a cloud, in the world's coordinates.

        Thinned first and moved out afterwards: a scan is held as offsets
        from where it stands, and building the whole of it in doubles to
        take every two-hundredth point would be the expensive half of a
        click. Only the points the view's clipping planes leave in sight.
        """
        n = len(mesh.local)
        stride = max(1, n // self.PICK_CLOUD_SAMPLE)
        pts = mesh.to_world(mesh.local[::stride]).astype(float)
        # what a clipping plane cut away is not there to be picked
        view = self.clip_view()
        clip = self._clip_vectors(view) if view is not None else []
        if clip:
            from ..core.snaps import in_sight
            pts = pts[in_sight(pts, clip)]
        return pts

    def _nearest_cloud_point(self, mesh, eye, px, py, w, h):
        """Depth of the cloud point nearest the cursor within the pick
        radius, or None when none is that close."""
        pts = self._cloud_pick_points(mesh)
        if not len(pts):
            return None
        scr = eye.project(pts, w, h)
        ahead = scr[:, 2] > 0
        d2 = (scr[:, 0] - px) ** 2 + (scr[:, 1] - py) ** 2
        # a scan point is small on screen; give it the same reach a curve has
        near = ahead & (d2 < (PICK_RADIUS_PX * 1.5) ** 2)
        if not near.any():
            return None
        return float(scr[near, 2].min())

    def held_points(self, obj) -> np.ndarray:
        """Where each point a Ctrl+Shift click can hold on `obj` is, by the
        index it is held by: a curve's, a surface's or a solid's corners
        (geometry.vertices_of), a mesh's points once each (welded, as its
        parts are moved). Kept until the shape changes."""
        cache = self.__dict__.setdefault("_held_point_cache", {})
        shape = obj.shape
        entry = cache.get(obj.id)
        if entry is not None and entry[0] is shape:
            return entry[1]
        from ..core import geometry as g
        from ..core.mesh import MeshShape, _weld
        if isinstance(shape, MeshShape):
            pts = np.asarray(_weld(shape.vertices)[0], float)
        elif obj.kind == "curve":
            try:
                pts = np.asarray(g.curve_points(shape), float)
            except Exception:                                   # noqa: BLE001
                pts = np.zeros((0, 3))
        else:
            try:
                pts = np.asarray(g.vertex_points(shape), float)
            except Exception:                                   # noqa: BLE001
                pts = np.zeros((0, 3))
        pts = pts.reshape(-1, 3)
        cache[obj.id] = (shape, pts)
        return pts

    def _pick_point(self, objects, px, py, w, h):
        """(obj_id, "vertex", index) of the point nearest the pixel within
        the pick radius, one in sight and not cut away, or None. Points
        come before edges and faces: the smallest target, and the one a
        click this close to a corner means."""
        eye = _pick_ray(self._eye(), px, py, w, h)[0]
        clip = self._pick_clip()
        hidden = self.snap_hider(clip)
        found = []
        for obj in objects:
            if obj.kind not in PICKED_POINT_KINDS:
                continue
            pts = self.held_points(obj)
            if not len(pts):
                continue
            scr = eye.project(pts, w, h)
            d2 = (scr[:, 0] - px) ** 2 + (scr[:, 1] - py) ** 2
            near = (scr[:, 2] > 0) & (d2 <= PICK_RADIUS_PX ** 2)
            cut = self._pick_clip(obj)
            if cut:
                from ..core.snaps import in_sight
                near &= in_sight(pts, cut)
            for i in np.flatnonzero(near):
                found.append((float(d2[i]), float(scr[i, 2]), obj.id, int(i)))
        for _d2, _depth, oid, i in sorted(found):
            obj = self.scene.get(oid)
            if hidden is not None and hidden(self.held_points(obj)[i]):
                continue
            return (oid, "vertex", i)
        return None

    def pick_part(self, px: float, py: float, locked: bool = False,
                  past=()):
        """pick_subobject on solids and surfaces for someone who means the
        part they see: the seam where a round face closes on itself is
        passed over, and so is the corner at its end. The ids in `past`
        are taken only where nothing else is in sight."""
        if past:
            hit = self._part_past(px, py, locked, past)
            if hit is not None:
                return hit
        return self._part_past(px, py, locked)

    def _part_past(self, px, py, locked, past=()):
        kinds = ("solid", "surface")
        for only in (None, "edge", "face"):
            hit = self.pick_subobject(px, py, only, kinds, locked, past)
            if hit is None:
                if only is None:
                    return None
                continue
            obj_id, kind, index = hit
            if kind == "face" or index not in self._seams(
                    self.scene.get(obj_id))[kind != "edge"]:
                return hit
        return None

    def _seams(self, obj) -> tuple:
        """`mating.seams` of an object, kept until its shape changes."""
        from ..core.mating import seams
        kept = self._seams_kept.get(obj.id)
        if kept is None or kept[0] is not obj.shape:
            kept = self._seams_kept[obj.id] = (obj.shape, seams(obj.shape))
        return kept[1]

    def edge_point_at(self, obj_id: str, index: int, px: float, py: float):
        """The point of an edge nearest a pixel."""
        from ..core.snaps import _world_param
        mesh = self.scene.get(obj_id).mesh
        segs = np.asarray(mesh.to_world(mesh.local_edges[
            np.asarray(mesh.edge_of_segment) == index]), float)
        if not len(segs):
            return None
        eye = self._eye()
        segs = self._cut_segments(segs.reshape(-1, 3), (), eye)[0]
        scr = eye.project(segs, self.width(), self.height())
        depth = scr[:, 2].reshape(-1, 2)
        # one wholly behind the eye is nowhere near the pixel
        scr = np.where(scr[:, 2:] > 0, scr[:, :2], 1e9)
        segs = segs.reshape(-1, 2, 3)
        a, b = scr[0::2], scr[1::2]
        i = int(np.argmin(_point_segment_dist2(np.array([px, py]), a, b)))
        along = b[i] - a[i]
        size = float(along @ along)
        t = (0.0 if size < 1e-12 else float(np.clip(
            (np.array([px, py]) - a[i]) @ along / size, 0.0, 1.0)))
        t = float(_world_param(t, *depth[i], getattr(
            eye, "projection", "parallel") == "parallel"))
        return tuple(float(c) for c in segs[i, 0]
                     + t * (segs[i, 1] - segs[i, 0]))

    def pick_subobject(self, px: float, py: float, only: str | None = None,
                       kinds: tuple | None = None, with_locked: bool = False,
                       past=()):
        """(obj_id, "vertex"|"edge"|"face", index) under the pixel, or None.
        `only="face"` looks past points and edges to the face, and
        `only="edge"` past points to an edge, None where a face is nearer.
        `kinds` looks past objects of any other kind, such as a trim curve
        lying on the edge wanted, and `past` past these ids."""
        w, h = self.width(), self.height()
        eye = self._eye()
        eye, origin, direction = _pick_ray(eye, px, py, w, h)
        r = PICK_RADIUS_PX
        near_cursor = self._pick_near(
            px - r, py - r, px + r, py + r, w, h,
            None if kinds is None and not past else (
                lambda o: (kinds is None or o.kind in kinds)
                and o.id not in past),
            with_locked)
        point = (None if only in ("face", "edge")
                 else self._pick_point(near_cursor, px, py, w, h))
        if point is not None:
            return point
        # then edges (they are the smaller target)
        # Every segment under the cursor, gathered before anything is chosen:
        # which edge wins depends on how close the closest one came, and that
        # is not known until all the objects have been looked at.
        found = []
        for obj in ([] if only == "face" else near_cursor):
            mesh = obj.mesh
            if not len(mesh.local_edges):
                continue
            segs, sub = self._near_segments(mesh, px - r, py - r,
                                            px + r, py + r, w, h)
            if not len(segs):
                continue
            pts, kept = self._cut_segments(segs.reshape(-1, 3).astype(float),
                                           self._pick_clip(obj), eye)
            scr = eye.project(pts, w, h)
            a, b = scr[0::2], scr[1::2]
            d2 = _point_segment_dist2(np.array([px, py]), a[:, :2],
                                      b[:, :2])
            near = ((a[:, 2] > 0) & (b[:, 2] > 0) & kept
                    & (d2 <= PICK_RADIUS_PX ** 2))
            if not near.any():
                continue
            # Sorted by how close to the cursor, so the band below is a slice.
            order = np.flatnonzero(near)
            order = order[np.argsort(d2[order], kind="stable")]
            found.append((obj, mesh, sub, order, d2[order],
                          _depth_under(eye, px, py, a, b)))

        best_edge, best_edge_depth = None, np.inf
        if found:
            closest = math.sqrt(min(float(f[4][0]) for f in found))
            band = (closest + PICK_DEPTH_BAND_PX) ** 2
            for obj, mesh, sub, order, sorted_d2, depth in found:
                k = int(np.searchsorted(sorted_d2, band, side="right"))
                if not k:
                    continue
                within = order[:k]
                seg = int(within[np.argmin(depth[within])])
                if float(depth[seg]) >= best_edge_depth:
                    continue
                i = int(sub[seg]) if sub is not None else seg
                if len(mesh.edge_of_segment) > i:
                    best_edge_depth = float(depth[seg])
                    best_edge = (obj.id, "edge",
                                 int(mesh.edge_of_segment[i]))
        # Faces by nearest ray-triangle hit. A wireframe view draws none, so
        # there is nothing there to take the click, and nothing for an edge
        # to be hidden behind either.
        best_face = None
        best_t = np.inf
        if self._pick_mode() != "wireframe":
            for obj in near_cursor:         # same rect, already narrowed
                mesh = obj.mesh
                if not mesh.has_faces or not len(mesh.face_of_triangle):
                    continue
                tris, sub = self._near_triangles(mesh, px - r, py - r,
                                                 px + r, py + r, w, h)
                if not len(tris):
                    continue
                t = ray_triangle_hits(
                    origin, direction,
                    mesh.vertices[tris[:, 0]].astype(float),
                    mesh.vertices[tris[:, 1]].astype(float),
                    mesh.vertices[tris[:, 2]].astype(float))
                t = self._cut_hits(t, origin, direction,
                                   self._pick_clip(obj))
                i = int(np.argmin(t))
                if np.isfinite(t[i]) and t[i] < best_t:
                    best_t = t[i]
                    if sub is not None:
                        i = int(sub[i])      # back to the mesh's own numbering
                    best_face = (obj.id, "face",
                                 int(mesh.face_of_triangle[i]))
        # What cannot be picked can still be in the way: a locked object
        # in front hides the edge or face behind it as much as any other.
        hidden = self.snap_hider(self._pick_clip())

        def seen_at_depth(depth):
            if hidden is None:
                return True
            z0 = float(eye.project(np.asarray([origin], float), w, h)[0, 2])
            z1 = float(eye.project(np.asarray([origin + direction], float),
                                   w, h)[0, 2])
            if abs(z1 - z0) < 1e-12:
                return True
            return not hidden(origin + direction * ((depth - z0) / (z1 - z0)))

        if best_face is not None:
            hit = origin + direction * best_t
            face_depth = float(eye.project(np.asarray([hit], float),
                                           w, h)[0, 2])
            if hidden is not None and hidden(hit):
                best_face = None
        if best_edge is not None and not seen_at_depth(best_edge_depth):
            best_edge = None
        if best_edge is None:
            return None if only == "edge" else best_face
        if best_face is None:
            return best_edge
        # Both are under the cursor, so the nearer one wins. The two are
        # measured differently — the edge by how far in front of the camera
        # it projects, the face by how far along the ray it was struck — so
        # the hit point went through the same projection above.
        if best_edge_depth * EDGE_PICK_BIAS <= face_depth:
            return best_edge
        return None if only == "edge" else best_face

    # ---------------------------------------------------------------- events

    def begin_inline_text(self, obj_id, text, anchor, changed, finished):
        """Edit lettering in a multiline overlay beside its visible anchor."""
        from .text_editor import InlineTextEditor

        self.end_inline_text()
        editor = InlineTextEditor(self)
        editor.setObjectName("model_text_content")
        editor.setPlaceholderText("Type text…  Esc to finish")
        editor.setPlainText(text)
        editor.setStyleSheet(
            "QPlainTextEdit { background: rgba(27,28,32,238); color: #f2f2f2;"
            " border: 1px solid #dcbe7c; border-radius: 4px; padding: 7px; }"
        )
        editor.textChanged.connect(lambda: changed(editor.toPlainText()))
        editor.finished.connect(finished)
        self._inline_text_editor = editor
        self._inline_text_id = obj_id

        if self.space == "model":
            screen = self.camera.project(
                np.asarray([anchor], float), self.width(), self.height())[0]
        else:
            screen = self.layout_view.paper_to_screen(anchor[0], anchor[1])
        width, height = 320, 120
        x = max(8, min(int(screen[0]) + 12, self.width() - width - 8))
        y = max(8, min(int(screen[1]) - height - 12,
                       self.height() - height - 8))
        editor.setGeometry(x, y, width, height)
        editor.show()
        editor.raise_()
        editor.setFocus()
        return editor

    def set_inline_text(self, obj_id, text):
        editor = self._inline_text_editor
        if (editor is None or self._inline_text_id != obj_id
                or editor.toPlainText() == text):
            return
        editor.blockSignals(True)
        editor.setPlainText(text)
        editor.blockSignals(False)

    def set_inline_text_typography(self, obj_id, values):
        """Keep the direct editor visually matched to the selected text."""
        editor = self._inline_text_editor
        if editor is None or self._inline_text_id != obj_id:
            return
        from PySide6.QtGui import QFontDatabase
        font = QFontDatabase.font(values["font_family"],
                                  values["font_style"], 12)
        alignment = {
            "left": Qt.AlignmentFlag.AlignLeft,
            "center": Qt.AlignmentFlag.AlignHCenter,
            "right": Qt.AlignmentFlag.AlignRight,
        }[values["alignment"]]
        # Changing the document font or block format can emit textChanged.
        # That signal means the user edited content, so keep presentation-only
        # synchronization out of the content callback.
        editor.blockSignals(True)
        try:
            editor.setFont(font)
            editor.setAlignment(alignment)
        finally:
            editor.blockSignals(False)

    def end_inline_text(self):
        editor = self._inline_text_editor
        self._inline_text_editor = None
        self._inline_text_id = None
        if editor is not None:
            editor.hide()
            editor.deleteLater()

    def mouseDoubleClickEvent(self, ev):
        if (ev.button() == Qt.MouseButton.LeftButton
                and not ev.modifiers() and self._add_armed_point()):
            ev.accept()
            return
        if (not self.point_mode and ev.button() == Qt.MouseButton.LeftButton
                and self._double_click_gumball(ev)):
            ev.accept()
            return
        if (self.space != "model" and not self.point_mode
                and ev.button() == Qt.MouseButton.LeftButton):
            pos = ev.position()
            note = self.layout_view.double_click(pos.x(), pos.y())
            if note is not None:
                self.paperTextEditRequested.emit(note.id)
            self.update()
            return
        if (self.space == "model" and not self.point_mode
                and ev.button() == Qt.MouseButton.LeftButton):
            obj_id = self.pick_object(ev.position().x(), ev.position().y())
            obj = self.scene.get(obj_id) if obj_id else None
            if obj is not None:
                from ..core.text import TextShape
                if isinstance(obj.shape, TextShape):
                    self.textEditRequested.emit(obj.id)
                    ev.accept()
                    return
        super().mouseDoubleClickEvent(ev)

    def mousePressEvent(self, ev):
        if (ev.button() == Qt.MouseButton.LeftButton
                and self._inline_text_editor is not None):
            # A click back in the drawing commits direct text editing before
            # the same click selects or starts interacting with the model.
            self._inline_text_editor.finished.emit()
        # Whatever this click turns out to mean, it means it in the view you
        # asked for: two quick swipes are two quarter turns, not one and a
        # bit of whatever the animation had reached.
        self.land_flight()
        self._last_mouse = ev.position()
        self._add_point_armed = None
        alt = ev.modifiers() == Qt.KeyboardModifier.AltModifier
        if (ev.button() == Qt.MouseButton.LeftButton
                and (alt or not ev.modifiers())):
            found = self._add_point_at(ev.position().x(), ev.position().y())
            if found is not None:
                self._add_point_armed = (found,
                                         self.scene.get(found[0]).shape)
        self._show_add_point(None)
        if alt and self._add_armed_point():
            return
        if ev.button() == Qt.MouseButton.RightButton:
            self._rmb_press = ev.position()
        if ev.button() == Qt.MouseButton.MiddleButton:
            self._mmb_press = ev.position()
        if (ev.button() == self._nav_button() and self.space == "model"
                and ev.modifiers() & Qt.KeyboardModifier.AltModifier):
            # Alt and a swipe: the view waits where it is until you let go,
            # then turns to face the axis you swiped towards.
            self._swipe_press = ev.position()
        if ev.button() == Qt.MouseButton.LeftButton:
            pos = ev.position()
            # resolve a gumball armed for numeric entry before anything else
            if self.gumball.drag is not None and \
                    self.gumball.drag.get("armed"):
                if not self.gumball.commit_typed():
                    self.gumball.cancel_drag()
                self.update()
            if self._hand is not None and self.space == "model":
                self._hand_down = self._hand.grab(self, pos.x(), pos.y())
                return
            if self.point_mode:
                # On a sheet a click is a point on the paper, over a detail
                # too: only a detail you double-clicked into draws in the
                # model.
                # Ctrl stands an axis up from the CPlane rather than taking
                # the point: this click says where, the height comes after.
                if (ev.modifiers() & Qt.KeyboardModifier.ControlModifier
                        and self.space == "model"
                        and self._locked_axis() is None
                        and self.lock_elevation(pos.x(), pos.y())):
                    return
                pt = self.world_point_at(pos.x(), pos.y())
                if pt is not None:
                    self.pointPicked.emit(pt)
                return
            if self.space != "model":
                # Before anything the sheet does with a click: a handle
                # reaches past the frame it belongs to, and taking hold of one
                # there is not a click outside the detail.
                if self._take_gumball(pos, ev):
                    return
                if self.layout_view.click_outside_exits(pos.x(), pos.y()):
                    self.update()
                    return
                # Anything still inside an entered detail is a click on the
                # model seen through it, so it is taken the way a click in the
                # model window is: held until release, which is what tells a
                # pick from the start of a band.
                if self.layout_view._entered() is not None:
                    self._begin_hold(pos, ev.modifiers())
                    return
                mods = ev.modifiers()
                if self.layout_view.press(
                        pos.x(), pos.y(),
                        add=bool(mods & Qt.KeyboardModifier.ShiftModifier),
                        remove=bool(mods
                                    & Qt.KeyboardModifier.ControlModifier)):
                    self.layoutSelectionChanged.emit()
                    self.update()
                return
            # A control point is asked for before a gumball handle. Both can
            # be under the cursor at once — the handles reach a long way out
            # from an object's centre and land on its own points on the way —
            # and of the two the point is the far more particular thing to be
            # pointing at: a handle is 78 pixels of arrow to aim anywhere
            # along, a point is the 8 pixels it is drawn in.
            cv = self._cv_hit(pos.x(), pos.y())
            if cv is None:
                if self._take_gumball(pos, ev):
                    return
            else:
                obj_id, index, world = cv
                held = self._pick_control_point(obj_id, index, ev.modifiers())
                self.update()
                if not held:               # ctrl-clicked it off again
                    return
                fwd = (self.camera.target - self.camera.position)
                fwd = fwd / max(np.linalg.norm(fwd), 1e-12)
                self._cv_drag = (obj_id, index, np.asarray(world), fwd)
                self._cv_snap = (pos, *self.gumball.still_points(
                    {obj_id: [index]},
                    {obj_id: self.scene.get(obj_id).shape}, {obj_id}))
                self._active_snap = None
                self.cvEditBegan.emit()
                return
            self._begin_hold(pos, ev.modifiers())
            if ev.modifiers() & Qt.KeyboardModifier.AltModifier:
                # Alt is the same question asked out loud: show me what is
                # under here, now, without the holding still.
                self._hold_timer.stop()
                self._offer_the_stack()

    def leaveEvent(self, ev):
        self._hover_px = self._hover_world = None
        self._show_add_point(None)
        if self._part_hover is not None:
            self._set_part_hover(None)
        if getattr(self, "_cursor_shape", None) == "drawn":
            self.update()
        super().leaveEvent(ev)

    def mouseMoveEvent(self, ev):
        self._input_at = time.monotonic()
        self._hover_px = ev.position()
        if not ev.buttons():
            both = (Qt.KeyboardModifier.ControlModifier
                    | Qt.KeyboardModifier.ShiftModifier)
            self.hold_part_chord(ev.modifiers() & both == both)
            self._aim_soon()
        if getattr(self, "_cursor_shape", None) == "drawn":
            self.update()
        pos = ev.position()
        if self._last_mouse is None:
            self._last_mouse = pos
        dx = pos.x() - self._last_mouse.x()
        dy = pos.y() - self._last_mouse.y()
        if self.space != "model":
            if self._move_gumball(pos, ev):  # dragging or lighting a handle
                self._last_mouse = pos
                return
            if ev.buttons() & Qt.MouseButton.LeftButton \
                    and self._press_pos is not None:
                self._track_band(pos)        # sweeping the model in a detail
                self._last_mouse = pos
                return
            if ev.buttons() & Qt.MouseButton.LeftButton \
                    and self.layout_view.drag_selected(pos.x(), pos.y()):
                self._last_mouse = pos
                self.update()
                return
            if ev.buttons() & self._nav_button():
                orbit = not (ev.modifiers()
                             & Qt.KeyboardModifier.ShiftModifier)
                self.layout_view.drag(dx, dy, orbit)
                self.update()
            elif self.point_mode:
                pt = self.world_point_at(pos.x(), pos.y())
                self._hover_world = pt
                if pt is not None:
                    self.mouseWorldMoved.emit(pt)
            self._last_mouse = pos
            return
        if ev.buttons() & self._nav_button():
            if self._swipe_press is not None:
                # Mid-swipe: the view holds still until the button comes up,
                # rather than orbiting away and then jumping to an axis.
                self._last_mouse = pos
                return
            shift = bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            ctrl = bool(ev.modifiers()
                        & Qt.KeyboardModifier.ControlModifier)
            action = drag_action(self.camera.projection, shift, ctrl)
            if action == "pan":
                self.camera.pan(dx, dy, self.height())
            elif action == "zoom":
                # The same speed the wheel zooms at, so the two agree.
                self.camera.zoom_drag(dy * self._mouse_speed("zoom_speed"))
            else:
                speed = self._mouse_speed("orbit_speed")
                self.camera.orbit(dx * speed, dy * speed)
            self.update()
        elif self._hand is not None:
            if self._hand_down:
                self._hand.drag(self, pos.x(), pos.y())
        elif self._move_gumball(pos, ev):
            pass
        elif self._cv_drag is not None:
            obj_id, index, plane_pt, normal = self._cv_drag
            origin, direction = self.camera.ray_through(
                pos.x(), pos.y(), self.width(), self.height())
            hit = self._cv_drag_snap(pos)
            if hit is None:
                hit = ray_plane(origin, direction, plane_pt, normal)
            if hit is not None:
                from ..core import geometry as _g
                obj = self.scene.get(obj_id)
                if obj is not None:
                    try:
                        if obj.kind == "surface":
                            new_shape = _g.move_surface_control_point(
                                obj.shape, index, tuple(hit))
                        else:
                            new_shape = _g.move_control_point(
                                obj.shape, index, tuple(hit))
                            _g.refuse_collapse(obj.shape, new_shape)
                        self.scene.replace_shape(obj_id, new_shape)
                        self._cv_drag = (obj_id, index, plane_pt, normal)
                        self._cv_refused = None
                    except _g.GeometryError as exc:
                        self._cv_refused = str(exc)
            self._update_draw_readout()
            self.update()
        elif (self._press_pos is not None
                and ev.buttons() & Qt.MouseButton.LeftButton):
            self._track_band(pos)
        elif self.point_mode:
            pt = self.world_point_at(pos.x(), pos.y())
            self._hover_world = pt
            if pt is not None:
                self.mouseWorldMoved.emit(pt)
                self._show_lock_readout(pt)
        self._last_mouse = pos
        alt = ev.modifiers() == Qt.KeyboardModifier.AltModifier
        self._show_add_point(
            self._add_point_at(pos.x(), pos.y())
            if not ev.buttons() and (alt or not ev.modifiers()) else None)

    def _cv_drag_snap(self, pos):
        """Where the dragged control point snaps to, or None. Not until the
        mouse has really moved, so a shaky click leaves the point alone."""
        press, extra, shown = self._cv_snap
        if press is not None:
            if ((pos - press).manhattanLength()
                    < QApplication.startDragDistance()):
                return None
            self._cv_snap = (None, extra, shown)
        ids = {self._cv_drag[0]} | self._unseen(self.cut_key)
        clip = self._clip_vectors(self.cut_key)
        self._active_snap = self.snaps.find(
            self.camera, pos.x(), pos.y(), self.width(), self.height(),
            clip=clip, exclude_ids=ids, extra_points=extra,
            hidden=self.snap_hider(clip, exclude_ids=ids), shown_points=shown)
        return self._active_snap and self._active_snap[0]

    def _show_lock_readout(self, pt):
        """How far up the held axis the cursor has got, when nothing else says.

        A command drawing a rubber band is already measuring the leg that
        matters, and the elevator must not talk over it. But the first point
        of a command has no leg to measure, and that is exactly where the
        elevator is used.
        """
        if len(self._preview_data):
            return
        held = self._locked_axis()
        if held is None:
            if self._draw_span is None:
                return
            self._draw_span = None
        else:
            self._draw_span = (np.asarray(held[0], float),
                               np.asarray(pt, float))
        self._update_draw_readout()

    def _take_gumball(self, pos, ev) -> bool:
        """Whether this press took hold of a gumball handle.

        The same on a sheet as in the model window: inside a detail the
        handles are drawn on the same objects, through the same eye, so a
        press on one means what it means anywhere else.
        """
        gb = self._live_gumball()
        if getattr(gb, "relocating", False):
            gb.finish_relocate(pos.x(), pos.y())
            self.update()
            return True
        handle = gb.hit_test(pos.x(), pos.y())
        if handle is None:
            return False
        if not gb.begin_drag(handle, pos.x(), pos.y(), ev.modifiers()):
            return False
        self._gumball_press = pos
        self.update()
        return True

    def _double_click_gumball(self, ev) -> bool:
        """A double-click on the pivot relocates the gumball, with Ctrl it
        resets it. The first click of a Ctrl double-click has already
        started relocating, which the reset takes back."""
        gb = self._live_gumball()
        if not hasattr(gb, "start_relocate"):
            return False
        pos = ev.position()
        ctrl = bool(ev.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if ctrl and gb.relocating:
            gb.cancel_relocate()
            gb.reset_pivot()
            self.update()
            return True
        if gb.relocating or gb.hit_test(pos.x(), pos.y()) != ("center", 0):
            return False
        if gb.drag is not None:
            gb.cancel_drag()
        if ctrl:
            gb.reset_pivot()
        else:
            gb.start_relocate()
        self.update()
        return True

    def _move_gumball(self, pos, ev) -> bool:
        """Whether the mouse move was the gumball's: a drag, a hover, or a
        relocated pivot following the cursor."""
        gb = self._live_gumball()
        if getattr(gb, "relocating", False):
            gb.relocate_to(pos.x(), pos.y())
            self.update()
            return True
        if gb.drag is not None \
                and ev.buttons() & Qt.MouseButton.LeftButton:
            label = gb.drag_to(pos.x(), pos.y(), ev.modifiers())
            if label:
                from PySide6.QtWidgets import QMainWindow
                win = self.window()
                if isinstance(win, QMainWindow):
                    win.statusBar().showMessage(label)
            self.update()
            return True
        if not ev.buttons() and not self.point_mode:
            if gb.update_hover(pos.x(), pos.y()):
                self.update()
            # Only a cursor actually on a handle is the gumball's: a sheet has
            # its own things to light up under one that is not.
            return gb.hover is not None
        return False

    def _track_band(self, pos):
        """Grow the selection band, once the press has moved far enough to be
        a sweep rather than a click."""
        if (abs(pos.x() - self._press_pos.x()) > 4
                or abs(pos.y() - self._press_pos.y()) > 4):
            self._hold_timer.stop()       # moving is not holding still
            self._box_active = True
            self._box_end = pos
            self.update()

    # ------------------------------------------- choosing between overlaps

    def _begin_hold(self, pos, mods):
        """Remember a left press, and start counting how long it sits there.

        Held still long enough and the objects under it are offered as a
        list instead of picked. Everything about letting go early is what
        it always was: a pick, or the start of a selection band.
        """
        self._press_pos = pos
        self._box_active = False
        self._hold_mods = mods
        if not self.point_mode:
            self._hold_timer.start()

    def _offer_the_stack(self, ids=None, pos=None, mods=None) -> bool:
        """Open the object chooser, if there is anything to choose between.
        True if it opened.

        One object under the cursor is not a choice, so nothing happens and
        the release picks it the way it always did. That is what keeps a
        slow, deliberate click on a single object identical to a quick one.

        The hold and Alt ask it about everything under the cursor. A plain
        click asks it about what is in the same place, and hands that list
        in rather than letting this one read the ray again.
        """
        if pos is None:
            pos, mods = self._press_pos, self._hold_mods
        if pos is None or self._box_active or self.point_mode:
            return False
        if self._part_at(pos) is not None:
            return False              # a list of objects names no face
        if ids is None:
            ids = self.pick_objects(pos.x(), pos.y())
        if self.object_filter is not None:
            # only what the running command can take
            ids = [i for i in ids if self.object_filter(i)]
        if len(ids) < 2:
            return False
        from .object_chooser import ObjectChooser, chooser_rows
        rows = chooser_rows(self.scene, ids)
        if len(rows) < 2:
            return False
        self._press_pos = None        # the release must not pick as well
        menu = ObjectChooser(rows, self)
        self._chooser = menu
        menu.rowHovered.connect(self.set_choice_hover)
        # a row chosen from the list is not a place on the object
        menu.objectChosen.connect(
            lambda obj_id: (setattr(self, "last_click_px", None),
                            self.objectClicked.emit(obj_id, mods)))
        menu.deletable = True
        menu.deleteRequested.connect(self.deleteChosen.emit)
        menu.aboutToHide.connect(self._chooser_closed)
        # Down and to the right of the cursor, so that letting the button up
        # without moving lands in the gap rather than on the first row.
        menu.popup(self.mapToGlobal(pos.toPoint()) + QPoint(13, 11))
        return True

    def _points_with(self, hit) -> list:
        """Every point in sight drawn where `hit` is, within STACK_PX on
        the screen, one per object, `hit` first: points that only a list
        can tell apart. On the screen, not in the model: two ends a few
        millimetres apart are one place to the eye, and a model distance
        cannot know how far the view is zoomed.

        Edges seen end on are drawn there too, as nothing but a point: a
        vertical edge in Top. They are offered with the points, since a
        click cannot tell them apart. An edge `hit` that is not seen end
        on stands alone."""
        oid, kind, index = hit
        w, h = self.width(), self.height()
        eye = lifted(self._eye())
        r = STACK_PX
        if kind == "vertex":
            at = self.held_points(self.scene.get(oid))[index]
            sx, sy, _ = eye.project(np.asarray([at], float), w, h)[0]
        else:
            spot = self._end_on_spot(self.scene.get(oid), index, eye, w, h)
            if spot is None:
                return [hit]
            sx, sy = spot
        hidden = self.snap_hider(self._pick_clip())
        out = [hit]
        edges = self._edges_end_on(sx, sy, eye, w, h, hidden)
        out += [e for e in edges if e != hit]
        if kind != "vertex":
            return out
        for obj in self._pick_near(
                sx - r, sy - r, sx + r, sy + r, w, h,
                lambda o: o.id != oid and o.kind in PICKED_POINT_KINDS):
            pts = self.held_points(obj)
            if not len(pts):
                continue
            scr = eye.project(pts, w, h)
            d2 = (scr[:, 0] - sx) ** 2 + (scr[:, 1] - sy) ** 2
            d2[scr[:, 2] <= 0] = np.inf
            i = int(np.argmin(d2))
            if d2[i] <= r * r and (hidden is None or not hidden(pts[i])):
                out.append((obj.id, "vertex", i))
        return out

    def _end_on_spot(self, obj, edge, eye, w, h):
        """Where on screen an edge seen end on is, or None if it shows any
        length (more than STACK_PX)."""
        if obj is None:
            return None
        mesh = obj.mesh
        pts = mesh.to_world(
            mesh.local_edges[mesh.edge_of_segment == edge].reshape(-1, 3))
        if not len(pts):
            return None
        scr = eye.project(np.asarray(pts, float), w, h)
        if (scr[:, 2] <= 0).any():
            return None
        lo, hi = scr[:, :2].min(axis=0), scr[:, :2].max(axis=0)
        if ((hi - lo) > STACK_PX).any():
            return None
        return tuple((lo + hi) / 2)

    def _end_on_point(self, entry):
        """The end of an edge seen end on nearest the eye: where it is drawn."""
        obj = self.scene.get(entry[0])
        if obj is None:
            return None
        mesh = obj.mesh
        pts = mesh.to_world(
            mesh.local_edges[mesh.edge_of_segment == entry[2]].reshape(-1, 3))
        if not len(pts):
            return None
        depth = lifted(self._eye()).project(
            np.asarray(pts, float), self.width(), self.height())[:, 2]
        return pts[int(np.argmin(depth))]

    def _edges_end_on(self, sx, sy, eye, w, h, hidden) -> list:
        """The edges in sight drawn as a point at (sx, sy): seen end on."""
        r = STACK_PX
        allows = self.selection.filter_allows
        out = []
        for obj in self._pick_near(sx - r, sy - r, sx + r, sy + r, w, h,
                                   lambda o: allows(o.kind)):
            mesh = obj.mesh
            if not len(mesh.edge_of_segment) or not len(mesh.local_edges):
                continue
            pointless = _pointless_edges(mesh)
            segs, sub = self._near_segments(mesh, sx - r, sy - r, sx + r,
                                            sy + r, w, h)
            owner = (mesh.edge_of_segment if sub is None
                     else mesh.edge_of_segment[sub])
            scr = eye.project(segs.reshape(-1, 3).astype(float), w,
                              h).reshape(-1, 2, 3)
            near = (((scr[:, :, 0] - sx) ** 2 + (scr[:, :, 1] - sy) ** 2
                     <= r * r) & (scr[:, :, 2] > 0)).all(axis=1)
            for edge in np.unique(owner[near]):
                edge = int(edge)
                if (pointless[edge]
                        or self._end_on_spot(obj, edge, eye, w, h) is None):
                    continue
                pts = segs.reshape(-1, 3)[np.repeat(owner == edge, 2)]
                nearest = pts[int(np.argmin(eye.project(
                    np.asarray(pts, float), w, h)[:, 2]))]
                if hidden is None or not hidden(nearest):
                    out.append((obj.id, "edge", edge))
        return out

    def _offer_the_points(self, stacked, pos):
        """Points of several objects in one place, or a point and an edge
        seen end on: which one? Pointing at a row lights its point, its
        object or its edge, so you can see what it is."""
        from .object_chooser import (ChoiceRow, ObjectChooser, kind_label,
                                     layer_name)
        rows, by_key = [], {}
        several = len({entry[0] for entry in stacked}) > 1
        for entry in stacked:
            obj = self.scene.get(entry[0])
            whose = kind_label(obj.kind, obj.shape).lower()
            if several and obj.name:
                whose = obj.name
            name = f"{_part_name(obj, entry[1])} of {whose}"
            if entry[1] == "edge":
                # edges one above the other look alike from above
                length = _edge_length(obj.mesh, entry[2])
                name += f", {self.scene.format_length(length)}"
            key = (obj.id if entry[1] == "vertex"
                   else f"{obj.id}/{entry[1]}/{entry[2]}")
            rows.append(ChoiceRow(obj_id=key, name=name,
                                  kind=layer_name(self.scene, obj),
                                  color=self.scene.color_of(obj)))
            by_key[key] = entry
        self._press_pos = None
        menu = ObjectChooser(rows, self)
        self._chooser = menu

        def hover(key):
            entry = by_key.get(key)
            if entry is None:
                self._hover_point = None
            elif entry[1] == "vertex":
                self._hover_point = self._point_at_entry(entry)
            else:
                self._hover_point = self._end_on_point(entry)
            self._choice_part = None
            self._set_part_hover(None)
            # whose it is, when the list is of several objects
            self.set_choice_hover(entry[0] if entry and several else None)
            self.update()

        menu.rowHovered.connect(hover)

        def take(key):
            self.selection.toggle_subobject(*by_key[key])
            self.update()

        menu.objectChosen.connect(take)
        menu.deletable = True
        menu.deleteRequested.connect(
            lambda key: self.deletePartChosen.emit(by_key[key]))
        menu.aboutToHide.connect(self._chooser_closed)
        menu.popup(self.mapToGlobal(pos.toPoint()) + QPoint(13, 11))

    def _part_or_whole(self, hit, pos) -> bool:
        """For a part of an object in a group, take the object or offer the
        choice; False to hold the part as before.

        A click on a member of a group otherwise takes the whole group, so
        Ctrl+Shift is the way to one of its objects as well as to a part of
        one. Where the part is the whole object, the one segment of a curve
        or the one face of a surface, there is nothing to choose and the
        object is taken; otherwise a list asks which was meant.
        """
        obj_id, kind, index = hit
        obj = self.scene.get(obj_id)
        if obj is None or not obj.group_id:
            return False
        if kind != "vertex" and _is_its_only_part(obj, kind):
            self.selection.toggle(obj_id)
            self.update()
            return True
        from .object_chooser import ChoiceRow, ObjectChooser, kind_label
        color = self.scene.color_of(obj)
        whole = kind_label(obj.kind, obj.shape).lower()
        rows = [ChoiceRow(obj_id="part", name=_part_name(obj, kind),
                          kind=obj.name, color=color),
                ChoiceRow(obj_id="whole", name=f"Whole {whole}",
                          kind=obj.name, color=color)]
        self._press_pos = None
        menu = ObjectChooser(rows, self)
        self._chooser = menu
        def hover(which):
            self._hover_point = (self._point_at_entry(hit)
                                 if which == "part" and kind == "vertex"
                                 else None)
            self._choice_part = (hit if which == "part" and kind != "vertex"
                                 else None)
            self._set_part_hover(None)
            self.set_choice_hover(obj_id if which == "whole" else None)
            self.update()

        menu.rowHovered.connect(hover)

        def take(which):
            if which == "whole":
                self.selection.toggle(obj_id)
            else:
                self.selection.toggle_subobject(*hit)
            self.update()

        menu.objectChosen.connect(take)
        menu.deletable = True
        menu.deleteRequested.connect(
            lambda which: self.deletePartChosen.emit(
                obj_id if which == "whole" else hit))
        menu.aboutToHide.connect(self._chooser_closed)
        menu.popup(self.mapToGlobal(pos.toPoint()) + QPoint(13, 11))
        return True

    def _choices_in_the_same_place(self, hits) -> list[str]:
        """The ids a plain click has to ask about, or an empty list.

        Objects in the same place that all come to the same selection are
        not a choice: a group answers for its members, so both rows would
        do the same thing and the click may as well do it.
        """
        together = ids_in_the_same_place(hits)
        if (len(together) < 2 and len(hits) > 1 and self._looks_along_z()
                and not self._curve_on_a_face(hits)):
            # Seen straight from above, height is not on the screen: what
            # lies over or under it is in the same place as far as the
            # click can tell.
            together = [obj_id for _depth, obj_id in hits]
        if len(together) < 2:
            return []
        # a click on any member takes its whole outermost group
        objects = self.scene.objects
        answers = {outer_group(objects[i].group_id)
                   if i in objects and objects[i].group_id else (i,)
                   for i in together}
        return together if len(answers) > 1 else []

    def _looks_along_z(self) -> bool:
        """A parallel view straight down or up the Z axis: Top or Bottom."""
        eye = self._eye()
        if getattr(eye, "projection", None) != "parallel":
            return False
        elevation = getattr(eye, "elevation", None)
        return elevation is not None and abs(math.sin(elevation)) > 1 - 1e-6

    def _curve_on_a_face(self, hits) -> bool:
        """The nearest hit is a curve lying on the face behind it, which
        the pick put in front on purpose (see ids_in_the_same_place)."""
        (near, near_id), (far, _far_id) = hits[0], hits[1]
        obj = self.scene.get(near_id)
        if obj is None or obj.mesh.has_faces:
            return False
        return abs(far - near / 0.999) <= same_place_tolerance(far)

    def _point_at_entry(self, entry):
        """Where a held-point entry (obj_id, "vertex", index) is, or None."""
        obj = self.scene.get(entry[0])
        if obj is None:
            return None
        pts = self.held_points(obj)
        return pts[entry[2]] if 0 <= entry[2] < len(pts) else None

    def _chooser_closed(self):
        self._hover_point = None
        self._choice_part = None
        self._set_part_hover(None)
        self._chooser = None
        self.set_choice_hover(None)

    def _fire_chord(self, ev) -> bool:
        """Run the command bound to this button-and-modifiers, if any.

        Asked on release rather than on press, because these are the same
        buttons that orbit and pan: acting the moment the button went down
        would mean holding the modifiers cost you the drag. Nothing is
        bound out of the box, so this changes nothing until someone asks
        for it.
        """
        chords = (self.config.get("mouse", "chords", default={}) or {}
                  if self.config else {})
        if not chords:
            return False
        button = {Qt.MouseButton.MiddleButton: "middle",
                  Qt.MouseButton.RightButton: "right"}.get(ev.button())
        if button is None:
            return False
        mods = ev.modifiers()
        command = _cfg.chord_command(chords, _cfg.chord_key(
            button,
            ctrl=bool(mods & Qt.KeyboardModifier.ControlModifier),
            shift=bool(mods & Qt.KeyboardModifier.ShiftModifier),
            alt=bool(mods & Qt.KeyboardModifier.AltModifier)))
        if not command:
            return False
        self.chordActivated.emit(command)
        return True

    def mouseReleaseEvent(self, ev):
        self._hold_timer.stop()
        self._aim_soon()            # the view may have turned under the cursor
        if self._finish_swipe(ev):
            return
        if ev.button() == Qt.MouseButton.RightButton:
            press = getattr(self, "_rmb_press", None)
            self._rmb_press = None
            pos = ev.position()
            if press is not None and \
                    (pos - press).manhattanLength() <= 4:
                # a click, not an orbit/pan drag
                menu = getattr(self._live_gumball(), "context_menu", None)
                if menu is not None and menu(pos.x(), pos.y()):
                    return
                if self._fire_chord(ev):
                    return
                self.enterShortcut.emit()      # Rhino-style Enter
                return
        if ev.button() == Qt.MouseButton.MiddleButton:
            press = getattr(self, "_mmb_press", None)
            self._mmb_press = None
            if press is not None and \
                    (ev.position() - press).manhattanLength() <= 4:
                # a click, not an orbit drag
                if self._fire_chord(ev):
                    return
                self.popupRequested.emit()     # recent commands
                return
        if ev.button() != Qt.MouseButton.LeftButton:
            if (ev.button() == self._nav_button()
                    and self.display_mode == "technical"):
                self.update()      # navigation ended: recompute HLR view
            return
        if self.space != "model":
            if self._live_gumball().drag is not None:
                self._release_gumball(ev)   # let go of a handle on the sheet
                return
            if self._press_pos is not None or self._box_active:
                self._finish_pick(ev)      # the press was inside a detail
                self.update()
                return
            self.layout_view.release_drag()
            self.layoutSelectionChanged.emit()
            self.update()
            return
        if self._hand is not None:
            if self._hand_down:
                self._hand_down = False
                self._hand_text = None
                self._hand.drop()
                self.update()
            return
        if self.gumball.drag is not None:
            self._release_gumball(ev)
            return
        if self._cv_drag is not None:
            self._cv_drag = self._cv_snap = self._active_snap = None
            if self._cv_refused:
                self.gumball._echo(self._cv_refused + ".")
                self._cv_refused = None
            self._update_draw_readout()
            self.update()
            return
        self._finish_pick(ev)

    def _finish_swipe(self, ev) -> bool:
        """Let go of an Alt swipe: turn to face the axis, or leave it be.

        In a pane that is already parallel this is the named view entire, the
        same one the View menu sets, construction plane and label with it. In
        a perspective pane only the camera turns: you get Top with perspective
        still on, and an ordinary drag orbits straight back out of it, which
        is the whole reason to swipe rather than pick a view.

        A drag too short to count is handed back to whatever the button
        already meant, so an Alt middle click still opens the popup.
        """
        press = self._swipe_press
        if press is None or ev.button() != self._nav_button():
            # Some other button let go mid-swipe. The swipe is still on.
            return False
        self._swipe_press = None
        pos = ev.position()
        name = axis_view_after_swipe(self.camera.azimuth,
                                     self.camera.elevation,
                                     pos.x() - press.x(), pos.y() - press.y())
        if name is None:
            return False
        self._rmb_press = self._mmb_press = None
        # Parallel already, so arriving means becoming that named view.
        # Perspective stays perspective: only the angles are going anywhere.
        self.fly_to(STANDARD_VIEWS[name],
                    name if self.camera.projection == "parallel" else None)
        return True

    # -- turning to a view over time ------------------------------------------

    @property
    def flying(self) -> bool:
        """Mid-turn. Whatever reads the camera next may want to land it."""
        return self._flight is not None

    @property
    def flight_started_at(self) -> float | None:
        return self._flight[3] if self._flight else None

    def _flight_secs(self) -> float:
        ms = (float(self.config.get("display", "view_transition_ms",
                                    default=VIEW_FLIGHT_MS))
              if self.config else VIEW_FLIGHT_MS)
        return max(0.0, ms) / 1000.0

    def fly_to(self, pose, name: str | None = None):
        """Turn to a pose over the transition time, easing into it.

        Front and Back look the same on a symmetric model, so a cut says
        nothing about which way you went. The motion is what tells you.

        `name` also makes the pane that named view on arrival, plane, label
        and projection, which is what a view by name means. Without it only
        the camera moves. Either way `set_view` stays instant, because the
        RPC bridge and the scripts read the camera the moment they set it.
        """
        if self.camera.locked or self.camera.position_locked:
            return
        if self._flight_secs() <= 0.0:
            self._land_at(pose, name)
            return
        if name is not None:
            # Take the projection now rather than on arrival. The ease is
            # quickest at the start and still at the end, so a perspective
            # pane asked for Top stops foreshortening while everything is
            # already moving, instead of popping once it has settled.
            self.camera.projection = projection_for(name)
        self._flight = ((self.camera.azimuth, self.camera.elevation),
                        (float(pose[0]), float(pose[1])), name,
                        time.monotonic(), self._flight_secs())
        self._flight_tick.start(16)
        self.update()

    def advance_flight(self, now: float | None = None):
        """One frame of the turn. `now` is for tests; the timer has a clock."""
        if self._flight is None:
            return
        start, end, name, t0, secs = self._flight
        elapsed = (time.monotonic() if now is None else now) - t0
        t = elapsed / secs if secs > 0 else 1.0
        if t >= 1.0:
            self._land_at(end, name)
            return
        # By the clock rather than by the frame: a heavy scene drops frames
        # and still finishes in the same fifth of a second, where counting
        # frames would turn it into a slideshow.
        self.camera.azimuth, self.camera.elevation = pose_between(
            start, end, eased(t))
        self.update()

    def go_to_view(self, name: str) -> str | None:
        """A named view, turned to. `set_view` is the same view, arrived at.

        On a sheet the camera turned is a detail's, as with zooming, and what
        happened comes back to be said: the model camera is out of sight
        there, so turning it looked like nothing at all (#131).
        """
        lv = self._zooms_the_sheet()
        if lv is not None:
            return lv.go_to_view(name)
        self.fly_to(STANDARD_VIEWS[name], name)
        return None

    def land_flight(self):
        """Get there now, so the next thing you do happens in that view."""
        if self._flight is not None:
            _, end, name, _, _ = self._flight
            self._land_at(end, name)

    def _land_at(self, pose, name: str | None):
        self._flight = None
        self._flight_tick.stop()
        if name is not None:
            self.set_view(name)
        else:
            self.camera.azimuth, self.camera.elevation = pose
            self.update()

    def _release_gumball(self, ev):
        """Letting go of a handle: end the drag, or keep it live to type in.

        A value typed while the button was held is applied on letting go. A
        click that never moved is someone asking to type an exact value, so
        the handle stays armed and Enter commits it.
        """
        press = getattr(self, "_gumball_press", None)
        moved = (press is not None
                 and (ev.position() - press).manhattanLength() > 4)
        gb = self._live_gumball()
        d = gb.drag
        if d["typed"] and gb.commit_typed():
            pass
        elif d["typed"] or (not moved and gb.accepts_typing()):
            gb.arm()
        else:
            gb.end_drag()
        self.update()

    def _finish_pick(self, ev):
        """What a left release does to the selection, band or single click.

        The same on a sheet as in the model window, because inside a detail it
        is the same objects being picked through the same kind of projection.
        """
        if self._box_active and self._press_pos is not None:
            x0, y0 = self._press_pos.x(), self._press_pos.y()
            x1, y1 = self._box_end.x(), self._box_end.y()
            crossing = x1 < x0            # drag right-to-left = crossing
            # The keys a band was started with say what it is for: letting
            # go of Ctrl+Shift a moment before the button is not changing
            # your mind, and read off the release it turned a sweep for
            # faces into one for the whole solid (#43). Keys first pressed
            # partway through the sweep still count.
            mods = self._hold_mods or ev.modifiers()
            ids = self._band_pick(x0, y0, x1, y1, crossing, mods)
            self.last_band = ((min(x0, x1), min(y0, y1),
                               max(x0, x1), max(y0, y1)), crossing)
            self._box_active = False
            self._press_pos = None
            self._box_end = None
            if ids is not None:
                self.boxSelected.emit(ids, mods)
            self.update()
            return
        if self._press_pos is not None:
            pos = ev.position()
            self._press_pos = None
            if self.point_mode:
                return
            mods = ev.modifiers()
            if (mods & Qt.KeyboardModifier.ControlModifier
                    and mods & Qt.KeyboardModifier.ShiftModifier):
                if self.member_pick is not None:
                    hits = self.pick_objects(pos.x(), pos.y())
                    if hits and self.member_pick(hits[0]):
                        return
                hit = self.pick_subobject(pos.x(), pos.y())
                if hit is not None and hit[1] in ("vertex", "edge"):
                    stacked = self._points_with(hit)
                    if len(stacked) > 1:
                        self._offer_the_points(stacked, pos)
                        return
                if hit is not None and not self._part_or_whole(hit, pos):
                    self.selection.toggle_subobject(*hit)
                    self.update()
                return
            part = self._part_at(pos)
            if part is not None:
                # the one that is lit, whatever else lies under it
                self.last_click_px = (pos.x(), pos.y())
                self.objectClicked.emit(part[0], mods)
                return
            hits = self.pick_hits(pos.x(), pos.y())
            together = self._choices_in_the_same_place(hits)
            if together:
                # Nothing a camera angle can separate, so the click cannot
                # mean one of them rather than the other: ask, the way Alt
                # and the hold do, without having to know about either.
                if self._offer_the_stack(together, pos, mods):
                    return
            self.last_click_px = (pos.x(), pos.y())
            behind = self._behind_the_selection(hits, mods)
            if len(behind) > 1 and self._offer_the_stack(behind, pos, mods):
                return
            if behind:
                self.objectClicked.emit(behind[0], mods)
            elif hits:
                self.objectClicked.emit(hits[0][1], mods)
            else:
                self.emptyClicked.emit(ev.modifiers())

    def _behind_the_selection(self, hits, mods) -> list[str]:
        """What Shift on a selected object reaches for, nearest first.

        Shift only ever adds, so a Shift click on something already selected
        goes through it to the objects behind that are not. Empty for any
        other click: that one takes the front hit.
        """
        held = set(self.selection.ids)
        if (not hits or hits[0][1] not in held
                or not mods & Qt.KeyboardModifier.ShiftModifier
                or mods & Qt.KeyboardModifier.ControlModifier):
            return []
        return [obj_id for _depth, obj_id in hits if obj_id not in held]

    def _box_pick(self, x0, y0, x1, y1, crossing: bool) -> list[str]:
        rect = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        w, h = self.width(), self.height()
        eye = lifted(self._eye())
        picked = []
        faces_shown = self._pick_mode() != "wireframe"
        from ..core.snaps import in_sight
        allows = self.selection.filter_allows
        objects, lows, highs = self._pick_pool()
        near = np.flatnonzero(~self._reject_extents(lows, highs, *rect, w, h))
        whole = self._extents_inside(lows[near], highs[near], rect, w, h)
        for i, boxed in zip(near, whole):
            obj = objects[i]
            if not allows(obj.kind):
                continue
            mesh = obj.mesh
            cut = self._pick_clip(obj)
            # A box wholly inside holds all of the object, which answers
            # both kinds of band without looking at a single segment: a
            # band over a floor plan holds thousands of such lines.
            if boxed and not cut and (
                    len(mesh.local_edges) or len(mesh.local_points)
                    or (len(mesh.triangles)
                        and (faces_shown or not crossing))):
                picked.append(obj.id)
                continue
            if crossing and (len(mesh.local_edges) or len(mesh.triangles)):
                if self._band_touches(mesh, rect, eye, w, h, faces_shown,
                                      cut):
                    picked.append(obj.id)
                continue
            if len(mesh.local_edges):
                pts, kept = self._cut_segments(
                    mesh.edge_segments.reshape(-1, 3).astype(float), cut,
                    eye)
                pts = pts.reshape(-1, 2, 3)[kept].reshape(-1, 3)
            elif len(mesh.points):
                # A point has no edge to cross and no triangle to fall
                # inside. All of it is where it is, which answers both
                # kinds of box at once.
                pts = mesh.points
            elif mesh.is_cloud:
                pts = self._cloud_pick_points(mesh)
            elif len(mesh.vertices):
                pts = mesh.vertices
            else:
                continue
            if cut and not len(mesh.local_edges):
                pts = pts[in_sight(pts, cut)]
            if not len(pts):
                continue
            scr = eye.project(pts.astype(float), w, h)
            valid = scr[:, 2] > 0
            if not valid.any():
                continue
            inside = ((scr[:, 0] >= rect[0]) & (scr[:, 0] <= rect[2])
                      & (scr[:, 1] >= rect[1]) & (scr[:, 1] <= rect[3])
                      & valid)
            if crossing:
                if inside.any():
                    picked.append(obj.id)
            else:
                if valid.all() and inside.all():
                    picked.append(obj.id)
        for plane, a, b, _look in (self._section_lines()
                                   if allows("surface") else ()):
            scr = eye.project(a + np.linspace(0, 1, 201)[:, None] * (b - a),
                              w, h)
            inside = ((scr[:, 0] >= rect[0]) & (scr[:, 0] <= rect[2])
                      & (scr[:, 1] >= rect[1]) & (scr[:, 1] <= rect[3])
                      & (scr[:, 2] > 0))
            if plane.id not in picked and self.scene.is_selectable(plane.id) \
                    and (inside.any() if crossing else inside.all()):
                picked.append(plane.id)
        return picked

    def band_touches_shape(self, shape, rect) -> bool:
        """Whether a crossing band over `rect` touches a shape that is not
        in the scene, such as a piece a cut has only just made."""
        from ..core.tessellate import tessellate
        try:
            mesh = tessellate(shape)
        except Exception:                                   # noqa: BLE001
            return False
        return self._band_touches(mesh, rect, lifted(self._eye()),
                                  self.width(), self.height(), True)

    def _band_touches(self, mesh, rect, eye, w, h, faces_shown,
                      clip=()) -> bool:
        """Whether a crossing band touches the object anywhere.

        Its ends inside are not enough: a long line passes through a small
        band with neither end in it, and a band dropped onto the middle of
        a shaded surface has no edge inside at all.
        """
        if len(mesh.local_edges):
            segs, _ = self._near_segments(mesh, *rect, w, h)
            if len(segs):
                pts, kept = self._cut_segments(
                    segs.reshape(-1, 3).astype(float), clip, eye)
                scr = eye.project(pts, w, h).reshape(-1, 2, 3)
                ok = (scr[:, :, 2] > 0).all(axis=1) & kept
                if (ok & _segments_touch_rect(scr[:, 0, :2], scr[:, 1, :2],
                                              rect)).any():
                    return True
        if not (faces_shown and len(mesh.triangles)):
            return False
        tris, sub = self._near_triangles(mesh, *rect, w, h)
        if not len(tris):
            return False
        vid, inv = np.unique(tris, return_inverse=True)
        corners = mesh.vertices[vid].astype(float)
        scr = eye.project(corners, w, h)
        tri = scr[inv.reshape(tris.shape)]
        ok = (tri[:, :, 2] > 0).all(axis=1)
        touch = ok & _triangles_touch_rect(tri[:, :, :2], rect)
        if not clip:
            return bool(touch.any())
        from ..core.snaps import in_sight
        seen = in_sight(corners, clip)[inv.reshape(tris.shape)]
        if (touch & seen.all(axis=1)).any():
            return True
        # a triangle the plane cuts through counts by the part it leaves
        world = corners[inv.reshape(tris.shape)]
        for i in np.flatnonzero(touch & seen.any(axis=1)
                                & ~seen.all(axis=1)):
            poly = _clip_polygon(world[i], clip)
            if len(poly) < 3:
                continue
            flat = eye.project(poly, w, h)
            fan = np.stack([np.repeat(flat[:1], len(flat) - 2, axis=0),
                            flat[1:-1], flat[2:]], axis=1)
            if _triangles_touch_rect(fan[:, :, :2], rect).any():
                return True
        return False

    def _band_pick(self, x0, y0, x1, y1, crossing, modifiers):
        """What a rubber band caught: object ids, or None if it took points.

        Control points win over objects, for the same reason a click on one
        beats the gumball handle lying over it: the points are on because the
        points are what you are working on, and the curve underneath them is
        one drag of the band away in any case. So the band asks for points
        first, and only when it caught none does it go on to ask what objects
        are inside it.
        """
        hits = self._box_pick_cvs(x0, y0, x1, y1)
        if hits:
            self._pick_boxed_cvs(hits, modifiers)
            return None
        if (modifiers & Qt.KeyboardModifier.ControlModifier
                and modifiers & Qt.KeyboardModifier.ShiftModifier):
            # the chord that clicks one face, edge or segment sweeps them
            # up by the band-full, adding to what is held (issue #30). It
            # is asking for parts, so it never falls through to objects.
            caught = self._box_pick_subobjects(x0, y0, x1, y1, crossing)
            if caught:
                self.selection.set_subobjects(
                    list(self.selection.subobjects) + caught)
            points = self._box_pick_cloud_points(x0, y0, x1, y1)
            if points:
                self.selection.add_cloud_points(points)
                self._say_cloud_points()
            return None
        return self._box_pick(x0, y0, x1, y1, crossing)

    # Cloud points a band projects at a time, to keep the temporaries small.
    CLOUD_BAND_CHUNK = 2_000_000

    def _box_pick_cloud_points(self, x0, y0, x1, y1) -> dict:
        """{cloud id: indices} of the scan points inside the band.

        Every point is tested, not a sample: what is picked is going to be
        deleted. The test is done on the card's own float32 offsets against
        the matrix with the cloud's origin folded in, a slice at a time, so
        a scan of millions costs a fraction of a second and little memory.
        Points a clipping plane cut away are left alone.
        """
        if self.space != "model":
            return {}
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return {}
        lo_x, hi_x = sorted((x0, x1))
        lo_y, hi_y = sorted((y0, y1))
        ax, bx = 2.0 * lo_x / w - 1.0, 2.0 * hi_x / w - 1.0
        ay, by = 1.0 - 2.0 * hi_y / h, 1.0 - 2.0 * lo_y / h
        mvp = self.camera._view_proj(w, h)[0]
        view = self.clip_view()
        clips = self._clip_vectors(view) if view is not None else []
        out = {}
        for obj in self._shown_here():
            if (obj.kind != "pointcloud"
                    or not self.scene.is_selectable(obj.id)
                    or not self.selection.filter_allows(obj.kind)):
                continue
            cloud = obj.shape
            m = anchored(mvp, cloud.origin)
            planes = [np.asarray(c, np.float32)
                      for c in anchored_clips(clips, cloud.origin)]
            found = []
            step = self.CLOUD_BAND_CHUNK
            for start in range(0, len(cloud.local), step):
                p = cloud.local[start:start + step]
                cx = p @ m[0, :3] + m[0, 3]
                cy = p @ m[1, :3] + m[1, 3]
                cw = p @ m[3, :3] + m[3, 3]
                ok = ((cw > 0) & (cx >= ax * cw) & (cx <= bx * cw)
                      & (cy >= ay * cw) & (cy <= by * cw))
                for c in planes:
                    ok &= p @ c[:3] + c[3] >= 0
                found.append(np.flatnonzero(ok) + start)
            idx = np.concatenate(found) if found else np.zeros(0, np.int64)
            if len(idx):
                out[obj.id] = idx
        return out

    def _say_cloud_points(self):
        n = sum(len(i) for i in self.selection.cloud_points.values())
        win = self.window()
        bar = getattr(win, "statusBar", None)
        if bar is None or win is self:
            return
        try:
            bar().showMessage(f"{n:,} point cloud point(s) picked", 6000)
        except Exception:                                # noqa: BLE001
            pass

    def _box_pick_cvs(self, x0, y0, x1, y1) -> list[tuple[str, int]]:
        """Control points inside the band, for objects showing their points.

        A point has no extent, so window and crossing come to the same thing
        here: either the band is round it or it is not.
        """
        if self.space != "model" or not self.cv_enabled:
            return []
        lo_x, hi_x = min(x0, x1), max(x0, x1)
        lo_y, hi_y = min(y0, y1), max(y0, y1)
        w, h = self.width(), self.height()
        out = []
        for obj_id in list(self.cv_enabled):
            obj = self.scene.get(obj_id)
            if obj is None:
                self.cv_enabled.discard(obj_id)
                continue
            pts = self._cv_points(obj)
            if pts is None or not len(pts):
                continue
            scr = lifted(self.camera).project(pts, w, h)
            inside = ((scr[:, 0] >= lo_x) & (scr[:, 0] <= hi_x)
                      & (scr[:, 1] >= lo_y) & (scr[:, 1] <= hi_y)
                      & (scr[:, 2] > 0))
            out.extend((obj_id, int(i)) for i in np.flatnonzero(inside))
        return out

    def _pick_boxed_cvs(self, hits, modifiers):
        """Take hold of the control points a band caught.

        The same rules as clicking one: a plain band replaces what is held,
        Shift adds to it, Ctrl takes those points back out.
        """
        sel = self.selection
        caught = [(obj_id, "cv", i) for obj_id, i in hits]
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            drop = set(caught)
            sel.set_subobjects([e for e in sel.subobjects if e not in drop])
            return
        held = list(sel.subobjects) \
            if modifiers & Qt.KeyboardModifier.ShiftModifier else []
        if not held:
            # letting go of the objects too: a gumball holding a point and
            # the curve it belongs to would move both at once
            sel.set([])
        sel.set_subobjects(held + caught)

    def _box_pick_subobjects(self, x0, y0, x1, y1, crossing: bool) -> list:
        """The faces, edges and curve segments a band caught (issue #30).

        Each part is judged on its own drawing: an edge on the segments it
        was flattened to, a face on its triangles. A window holds a part
        only when every one of those lies inside. A crossing band holds
        it if any of them so much as touches, and touching is measured,
        not guessed from the ends: a long edge passes through a small
        band with neither end inside, and a band dropped in the middle
        of a big face has no corner of any triangle inside it. Two convex
        shapes overlap when a corner of one lies in the other or their
        sides cross, so that is what is asked.

        Whatever the click could take, the band can; a wireframe view
        offers no faces to either.
        """
        rect = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        w, h = self.width(), self.height()
        eye = lifted(self._eye())
        faces_shown = self._pick_mode() != "wireframe"
        caught = []
        allows = self.selection.filter_allows
        for obj in self._pick_near(*rect, w, h, lambda o: allows(o.kind)):
            mesh = obj.mesh
            if len(mesh.edge_of_segment) and len(mesh.local_edges):
                # only the segments whose chunk can reach the rect are
                # projected; a chunk thrown out is outside it, which is an
                # answer in itself for a window
                segs, sub = self._near_segments(mesh, *rect, w, h)
                owner = (mesh.edge_of_segment if sub is None
                         else mesh.edge_of_segment[sub])
                pts, _kept = self._cut_segments(
                    segs.reshape(-1, 3).astype(float), (), eye)
                scr = eye.project(pts, w, h).reshape(-1, 2, 3)
                ok = (scr[:, :, 2] > 0).all(axis=1)
                ends_in = _inside_rect(scr[:, :, :2], rect)
                if crossing:
                    which = _touching(owner, ok & ends_in.any(axis=1),
                                      lambda rest: _segments_touch_rect(
                                          scr[rest, 0, :2], scr[rest, 1, :2],
                                          rect))
                else:
                    which = _wholly(mesh.edge_of_segment, owner,
                                    ok & ends_in.all(axis=1))
                pointless = _pointless_edges(mesh)
                caught.extend((obj.id, "edge", int(i)) for i in which
                              if not pointless[i])
            if (faces_shown and len(mesh.face_of_triangle)
                    and len(mesh.triangles)):
                tris, sub = self._near_triangles(mesh, *rect, w, h)
                owner = (mesh.face_of_triangle if sub is None
                         else mesh.face_of_triangle[sub])
                if sub is None:
                    scr = eye.project(mesh.vertices.astype(float), w, h)
                    tri = scr[tris]                           # (T, 3, 3)
                else:
                    # project only the vertices the near triangles use
                    vid, inv = np.unique(tris, return_inverse=True)
                    scr = eye.project(mesh.vertices[vid].astype(float), w, h)
                    tri = scr[inv.reshape(tris.shape)]
                ok = (tri[:, :, 2] > 0).all(axis=1)
                corners_in = _inside_rect(tri[:, :, :2], rect)
                if crossing:
                    which = _touching(owner, ok & corners_in.any(axis=1),
                                      lambda rest: _triangles_touch_rect(
                                          tri[rest, :, :2], rect))
                else:
                    which = _wholly(mesh.face_of_triangle, owner,
                                    ok & corners_in.all(axis=1))
                caught.extend((obj.id, "face", int(i)) for i in which)
            caught.extend(self._points_in_band(obj, rect, eye, w, h))
        return caught

    def _points_in_band(self, obj, rect, eye, w, h) -> list:
        """The points of `obj` a band holds, window or crossing alike: a
        point is either inside it or not. Only the ones in sight."""
        if obj.kind not in PICKED_POINT_KINDS:
            return []
        pts = self.held_points(obj)
        if not len(pts):
            return []
        scr = eye.project(pts, w, h)
        inside = ((scr[:, 2] > 0) & (scr[:, 0] >= rect[0])
                  & (scr[:, 0] <= rect[2]) & (scr[:, 1] >= rect[1])
                  & (scr[:, 1] <= rect[3]))
        cut = self._pick_clip(obj)
        if cut:
            from ..core.snaps import in_sight
            inside &= in_sight(pts, cut)
        hidden = self.snap_hider(cut)
        return [(obj.id, "vertex", int(i)) for i in np.flatnonzero(inside)
                if hidden is None or not hidden(pts[i])]

    # -------------------------------------------------------- control points

    @property
    def cv_enabled(self) -> set:
        """The objects showing their control points — every pane, one set.

        A pane used to keep its own, and points on in the Top view left the
        Right view drawing a bare line: no markers to pick, and no gumball
        either, since a gumball will not stand on a point its own pane is not
        showing. A corner picked in one view was picked nowhere else. The
        drawing owns this, so all of its panes agree about it.
        """
        return self.scene.cv_enabled

    # ---------------------------------------------------------- view history

    def note_view_change(self, now: float | None = None):
        """Notice that the view has moved, and where it moved from.

        Called every time the pane paints, which is the one place every way
        of moving the camera meets: a drag, the wheel, a swipe to an axis,
        `top`, `zoomextents`, the SpaceMouse. Hooking each of those instead
        would mean finding all of them and finding each new one after that.

        What is recorded is a gesture rather than a frame. A drag arrives as
        a hundred small changes with no gap between them and is one thing you
        did, so a change within VIEW_SETTLE of the last one carries on the
        entry already there, and only a change after a pause starts a new one.
        """
        state = self.view_state()
        if state == self._view_last:
            return
        when = time.monotonic() if now is None else now
        if when - self._view_moved_at > VIEW_SETTLE:
            self.view_history.record(self._view_last)
        self._view_last = state
        self._view_moved_at = when
        self.cameraMoved.emit()

    def _go_to_view_state(self, state) -> bool:
        if state is None:
            return False
        section = self.section
        self.restore_view(state)
        if section != self.section:
            self.viewChanged.emit(self.view_title())
        # so the next paint does not read this as somewhere new you went,
        # and so the next real move is a step of its own however soon it is
        self.forget_view_moves()
        self.update()
        return True

    def forget_view_moves(self):
        """Take where the view is now as where it already was, so the next
        paint records nothing and the next real move is a step of its own."""
        self._view_last = self.view_state()
        self._view_moved_at = 0.0

    def start_view_history(self):
        """A drawing just opened: undoview has nowhere to go back to, not
        the empty view from before it nor the last drawing's."""
        self.view_history = ViewHistory()
        self.forget_view_moves()

    def undo_view(self) -> bool:
        """Back to the view before the last change. False if there is none."""
        return self._go_to_view_state(
            self.view_history.undo(self.view_state()))

    def redo_view(self) -> bool:
        """Forward again, after an undo_view. False if there is none."""
        return self._go_to_view_state(
            self.view_history.redo(self.view_state()))

    @property
    def dir_enabled(self) -> set:
        """The objects showing direction arrows, for the same reason.

        Which way a curve runs is a fact about the curve, so every pane
        showing that curve says the same thing about it.
        """
        return self.scene.dir_enabled

    def _dir_entry(self, obj, count: int = ARROW_COUNT) -> np.ndarray:
        """(N, 2, 3): where each arrow stands and which way it points.

        Worked out from the shape, which is slow enough to be worth keeping,
        and thrown away when the shape changes: the whole point of Flip is
        that the arrows come back round the other way.
        """
        from ..core import geometry as _g
        entry = self._dir_cache.get(obj.id)
        key = obj.mesh.uid            # not id(obj.mesh) — see DisplayMesh.uid
        if entry is None or entry[0] != key:
            entry = self._dir_cache[obj.id] = (key, {})
        counts = entry[1]
        if count not in counts:
            try:
                found = _g.direction_arrows(obj.shape, count)
            except _g.GeometryError:
                found = []
            counts[count] = np.asarray(found, float).reshape(-1, 2, 3)
        return counts[count]

    def _cv_points(self, obj) -> np.ndarray | None:
        return self._cv_entry(obj)[0]

    def _cv_entry(self, obj) -> tuple:
        """(points, grid) — grid is (nu, nv) for surfaces, None for curves."""
        from ..core import geometry as _g
        entry = self._cv_cache.get(obj.id)
        key = obj.mesh.uid            # not id(obj.mesh) — see DisplayMesh.uid
        if entry is None or entry[0] != key:
            try:
                if obj.kind == "surface":
                    pts, grid = _g.surface_control_points(obj.shape)
                    pts = np.asarray(pts, float)
                else:
                    pts = np.asarray(_g.get_control_points(obj.shape), float)
                    # a dimension's are handles, not a polygon to draw
                    from ..core.dimension import DimensionShape
                    from ..core.level import LevelShape
                    grid = (("points",)
                            if isinstance(obj.shape,
                                          (DimensionShape, LevelShape))
                            else None)
            except _g.GeometryError:
                return (None, None)
            entry = (key, pts, grid)
            self._cv_cache[obj.id] = entry
        return (entry[1], entry[2])

    def shown_control_points(self, exclude_ids=()) -> np.ndarray:
        """The control points this pane is drawing, as (N, 3), but for
        those of the objects in `exclude_ids`."""
        found = []
        if self.space == "model" and self.display_mode != "technical":
            for obj_id in self.cv_enabled:
                obj = self.scene.get(obj_id)
                if obj is None or obj_id in exclude_ids:
                    continue
                pts = self._cv_points(obj)
                if pts is not None and len(pts) >= 2:
                    found.append(pts)
        return np.concatenate(found) if found else np.zeros((0, 3))

    def _cv_hit(self, px, py):
        """(obj_id, index, world_pos) of a control point near the pixel.

        Points within a few pixels of each other all count as under the
        cursor and the front-most of those wins, the same rule the edges
        use. Closest-in-2D on its own handed the click to whichever point
        happened to land a pixel nearer, which on a surface seen face on is
        as often as not the one round the back.
        """
        w, h = self.width(), self.height()
        found = []
        for obj_id in list(self.cv_enabled):
            obj = self.scene.get(obj_id)
            if obj is None:
                self.cv_enabled.discard(obj_id)
                continue
            pts = self._cv_points(obj)
            if pts is None or not len(pts):
                continue
            scr = self.camera.project(pts, w, h)
            d2 = (scr[:, 0] - px) ** 2 + (scr[:, 1] - py) ** 2
            d2[scr[:, 2] <= 0] = np.inf
            near = np.flatnonzero(d2 <= CV_PICK_RADIUS_PX ** 2)
            if len(near):
                found.append((obj_id, pts, near, d2[near], scr[near, 2]))
        if not found:
            return None
        band = (math.sqrt(min(float(f[3].min()) for f in found))
                + PICK_DEPTH_BAND_PX) ** 2
        best, best_depth = None, np.inf
        for obj_id, pts, near, d2, depth in found:
            within = d2 <= band
            if not within.any():
                continue
            j = int(np.argmin(np.where(within, depth, np.inf)))
            if float(depth[j]) < best_depth:
                best_depth = float(depth[j])
                i = int(near[j])
                best = (obj_id, i, tuple(pts[i]))
        return best

    def _places_on(self, obj):
        from ..core.curve_places import CurvePlaces
        kept = self._places_cache.get(obj.id)
        if kept is None or kept.shape is not obj.shape:
            if len(self._places_cache) > 100:
                self._places_cache.clear()
            kept = self._places_cache[obj.id] = CurvePlaces(obj.shape)
        return kept

    def _add_point_at(self, px, py):
        """(obj_id, Place, snap name) where a double-click or Alt+click at a
        pixel adds a control point: on a curve showing its points, clear of
        those points and of the gumball. It keeps to an object snap on the curve, then the
        middle between two neighbours, then, with grid snap on, whole steps
        from the neighbour before it."""
        if (not self.cv_enabled or self.space != "model" or self.point_mode
                or self._hand is not None or self._part_finder is not None
                or self._box_active or self.gumball.drag is not None
                or getattr(self.gumball, "relocating", False)
                or getattr(getattr(self.window(), "processor", None),
                           "busy", False)
                or self._cv_hit(px, py) is not None
                or self.gumball.hit_test(px, py) is not None):
            return None
        from ..core import geometry as _g
        w, h = self.width(), self.height()

        def project(pts):
            return self.camera.project(pts, w, h)

        best = None
        for obj_id in self.cv_enabled:
            obj = self.scene.get(obj_id)
            if (obj is None or obj.kind != "curve"
                    or not self.scene.is_selectable(obj_id)
                    or not _g.has_control_points(obj.shape)):
                continue
            try:
                places = self._places_on(obj)
                hit = places.under(project, px, py)
            except _g.GeometryError:
                continue
            if (hit is not None and hit[0] <= PICK_RADIUS_PX
                    and (best is None or hit[0] < best[0])):
                best = (*hit, obj_id, places)
        if best is None:
            return None
        _gap, span, u, obj_id, places = best
        clip = self._pick_clip()
        if clip:
            from ..core.snaps import in_sight
            at = places.splines[places.spans[span][0]].Value(u)
            if not in_sight(np.array([_g.pnt_tuple(at)]), clip).all():
                return None
        place = name = None
        if self.snaps.enabled:
            snap = self.snaps.find(self.camera, px, py, w, h, clip=clip,
                                   hidden=self.snap_hider(clip))
            if snap is not None and snap[1] != "near":
                on = places.on(snap[0])
                place = places.place(*on) if on is not None else None
                name = _snap_name(snap) if place is not None else None
            if place is None and self.snaps.types.get("mid"):
                middle = places.middle(span)
                if middle is not None:
                    sx, sy = project(np.array([middle.point]))[0][:2]
                    if math.hypot(sx - px, sy - py) <= CV_PICK_RADIUS_PX:
                        place, name = middle, _SNAP_LABELS["mid"]
        if place is None:
            place = places.place(span, u)
            if (place is not None and self.grid_snap
                    and self.grid_snap_step > 0):
                step = self.grid_snap_step
                place = (places.along(span, round(place.before / step) * step)
                         or place)
        return None if place is None else (obj_id, place, name)

    def _show_add_point(self, found):
        if found != self._add_point:
            self._add_point = found
            self.update()

    def _add_armed_point(self) -> bool:
        """Add the control point the click before this was on, or an
        Alt+click is on. What is picked stays picked."""
        armed, self._add_point_armed = self._add_point_armed, None
        if armed is None:
            return False
        (obj_id, place, _name), shape = armed
        obj = self.scene.get(obj_id)
        if obj is None or obj.shape is not shape:
            return False
        from ..core import geometry as _g
        from ..core.curve_places import add_point
        try:
            new_shape, index = add_point(shape, place)
        except _g.GeometryError:
            return False
        self._add_point = None
        self.window_checkpoint("add control point")
        self.scene.replace_shape(obj_id, new_shape)
        held = self.selection.subobjects
        if any(oid == obj_id and kind == "cv" for oid, kind, _i in held):
            # the points after the new one have moved up a place
            self.selection.set_subobjects(
                [(oid, kind, i + 1 if oid == obj_id and kind == "cv"
                  and i >= index else i) for oid, kind, i in held])
        self.update()
        return True

    def _pick_control_point(self, obj_id, index, modifiers) -> bool:
        """Take hold of a clicked control point. True if it is now held.

        A control point you have clicked is a picked thing like an edge or a
        face, and until it went into the selection there was nothing for the
        gumball to anchor to: the only way to move a corner was to fling it
        about in the plane of the screen, with no axis and no typed distance.

        Picking one lets go of the curve, because a gumball holding the point
        and the polyline it belongs to would move both at once. Shift adds
        a point to the ones already held, Ctrl puts one back.
        """
        sel = self.selection
        entry = (obj_id, "cv", index)
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            if entry in sel.subobjects:
                sel.toggle_subobject(*entry)
            return False
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            if entry not in sel.subobjects:
                sel.toggle_subobject(*entry)
            return True
        if sel.ids or sel.subobjects != [entry]:
            sel.set([])                    # clears the sub-objects with them
            sel.toggle_subobject(*entry)
        return True

    def _mouse_speed(self, key: str) -> float:
        """A speed multiplier from the Mouse preferences; 1 when unset."""
        return (float(self.config.get("mouse", key, default=1.0))
                if self.config else 1.0)

    def _nav_button(self) -> Qt.MouseButton:
        """The mouse button used for orbit/pan (configurable)."""
        name = (self.config.get("mouse", "orbit_button", default="right")
                if self.config else "right")
        return (Qt.MouseButton.RightButton if name == "right"
                else Qt.MouseButton.MiddleButton)

    def wheelEvent(self, ev):
        self._show_add_point(None)
        self._input_at = time.monotonic()
        self._aim_soon()
        self.land_flight()          # zoom from where you were going, not from midway
        steps = ev.angleDelta().y() / 120.0
        if self.config and self.config.get("mouse", "invert_scroll",
                                           default=False):
            steps = -steps
        steps *= self._mouse_speed("zoom_speed")
        if self.space != "model":
            pos = ev.position()
            self.layout_view.wheel(steps, pos.x(), pos.y())
            self.update()
            return
        if self.camera.locked:
            return
        pos = ev.position()
        origin, direction = self.camera.ray_through(
            pos.x(), pos.y(), self.width(), self.height())
        anchor = ray_plane_any(
            origin, direction, self.camera.target,
            normalize(self.camera.target - self.camera.position))
        before = self.camera.distance
        self.camera.zoom(steps)
        if anchor is not None and not self.camera.target_locked and (
                self.config is None or self.config.get(
                    "mouse", "zoom_to_cursor", default=True)):
            f = self.camera.distance / before
            self.camera.target = anchor + (self.camera.target - anchor) * f
        self.update()

    _NUDGE_KEYS = {
        Qt.Key.Key_Left: (-1, 0, 0), Qt.Key.Key_Right: (1, 0, 0),
        Qt.Key.Key_Down: (0, -1, 0), Qt.Key.Key_Up: (0, 1, 0),
        Qt.Key.Key_PageDown: (0, 0, -1), Qt.Key.Key_PageUp: (0, 0, 1),
    }

    def _nudge(self, direction) -> bool:
        ids = [i for i in self.selection.ids
               if (o := self.scene.get(i)) is not None and not o.locked]
        if not ids:
            return False
        from ..core import geometry as g
        step = self.grid_snap_step if self.grid_snap else 1.0
        mods = QApplication.queryKeyboardModifiers()
        if mods & Qt.KeyboardModifier.ShiftModifier:
            step *= 10.0
        if mods & Qt.KeyboardModifier.ControlModifier:
            step *= 0.1
        vec = (self.cplane.xdir * direction[0]
               + self.cplane.ydir * direction[1]
               + self.cplane.normal * direction[2]) * step
        self.window_checkpoint("nudge")
        for oid in ids:
            obj = self.scene.get(oid)
            self.scene.replace_shape(oid, g.translate(obj.shape, tuple(vec)))
        self.update()
        return True

    def event(self, ev):
        # Qt spends Tab on focus navigation before keyPressEvent is reached,
        # so the direction lock has to be claimed here or clicking in the
        # viewport mid-pick would quietly cost you the key.
        #
        # Backtab is what X sends for Shift+Tab: a key of its own, not Tab
        # carrying a modifier. It has to count, because Shift is the ortho
        # override, so aiming square and then freezing that aim is one
        # gesture and the plain Tab is the one nobody presses.
        if (ev.type() == ev.Type.KeyPress and self.point_mode
                and self.space == "model"
                and ev.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab)):
            self.tabPressed.emit()
            return True
        return super().event(ev)

    def keyPressEvent(self, ev):
        # while a gumball drag is live, type an exact distance/angle/factor
        gb = self._live_gumball()
        if gb.drag is not None:
            key = ev.key()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if gb.commit_typed(recall=True):
                    self.update()
                    return
            elif key == Qt.Key.Key_Escape:
                gb.cancel_drag()
                self.update()
                return
            elif key == Qt.Key.Key_Backspace:
                if gb.type_char("back"):
                    self.update()
                    return
            elif ev.text() in "0123456789.-," and ev.text() \
                    and gb.accepts_typing():
                gb.type_char(ev.text())
                self.update()
                return
        if self.space != "model":
            lv = self.layout_view
            if ev.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) \
                    and lv.delete_selected():
                self.update()
                return
            if ev.key() == Qt.Key.Key_Escape and (lv.selected or lv.corners):
                # A first Escape lets go of the corner, a second of the
                # detail it belongs to.
                if lv.corners:
                    lv.corners = []
                else:
                    lv.selected = []
                self.layoutSelectionChanged.emit()
                self.update()
                return
        d = self._NUDGE_KEYS.get(ev.key())
        if d is not None and self.space == "model" and self.selection.ids \
                and self._nudge(d):
            return
        if ev.key() == Qt.Key.Key_Escape:
            if self.gumball.relocating:
                self.gumball.cancel_relocate()
                self.update()
                return
            if self.gumball.drag is not None:
                self.gumball.cancel_drag()
                self.update()
                return
            self.escapePressed.emit()
        else:
            super().keyPressEvent(ev)


def _axis_guide(base, direction, reach: float) -> np.ndarray:
    """The held axis, as a segment long enough to run out of the view.

    Both ways from the base, because the lock holds the whole line rather
    than a half-ray: the cursor is allowed back past the point it was
    taken from.
    """
    b = np.asarray(base, float)
    d = np.asarray(direction, float)
    d = d / max(float(np.linalg.norm(d)), 1e-12)
    return np.stack([b - reach * d, b + reach * d])


# What the draw readout names a snap. Near has none: the cursor sitting on
# the curve already says it.
_SNAP_LABELS = {
    "end": "End", "point": "Point", "mid": "Mid", "center": "Cen",
    "quad": "Quad", "int": "Int", "appint": "AppInt", "perp": "Perp",
    "track": "Track", "guide": "Guide",
}


def _snap_name(snap) -> str | None:
    """Every snap that lands on the point, as "Mid, Perp"."""
    names = []
    for kind in getattr(snap, "kinds", None) or [snap[1]]:
        name = _SNAP_LABELS.get(kind)
        if name and name not in names:
            names.append(name)
    return ", ".join(names) or None


def _guide_marker(c: np.ndarray, right: np.ndarray, up: np.ndarray,
                  s: float) -> np.ndarray:
    """A tracking guide's plus, as GL_LINES vertex pairs."""
    r = np.asarray(right, float) * s
    u = np.asarray(up, float) * s
    c = np.asarray(c, float)
    return np.concatenate([np.stack([c - r, c + r]),
                           np.stack([c - u, c + u])])


def _snap_marker_color(space: str) -> tuple[float, float, float, float]:
    """High-contrast snap ink for dark model views and pale paper."""
    if space == "model":
        return (1.0, 1.0, 1.0, 0.95)
    return (*theme.SELECTION_COLOR, 1.0)


def _inside_rect(pts: np.ndarray, rect) -> np.ndarray:
    """Which of these 2D points (..., 2) lie in the screen rect."""
    x, y = pts[..., 0], pts[..., 1]
    return ((x >= rect[0]) & (x <= rect[2])
            & (y >= rect[1]) & (y <= rect[3]))


def _wholly(owner_all: np.ndarray, owner: np.ndarray,
            inside: np.ndarray) -> np.ndarray:
    """The owners (edge or face ids) every one of whose pieces is inside.

    `owner_all` names each piece in the whole mesh and `owner` only the
    pieces that were worth testing; the count has to be taken over the
    whole, since a piece not worth testing is one that lies outside.
    """
    if not len(owner):
        return np.zeros(0, np.int32)
    n = int(owner_all.max()) + 1
    total = np.bincount(owner_all, minlength=n)
    held = np.bincount(owner[inside], minlength=n)
    return np.flatnonzero((total > 0) & (held == total))


def _touching(owner: np.ndarray, cheap: np.ndarray, expensive) -> np.ndarray:
    """The owners any piece of which touches the band.

    A piece with a corner inside settles its owner at once, and on a
    dense mesh that is nearly all of them; the dearer question, whether
    a piece touches with no corner inside, is only put to the pieces of
    owners not yet settled.
    """
    held = np.unique(owner[cheap])
    rest = np.flatnonzero(~np.isin(owner, held))
    if len(rest):
        more = np.unique(owner[rest[expensive(rest)]])
        held = np.union1d(held, more)
    return held


def _shows_text_frame(obj) -> bool:
    """Whether picked text is framed. Not in a group: a group is picked
    whole, a plan's worth of lettering at once, where hundreds of frames
    say nothing the gold does not and each one is drawn on its own."""
    return not obj.group_id


def _segments_touch_rect(a: np.ndarray, b: np.ndarray, rect) -> np.ndarray:
    """Which 2D segments a->b (N, 2) touch the screen rect at all.

    Liang-Barsky: the part of each segment inside the rect is the
    parameter range left after clipping against its four sides, and the
    segment touches when that range is not empty. An endpoint inside
    counts, and so does passing clean through with neither end in.
    """
    d = b - a
    t0 = np.zeros(len(a))
    t1 = np.ones(len(a))
    alive = np.ones(len(a), bool)
    for p, q in ((-d[:, 0], a[:, 0] - rect[0]), (d[:, 0], rect[2] - a[:, 0]),
                 (-d[:, 1], a[:, 1] - rect[1]), (d[:, 1], rect[3] - a[:, 1])):
        flat = np.abs(p) < 1e-12
        alive &= ~(flat & (q < 0))
        with np.errstate(divide="ignore", invalid="ignore"):
            t = np.where(flat, 0.0, q / np.where(flat, 1.0, p))
        enters = (~flat) & (p < 0)
        leaves = (~flat) & (p > 0)
        t0 = np.where(enters, np.maximum(t0, t), t0)
        t1 = np.where(leaves, np.minimum(t1, t), t1)
    return alive & (t0 <= t1)


def _cut_away_by_another(frame, cutting) -> bool:
    """Whether a plane's middle lies on the side another plane takes away.

    In doubles off the frames rather than through the shader's float32
    equations, which at survey coordinates are off by more than a plane
    lying on another needs."""
    at = np.asarray(frame[0], float)
    own = np.asarray(frame[1], float)
    for o, n in cutting:
        if np.allclose(o, at) and np.allclose(n, own):
            continue
        size = float(np.linalg.norm(n)) or 1.0
        tol = 1e-9 * max(1.0, float(np.abs(at).max()), float(np.abs(o).max()))
        if np.dot(at - o, n) / size > tol:
            return True
    return False


def _boxes_on_ray(boxes, origin, direction, reach) -> np.ndarray:
    """Indices of the boxes (N, 2, 3) the ray passes through before
    `reach`, nearest first."""
    if not len(boxes):
        return np.zeros(0, int)
    d = np.where(np.abs(direction) < 1e-12, 1e-12, direction)
    t0 = (boxes[:, 0, :] - origin) / d
    t1 = (boxes[:, 1, :] - origin) / d
    near = np.minimum(t0, t1).max(axis=1)
    far = np.maximum(t0, t1).min(axis=1)
    pad = 1e-9 * max(abs(reach), 1.0)
    hit = np.flatnonzero((near <= far + pad) & (far >= 0) & (near < reach))
    return hit[np.argsort(near[hit])]


# What every depth is drawn behind the near end of the range by, so a
# nudge (Viewport._nudge_depth) can bring anything nearer by the same
# amount wherever it is: past every nudge there is, a whole text
# background over the top curve rank.
DEPTH_HEADROOM = 1e-4
# How much of the depth range a curve is drawn nearer than it is, so that
# lying on an edge it wins the tie (see Viewport._draw_edges).
CURVE_DEPTH_NUDGE = 1e-6
# How much nearer each line rank stands than the one below it: five steps
# of a 24 bit depth buffer, past the rounding of two lines on each other
# and the fringe bias in THICK_FRAG. A whole CURVE_DEPTH_NUDGE a rank put
# the top rank of a drawing with 32 of them 3% of the view distance in
# front, and a curve that far behind a face showed through it.
LINE_RANK_STEP = 3e-7
# How many distinct line ranks (pen widths by layers) are told apart before
# the rest share the top one: enough for any drawing, few enough that the
# nearest line still stands a mere hair in front of the faces it lies on.
MAX_LINE_RANK = 63


def line_nudge(rank: int) -> float:
    return CURVE_DEPTH_NUDGE + LINE_RANK_STEP * rank


# A text background stands in front of every curve rank in its plane, and
# its lettering a nudge further still.
TEXT_BACKGROUND_NUDGE = line_nudge(MAX_LINE_RANK + 1)
# How the hidden part of a selected object's outline is drawn.
HIDDEN_SELECTION_ALPHA = 1.0
# Ghosted: how much of its strength a face, an edge or an isocurve keeps
# where a nearer face hides it, so what is behind reads as behind.
GHOST_HIDDEN_FACE = 0.35
GHOST_HIDDEN_LINE = 0.3
HIDDEN_SELECTION_WIDTH = 1.2
# The least grey a mesh's edges are drawn in: darkened from a black mesh's
# own colour they were black on black, and its triangles could not be told
# apart.
MESH_EDGE_FLOOR = 0.32


def face_edge_color(color, kind) -> tuple:
    """The colour the edges of a face are drawn in: the object's own,
    darkened, and for a mesh never darker than a mid grey."""
    edge = [c * 0.35 for c in color[:3]]
    if kind == "mesh":
        edge = [max(c, MESH_EDGE_FLOOR) for c in edge]
    return (*edge, 1.0)


def _is_its_only_part(obj, kind) -> bool:
    """Is a held part of `obj` all there is of it: the one segment of a
    curve, the one face of a surface or the one triangle of a mesh?"""
    from ..core import geometry as g
    from ..core.mesh import MeshShape
    shape = obj.shape
    if isinstance(shape, MeshShape):
        return kind == "face" and len(shape.triangles) == 1
    if kind == "edge" and obj.kind == "curve":
        return len(g.edges_of(shape)) == 1
    if kind == "face":
        return len(g.faces_of(shape)) == 1
    return False


def _edge_lengths(mesh) -> np.ndarray:
    """How long each edge id is drawn."""
    segs = np.asarray(mesh.local_edges, float)
    length = np.linalg.norm(segs[:, 1] - segs[:, 0], axis=1)
    return np.bincount(mesh.edge_of_segment, length,
                       minlength=int(mesh.edge_of_segment.max()) + 1)


def _edge_length(mesh, edge: int) -> float:
    return float(_edge_lengths(mesh)[edge])


def _pointless_edges(mesh) -> np.ndarray:
    """Per edge id, whether it has no length: a pole or a collapsed seam
    the kernel keeps as an edge, nothing anyone can mean by a pick."""
    from ..core import tolerance
    return _edge_lengths(mesh) < tolerance.tol()


def _part_name(obj, kind) -> str:
    """What a held part is called in front of a person."""
    if kind == "vertex":
        return "Point"
    if obj.kind == "mesh":
        return "Triangle" if kind == "face" else "Mesh edge"
    if kind == "edge":
        return "Segment" if obj.kind == "curve" else "Edge"
    return "Face"


def _clip_polygon(poly, clip) -> np.ndarray:
    """A convex polygon (N, 3) cut back to what the clip equations keep."""
    pts = [np.asarray(p, float) for p in poly]
    for eq in clip:
        eq = np.asarray(eq, float)
        out = []
        for a, b in zip(pts, pts[1:] + pts[:1]):
            da, db = a @ eq[:3] + eq[3], b @ eq[:3] + eq[3]
            if da >= 0:
                out.append(a)
            if (da >= 0) != (db >= 0):
                out.append(a + (b - a) * (da / (da - db)))
        pts = out
        if len(pts) < 3:
            break
    return np.asarray(pts, float).reshape(-1, 3)


def _triangles_touch_rect(tri: np.ndarray, rect) -> np.ndarray:
    """Which 2D triangles (T, 3, 2) overlap the screen rect at all.

    Two convex shapes overlap when a corner of one lies inside the other
    or a side of one crosses a side of the other, so all three are asked:
    a triangle corner in the rect, a triangle side through the rect, and
    a rect corner in the triangle, which is the band dropped wholly
    inside one big face.
    """
    if not len(tri):
        return np.zeros(0, bool)
    hit = _inside_rect(tri, rect).any(axis=1)
    for i in range(3):
        hit |= _segments_touch_rect(tri[:, i], tri[:, (i + 1) % 3], rect)
    corners = ((rect[0], rect[1]), (rect[2], rect[1]),
               (rect[2], rect[3]), (rect[0], rect[3]))
    a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
    for cx, cy in corners:
        p = np.array([cx, cy])
        s0 = _side(a, b, p)
        s1 = _side(b, c, p)
        s2 = _side(c, a, p)
        hit |= ((s0 >= 0) & (s1 >= 0) & (s2 >= 0)) | \
               ((s0 <= 0) & (s1 <= 0) & (s2 <= 0))
    return hit


def _side(a: np.ndarray, b: np.ndarray, p: np.ndarray) -> np.ndarray:
    """Which side of each 2D line a->b the point p falls; 0 is on it."""
    return ((b[:, 0] - a[:, 0]) * (p[1] - a[:, 1])
            - (b[:, 1] - a[:, 1]) * (p[0] - a[:, 0]))


def angle_step_point(bu, bv, u, v, step_deg, angle_deg=None):
    """(u, v) pulled onto the nearest ray from (bu, bv) at a multiple of
    `step_deg`, plus which of u, v a guide may still set on that ray.
    `angle_deg` names the ray instead of taking the nearest."""
    du, dv = u - bu, v - bv
    if angle_deg is None:
        k = round(math.degrees(math.atan2(dv, du)) / step_deg)
        angle_deg = k * step_deg
    angle = math.radians(angle_deg)
    c, s = math.cos(angle), math.sin(angle)
    if abs(s) < 1e-9:
        return u, bv, (True, False)
    if abs(c) < 1e-9:
        return bu, v, (False, True)
    t = du * c + dv * s
    return bu + t * c, bv + t * s, (False, False)


def step_on_screen(base_px, tips_px, cursor_px):
    """Index of the direction whose drawing from `base_px` to its tip
    points closest to the cursor, None when the cursor sits on the base.

    In perspective the angle a direction makes in the plane is not the
    angle it is drawn at, so the step is chosen where the eye sees it."""
    base = np.asarray(base_px, float)
    to_cursor = np.asarray(cursor_px, float) - base
    if np.linalg.norm(to_cursor) < 1e-6:
        return None
    best, best_cos = None, -2.0
    for i, tip in enumerate(tips_px):
        if tip is None:
            continue
        d = np.asarray(tip, float) - base
        length = float(np.linalg.norm(d))
        if length < 1e-6:
            continue
        cos = float(np.dot(d, to_cursor)) / (length
                                             * float(np.linalg.norm(to_cursor)))
        if cos > best_cos:
            best, best_cos = i, cos
    return best


def square_corner(bu, bv, u, v):
    """The far corner of a square dragged out from (bu, bv) toward (u, v).

    Its sides are as long as the longer of the two the cursor spans, on
    whichever side of the first corner the cursor is: the square grows to
    meet the cursor rather than shrinking away from it.
    """
    side = max(abs(u - bu), abs(v - bv))
    return (bu + math.copysign(side, u - bu),
            bv + math.copysign(side, v - bv))


def seen_edge_on(vertices, triangles, direction, slant=EDGE_ON_SLANT):
    """Whether every one of these triangles is seen edge on along `direction`.

    Edge on means the sight line runs within about six degrees of the
    triangle's plane, where a face 100 pixels deep shows as a sliver ten
    thick. A triangle with no area has no face to show and counts as edge on.
    """
    tri = np.asarray(triangles).reshape(-1, 3)
    if not len(tri):
        return True
    a, b, c = (vertices[tri[:, i]].astype(float) for i in range(3))
    n = np.cross(b - a, c - a)
    size = np.linalg.norm(n, axis=1)
    d = np.asarray(direction, float)
    d = d / (np.linalg.norm(d) or 1.0)
    facing = np.abs(n @ d)
    return bool(np.all(facing <= slant * np.maximum(size, 1e-300)))


def _pick_ray(eye, px, py, w, h) -> tuple:
    """(eye, origin, direction) for a pick at a pixel, both in front of
    everything a parallel view draws (see snaps.lifted)."""
    eye = lifted(eye)
    origin, direction = eye.ray_through(px, py, w, h)
    return eye, origin, direction


def _depth_under(eye, px: float, py: float, a: np.ndarray,
                 b: np.ndarray) -> np.ndarray:
    """How deep each projected segment a->b lies where it passes the pixel.
    Not at its nearer end: a long edge that starts close by runs on behind
    what is in front of it."""
    ab = b[:, :2] - a[:, :2]
    size = np.maximum(np.einsum("ij,ij->i", ab, ab), 1e-12)
    t = np.clip(np.einsum("ij,ij->i", np.array([px, py]) - a[:, :2], ab)
                / size, 0.0, 1.0)
    za, zb = a[:, 2], b[:, 2]
    if getattr(eye, "projection", "parallel") == "parallel":
        return za + t * (zb - za)
    ahead = (za > 0) & (zb > 0)         # the rest are never picked
    za, zb = np.where(ahead, za, 1.0), np.where(ahead, zb, 1.0)
    return 1.0 / ((1.0 - t) / za + t / zb)


def _point_segment_dist2(p: np.ndarray, a: np.ndarray,
                         b: np.ndarray) -> np.ndarray:
    """Squared distance from point p to 2D segments a->b (vectorized)."""
    ab = b - a
    ap = p[None, :] - a
    denom = np.einsum("ij,ij->i", ab, ab)
    denom[denom < 1e-12] = 1e-12
    t = np.clip(np.einsum("ij,ij->i", ap, ab) / denom, 0.0, 1.0)
    closest = a + ab * t[:, None]
    d = p[None, :] - closest
    return np.einsum("ij,ij->i", d, d)
