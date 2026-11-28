from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, Response
from markdown_it import MarkdownIt

from scripts.build_user_guide_pdf import build_pdf, slugify

router = APIRouter(prefix="/api/user-guide", tags=["user-guide"])
GUIDE_PATH = Path(__file__).resolve().parents[2] / "USER_GUIDE.md"


@router.get("/preview", response_class=HTMLResponse)
def preview_user_guide() -> HTMLResponse:
    if not GUIDE_PATH.is_file():
        raise HTTPException(503, "The user guide is not available in this deployment.")
    source = GUIDE_PATH.read_text(encoding="utf-8")
    source = re.sub(r"<br\s*/?>[ \t]*\n", "  \n", source)
    parser = MarkdownIt("commonmark", {"html": False}).enable("table")
    tokens = parser.parse(source)
    for heading, label in zip(tokens, tokens[1:]):
        if heading.type == "heading_open" and label.type == "inline":
            heading.attrSet("id", slugify(label.content))
    markup = parser.renderer.render(tokens, parser.options, {})
    return HTMLResponse(markup, headers={"Cache-Control": "private, no-store"})


@router.get("/pdf")
def create_user_guide_pdf(download: bool = Query(default=False)) -> Response:
    """Build a fresh printable PDF from the current Markdown user guide."""
    if not GUIDE_PATH.is_file():
        raise HTTPException(503, "The user guide is not available in this deployment.")

    descriptor, filename = tempfile.mkstemp(prefix="rhtc-user-guide-", suffix=".pdf")
    os.close(descriptor)
    pdf_path = Path(filename)
    try:
        build_pdf(source=GUIDE_PATH, output=pdf_path)
        payload = pdf_path.read_bytes()
    except Exception as exc:
        raise HTTPException(500, "Could not generate the user guide PDF.") from exc
    finally:
        pdf_path.unlink(missing_ok=True)

    disposition = "attachment" if download else "inline"
    return Response(
        content=payload,
        media_type="application/pdf",
        headers={"Content-Disposition": f'{disposition}; filename="RHTC_User_Guide.pdf"',
                 "Cache-Control": "private, no-store"},
    )
