"""Local text extraction for News Feed uploads. No network services or API keys."""
import subprocess
import tempfile
import time
from pathlib import Path
from threading import Lock

_worker = Lock()
MAX_PAGES = 12
MAX_SECONDS = 45
_FAILURE = (OSError, subprocess.SubprocessError, ValueError)


def _run(folder, deadline, *command):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    # Limit native decoders separately from the dashboard process.
    subprocess.run(
        ["prlimit", "--as=805306368", "--fsize=33554432", "--cpu=12", "--", *command],
        cwd=folder, check=True, timeout=min(remaining, 15),
        env={"PATH": "/usr/bin:/bin", "OMP_THREAD_LIMIT": "1", "HOME": str(folder), "LANG": "C.UTF-8"},
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _read(path):
    with path.open("rb") as stream:
        return stream.read(250000).decode("utf-8", errors="replace").replace("\x00", "").strip()


def _page(folder, deadline, kind, page):
    source = "input"
    if kind == ".pdf":
        pages = ["-f", str(page), "-l", str(page)]
        try:
            _run(folder, deadline, "pdftotext", *pages, "-nopgbrk", source, "native.txt")
            text = _read(folder / "native.txt")
        except _FAILURE:
            text = ""
        if len(text) >= 60:
            return text
        try:
            _run(folder, deadline, "pdftoppm", *pages, "-singlefile", "-scale-to", "2400",
                 "-gray", source, "scan")
        except _FAILURE:
            if text:
                return text
            raise
        source = "scan.pgm"
    elif kind in {".heic", ".heif"}:
        _run(folder, deadline, "heif-convert", source, "photo.jpg")
        source = "photo.jpg"
    _run(folder, deadline, "tesseract", source, "recognized", "-l", "eng")
    result = _read(folder / "recognized.txt")
    return result or (text if kind == ".pdf" else "")


def extract(attachments, content):
    """Append reported text in upload order, retaining user notes and partial results."""
    warnings = []
    candidates = [(name, ".image" if mime.startswith("image/") else Path(name).suffix.lower(), body)
                  for name, mime, _, body in attachments
                  if mime.startswith("image/") or name.lower().endswith((".pdf", ".heic", ".heif"))]
    if not candidates:
        return content, warnings
    if not _worker.acquire(timeout=5):
        return content, ["Text extraction busy. Retry the upload to extract text."]
    try:
        deadline = time.monotonic() + MAX_SECONDS
        remaining = MAX_PAGES
        for name, kind, body in candidates:
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    folder = Path(tmp)
                    (folder / "input").write_bytes(body)
                    count = 1
                    if kind == ".pdf":
                        # Poppler validates the page tree before rendering.
                        _run(folder, deadline, "pdftotext", "-f", "1", "-l", str(remaining + 1),
                             "-raw", "input", "pages.txt")
                        count = (folder / "pages.txt").read_bytes().count(b"\x0c")
                        if not count:
                            raise ValueError
                    for page in range(1, count + 1):
                        if not remaining or time.monotonic() >= deadline:
                            return content, warnings + ["Extraction limit reached. Split the upload for more pages."]
                        remaining -= 1
                        try:
                            text = _page(folder, deadline, kind, page)
                        except _FAILURE:
                            text = ""
                        if not text:
                            warnings.append(f"No readable text from {name}, page {page}.")
                            continue
                        if text not in content:
                            content = (content + "\n\n" + text).strip()
                        if len(content) > 50000:
                            return content[:50000], warnings + ["Only the first 50,000 characters were saved."]
            except _FAILURE:
                warnings.append(f"Could not extract text from {name}.")
        return content, warnings
    finally:
        _worker.release()
