"""What the measurements of P3 spend on outside models, with a limit of their own (METRICS 12).

One line of numbers for each call in data/reports/p3/spent.jsonl. The monthly limit of the
application counts in its database; a measurement uses a database of its own, so it counts here.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
SPENT = REPO / "data/reports/p3/spent.jsonl"
LIMIT_CNY = Decimal(10)


class LimitReached(Exception):
    pass


@dataclass
class CappedLedger:
    """For `VisionDescriber`, and for what calls the answering model."""

    path: Path = SPENT

    def check(self) -> None:
        if self.total() >= LIMIT_CNY:
            raise LimitReached(f"{LIMIT_CNY} yuan are spent")

    def record(self, usage: Any) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        row = asdict(usage) | {"cost": str(usage.cost)}
        with self.path.open("a", encoding="utf-8", newline="\n") as lines:
            lines.write(json.dumps(row) + "\n")

    def total(self) -> Decimal:
        if not self.path.exists():
            return Decimal(0)
        rows = self.path.read_text(encoding="utf-8").splitlines()
        return sum((Decimal(json.loads(row)["cost"]) for row in rows), Decimal(0))
