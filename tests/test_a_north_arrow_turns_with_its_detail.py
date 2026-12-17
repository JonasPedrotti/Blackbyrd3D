"""A north arrow points along the model's Y axis as its detail shows it."""

import json
import math

import pytest

from blackbyrd3d.core.layout import (NORTH_ARROW_STYLES, DetailView, Layout,
                                     NorthArrow, annotation_at,
                                     annotation_bounds, detail_for_north,
                                     detail_north, detail_project,
                                     layouts_from_json, layouts_to_json,
                                     north_arrow_parts, resolve_associative,
                                     transform_sheet_item)
from tests.test_a_scale_bar_is_a_sheet_item import window  # noqa: F401


@pytest.mark.parametrize("turn", [0, 30, 90, 180, 250])
def test_it_points_where_the_detail_shows_y(turn):
    detail = DetailView(azimuth=math.radians(-90 + turn))
    lay = Layout(details=[detail],
                 north_arrows=[NorthArrow(detail_id=detail.id)])
    resolve_associative(lay)
    (ax, ay), (bx, by) = north_arrow_parts(lay.north_arrows[0])[1][0]
    ox, oy = detail_project(detail, (0, 0, 0))
    nx, ny = detail_project(detail, (0, 10, 0))
    long, far = math.hypot(bx - ax, by - ay), math.hypot(nx - ox, ny - oy)
    assert ((bx - ax) / long, (by - ay) / long) == pytest.approx(
        ((nx - ox) / far, (ny - oy) / far), abs=1e-6)


def test_a_view_from_the_side_has_no_north():
    front = DetailView(elevation=0.0)
    top = DetailView(x=200)
    assert detail_north(front) is None
    assert detail_north(top) == pytest.approx(0)
    assert detail_for_north(Layout(details=[top, front]), 20, 20) is top


@pytest.mark.parametrize("style", [s for s, _name in NORTH_ARROW_STYLES])
def test_every_style_is_picked_moved_and_turned(style):
    arrow = NorthArrow(x=50, y=50, style=style)
    lay = Layout(north_arrows=[arrow])
    x0, y0, x1, y1 = annotation_bounds("north", arrow)
    assert x0 < 50 < x1 and y0 < 50 < y1
    assert annotation_at(lay, 50, 50) == ("north", arrow)
    quarter = [[0, -1, 100], [1, 0, 0], [0, 0, 1]]
    assert transform_sheet_item("north", arrow, quarter, 1.0)
    assert (arrow.x, arrow.y, arrow.angle) == pytest.approx((50, 50, 90))


def test_it_survives_the_file():
    lay = Layout(north_arrows=[NorthArrow(x=3, style="star", angle=12,
                                          color=(1.0, 0.0, 0.0))])
    data = json.loads(json.dumps(layouts_to_json([lay])))
    back = layouts_from_json(data)[0].north_arrows[0]
    assert (back.x, back.style, back.angle) == (3, "star", 12)
    del data[0]["north_arrows"]
    assert layouts_from_json(data)[0].north_arrows == []


def test_properties_set_up_a_placed_arrow(window):  # noqa: F811
    win, props = window, window.properties
    win.processor.run("northarrow")
    win.processor.provide((250.0, 200.0, 0.0))
    lay = win.scene.layouts[0]
    arrow, = lay.north_arrows
    assert arrow.style == "circle" and arrow.detail_id == lay.details[0].id
    assert props.describe("objects").tab == "North arrow"
    assert props.form.isRowVisible(props.north_style)
    assert not props.form.isRowVisible(props.bar_style)
    props.north_size.setValue(20.0)
    props.north_angle.setValue(15.0)
    props.north_letter.click()
    props.north_style.setCurrentIndex(props.north_style.findData("needle"))
    props.north_style.activated.emit(props.north_style.currentIndex())
    props._set_color((1.0, 0.0, 0.0))
    assert (arrow.size, arrow.angle, arrow.letter, arrow.style,
            arrow.color) == (20, 15, False, "needle", (1.0, 0.0, 0.0))
    lay.details[0].azimuth += math.radians(30)
    resolve_associative(lay)
    seen = (arrow.angle + arrow.view_angle) % 360
    props.north_follow.click()
    assert arrow.detail_id == "" and arrow.angle == pytest.approx(seen)
    props.north_follow.click()
    assert arrow.detail_id == lay.details[0].id and arrow.angle == 0
