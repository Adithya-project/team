"""
app/file_locator.py — searches common folders on THIS MACHINE for a file
matching a natural-language query. Adapted from the standalone
ai_file_sender project's file_locator.py.

IMPORTANT: "this machine" means whatever machine is running the Flask
process. When you run TeamSpace with `python run.py` on your own PC, this
searches your PC. When TeamSpace is deployed (e.g. on Render), this
searches the *server's* disk, not your personal computer — a web app has
no way to browse a visitor's local filesystem. This is only really useful
for local/self-hosted use.
"""

from __future__ import annotations

from difflib import SequenceMatcher
from pathlib import Path

HOME = Path.home()

SEARCH_FOLDERS = [
    HOME / "Desktop",
    HOME / "Downloads",
    HOME / "Documents",
    HOME,
]

# Require a reasonably close match so we don't grab the wrong file.
MIN_SIMILARITY = 0.55


def _similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def find_file(query: str) -> Path | None:
    """Return the best-matching file Path for `query` on this machine's
    local disk, or None if nothing close enough was found."""
    if not query:
        return None
    query = query.strip().lower()
    best_path: Path | None = None
    best_score = 0.0

    for folder in SEARCH_FOLDERS:
        if not folder.exists():
            continue
        try:
            entries = list(folder.iterdir())
        except PermissionError:
            continue
        for path in entries:
            if not path.is_file():
                continue
            # Exact or near-exact filename match wins immediately.
            if query == path.name.lower():
                return path
            score = _similarity(query, path.name)
            if score > best_score:
                best_score = score
                best_path = path

    if best_score >= MIN_SIMILARITY:
        return best_path
    return None
