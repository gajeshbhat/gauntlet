"""Reading files named by untrusted input without leaving the project or exhausting memory."""

import codecs
import io
import tokenize
from pathlib import Path

from gauntlet.errors import GauntletError

MAX_SOURCE_BYTES = 5_000_000
MAX_ARTIFACT_BYTES = 64_000_000
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".tox",
}  # a coverage key through one is a dependency, not ours


def inside(root: Path, rel: str) -> Path:
    """`root / rel` with symlinks resolved; refuses anything that ends up outside `root`."""
    base = root.resolve()
    path = (base / rel).resolve()
    if not path.is_relative_to(base):
        raise GauntletError(f"{rel!r} escapes the project root")
    return path


def _is_utf8(data: bytes) -> bool:
    """Whether Python itself would decode this source as UTF-8 (PEP 263: a comment at the top can say otherwise)."""
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
    except SyntaxError:  # an unknown encoding, or bytes that are not valid in it
        return False
    return encoding == "utf-8-sig" or codecs.lookup(encoding).name == "utf-8"


def read_text(path: Path, limit: int) -> str:
    """A Python source as Python reads it. Any encoding but UTF-8 is refused: in some, what looks like a comment here
    (and to mutmut) is code to Python."""
    size = path.stat().st_size
    if size > limit:
        raise GauntletError(f"{path} is {size} bytes, over the {limit} byte limit")
    # As Python does, before it looks for an encoding: a lone \r ends a line too, and could push one out of sight.
    data = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    if not _is_utf8(data):
        raise GauntletError(f"{path} is not valid UTF-8, or declares another encoding")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise GauntletError(f"{path} is not valid UTF-8, or declares another encoding") from None
