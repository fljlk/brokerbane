"""Where the web assets live, in a checkout and in an installed wheel."""
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent


def _first(*candidates: Path) -> Path:
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


WEB_DIR = _first(PACKAGE.parent / 'web', PACKAGE / '_web')
DATA_FILES = PACKAGE / 'data'
