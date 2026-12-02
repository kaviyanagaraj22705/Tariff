"""PDF text extraction with page references and an OCR fallback for scanned pages."""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from backend.app.core.logging import get_logger

log = get_logger(__name__)
MIN_TEXT_CHARS = 25  # below this a page is treated as scanned


@dataclass
class PdfPages:
    path: str
    pages: list[str]
    method: str = "text"           # text | ocr | mixed
    warnings: list[str] = field(default_factory=list)


def _tesseract_cmd() -> str | None:
    """PATH first, then TESSERACT_CMD, then the default Windows install folders."""
    for c in (shutil.which("tesseract"), os.getenv("TESSERACT_CMD"),
              "C:/Program Files/Tesseract-OCR/tesseract.exe", "C:/Program Files (x86)/Tesseract-OCR/tesseract.exe"):
        if c and Path(c).exists():
            return str(c)
    return None


def _ocr_page(page) -> str | None:
    try:
        import io

        import pytesseract
        from PIL import Image

        cmd = _tesseract_cmd()
        if cmd:
            pytesseract.pytesseract.tesseract_cmd = cmd

        pix = page.get_pixmap(dpi=200)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        return pytesseract.image_to_string(img)
    except Exception as exc:  # noqa: BLE001 - tesseract binary may be absent
        log.info("OCR unavailable: %s", exc.__class__.__name__)
        return None


def read_pdf(path: str | Path) -> PdfPages:
    doc = pymupdf.open(str(path))
    pages: list[str] = []
    used_ocr = used_text = False
    warnings: list[str] = []
    for i, page in enumerate(doc, start=1):
        text = page.get_text("text") or ""
        if len(text.strip()) < MIN_TEXT_CHARS:
            ocr = _ocr_page(page)
            if ocr and len(ocr.strip()) >= MIN_TEXT_CHARS:
                text, used_ocr = ocr, True
            else:
                warnings.append(f"page {i}: no extractable text and OCR unavailable/failed - manual review needed")
        else:
            used_text = True
        pages.append(text)
    doc.close()
    method = "mixed" if used_ocr and used_text else "ocr" if used_ocr else "text"
    return PdfPages(str(path), pages, method, warnings)
