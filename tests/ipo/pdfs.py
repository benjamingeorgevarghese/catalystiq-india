"""Small PDFs and zips made by the tests themselves. No real NSE document is kept in the repository.

The PDF is written by hand (Helvetica text, one content stream per page). Page labels and
passwords are added with pypdf's public writer API.
"""
from __future__ import annotations

import io
import zipfile

from pypdf import PdfReader, PdfWriter


def _escape(line: str) -> str:
    return line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def raw_pdf(pages: list[str]) -> bytes:
    """A minimal PDF with one page per string; an empty string makes a page with no text at all."""
    font_id = 3 + 2 * len(pages)
    objects = {1: "<< /Type /Catalog /Pages 2 0 R >>",
               2: f"<< /Type /Pages /Kids [{' '.join(f'{3 + 2 * i} 0 R' for i in range(len(pages)))}] "
                  f"/Count {len(pages)} >>",
               font_id: "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"}
    streams = {}
    for i, text in enumerate(pages):
        page_id, content_id = 3 + 2 * i, 4 + 2 * i
        objects[page_id] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_id} 0 R "
                            f"/Resources << /Font << /F1 {font_id} 0 R >> >> >>")
        ops = ""
        if text:
            ops = "BT /F1 11 Tf 14 TL 72 720 Td " + " ".join(f"({_escape(line)}) Tj T*" for line in text.split("\n")) + " ET"
        streams[content_id] = ops.encode("latin-1")
    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for oid in range(1, font_id + 1):
        offsets[oid] = len(out)
        if oid in streams:
            body = streams[oid]
            out += f"{oid} 0 obj\n<< /Length {len(body)} >>\nstream\n".encode() + body + b"\nendstream\nendobj\n"
        else:
            out += f"{oid} 0 obj\n{objects[oid]}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {font_id + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{offsets[oid]:010d} 00000 n \n" for oid in range(1, font_id + 1)).encode()
    out += f"trailer\n<< /Size {font_id + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def make_pdf(pages: list[str], *, labels: list[tuple[int, int, str, int]] | None = None,
             password: str | None = None) -> bytes:
    """A PDF with these page texts. labels: (first page index, last page index, style, start), 0-based
    indexes, style '/r' (roman) or '/D' (decimal). password: '' gives an empty-password encryption."""
    if not labels and password is None:
        return raw_pdf(pages)
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(raw_pdf(pages))))
    for first, last, style, start in labels or []:
        writer.set_page_label(first, last, style=style, start=start)
    if password is not None:
        writer.encrypt(user_password=password, owner_password="owner-only", algorithm="RC4-128")
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def make_zip(entries: dict[str, bytes | None]) -> bytes:
    """A zip with these entries; None makes a folder entry."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            if data is None:
                zf.writestr(zipfile.ZipInfo(name.rstrip("/") + "/"), b"")
            else:
                zf.writestr(name, data)
    return buf.getvalue()
