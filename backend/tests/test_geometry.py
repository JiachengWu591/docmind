"""Coordinates: bottom left origin in the database, top left origin in viewers."""

import pytest
from pydantic import ValidationError

from app.geometry import Region, ViewBox


def test_the_origin_moves_from_the_bottom_left_to_the_top_left() -> None:
    # 100 wide and 20 high, 700 above the bottom of an A4 page.
    region = Region(page=3, x0=50, y0=700, x1=150, y1=720)
    assert region.in_view(page_height=842) == ViewBox(left=50, top=122, width=100, height=20)
    assert region.in_view(page_height=842, scale=2) == ViewBox(100, 244, 200, 40)


def test_the_corners_of_a_page() -> None:
    bottom_left = Region(page=1, x0=0, y0=0, x1=10, y1=10)
    top_right = Region(page=1, x0=585, y0=832, x1=595, y1=842)
    assert bottom_left.in_view(842) == ViewBox(0, 832, 10, 10)
    assert top_right.in_view(842) == ViewBox(585, 0, 10, 10)


@pytest.mark.parametrize("scale", [0.5, 1.0, 1.75])
def test_there_and_back(scale: float) -> None:
    region = Region(page=2, x0=12.5, y0=40.25, x1=99, y1=300)
    box = region.in_view(page_height=540, scale=scale)
    back = Region.from_view(2, box, page_height=540, scale=scale)
    assert back.page == 2
    for name in ("x0", "y0", "x1", "y1"):
        assert getattr(back, name) == pytest.approx(getattr(region, name))


@pytest.mark.parametrize(
    "box",
    [
        {"page": 1, "x0": 10, "y0": 0, "x1": 5, "y1": 1},
        {"page": 1, "x0": 0, "y0": 10, "x1": 1, "y1": 5},  # a top left origin by mistake
        {"page": 0, "x0": 0, "y0": 0, "x1": 1, "y1": 1},
    ],
)
def test_impossible_regions_are_refused(box: dict[str, float]) -> None:
    with pytest.raises(ValidationError):
        Region.model_validate(box)
