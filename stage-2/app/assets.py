"""Page assets bundled in the image (app/static/), read once at start-up (R2.10, R2.14)."""
from pathlib import Path

STATIC_DIR = Path(__file__).with_name("static")
VALUE_TOKEN = "__COUNTER_VALUE__"
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class Page:
    """index.html split around the value token, so rendering is one join with no file I/O."""

    def __init__(self, template: str) -> None:
        self._parts = template.split(VALUE_TOKEN)

    def render(self, value: int) -> bytes:
        return str(value).join(self._parts).encode("utf-8")


class Assets:
    def __init__(self, root: Path = STATIC_DIR) -> None:
        self.page = None
        self.files = {}  # URL path -> (bytes, content type)
        if not root.is_dir():
            return
        index = root / "index.html"
        if index.is_file():
            self.page = Page(index.read_text(encoding="utf-8"))
        for path in sorted(root.rglob("*")):
            if path.is_file() and path.suffix in TYPES and path != index:
                rel = path.relative_to(root).as_posix()
                self.files["/static/" + rel] = (path.read_bytes(), TYPES[path.suffix])
