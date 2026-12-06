"""Top-level package for logohunter.

Expose primary classes/functions for convenient imports:
    from logohunter import LogoHunter, LogoResult, LogoCandidate, get_scoring_engine
"""

from importlib.metadata import PackageNotFoundError, version

from .hunter import LogoCandidate, LogoHunter, LogoResult
from .scoring import get_scoring_engine

__all__ = [
    "LogoHunter",
    "LogoResult",
    "LogoCandidate",
    "get_scoring_engine",
]

try:
    __version__ = version("logohunter")
except PackageNotFoundError:  # pragma: no cover - during editable/dev installs
    __version__ = "0.0.0"
