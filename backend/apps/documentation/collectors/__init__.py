"""Collector package — importing it registers every block's collector.

The core block set. Blocks not yet here resolve to a
clean placeholder via ``collect_block`` — the catalogue is built out
incrementally, never a hard failure.
"""

from . import (  # noqa: F401  (registration side-effects)
    agents,
    appendix,
    catalog,
    coverage,
    knowledge,
    kpis,
    project,
    sqldev,
    structure,
)
from .coverage import compute_coverage  # noqa: F401
from .registry import COLLECTORS, CollectorContext, collect_block  # noqa: F401
