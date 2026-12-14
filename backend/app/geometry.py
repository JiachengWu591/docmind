"""Where something is in a document: a list of regions, each a page number and a box.

The coordinate system, for every file type. Coordinates belong to the PDF that ingestion works on:
the uploaded PDF itself, or the one converted from a PPTX or an image (PROJECT_SPEC section 3).

- The page is the page as displayed, after its crop box and rotation are applied.
- The unit is the PDF point, 1/72 inch. The origin is the bottom left corner, y grows upwards.
- Pages are counted from 1.

Viewers and images put the origin at the top left, with y growing downwards. `Region.in_view`
and `Region.from_view` are the only places that convert between the two.
"""

from typing import NamedTuple, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ViewBox(NamedTuple):
    """A box in a viewer: pixels from the top left corner of the displayed page."""

    left: float
    top: float
    width: float
    height: float


class Region(BaseModel):
    model_config = ConfigDict(frozen=True)

    page: int = Field(ge=1)
    x0: float
    y0: float
    x1: float
    y1: float

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        if self.x0 > self.x1 or self.y0 > self.y1:
            raise ValueError("a region runs from its bottom left to its top right corner")
        return self

    def in_view(self, page_height: float, scale: float = 1.0) -> ViewBox:
        """This region in a viewer that shows one point as `scale` pixels."""
        return ViewBox(
            left=self.x0 * scale,
            top=(page_height - self.y1) * scale,
            width=(self.x1 - self.x0) * scale,
            height=(self.y1 - self.y0) * scale,
        )

    @classmethod
    def from_view(cls, page: int, box: ViewBox, page_height: float, scale: float = 1.0) -> Self:
        return cls(
            page=page,
            x0=box.left / scale,
            y0=page_height - (box.top + box.height) / scale,
            x1=(box.left + box.width) / scale,
            y1=page_height - box.top / scale,
        )
