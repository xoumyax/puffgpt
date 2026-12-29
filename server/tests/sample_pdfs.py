"""Makes small real PDFs with nothing but the standard library."""

from __future__ import annotations

HEADS = ["Site", "Nitrate", "Phosphate"]
ROWS = [["Upper creek", "2.1", "0.04"], ["Old mill", "5.8", "0.11"], ["River mouth", "3.3", "0.07"]]


def _words(x: float, y: float, text: str, size: int = 11) -> str:
    safe = text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
    return f"BT /F1 {size} Tf {x} {y} Td ({safe}) Tj ET\n"


def prose(n: int, lines: int = 40) -> str:
    out = _words(72, 740, f"Section {n}. River chemistry", 18)
    for i in range(lines):
        out += _words(72, 710 - i * 16, f"Line {i + 1} on page {n}: nitrate moved downstream after heavy rain in spring.")
    return out


def table() -> str:
    out = _words(72, 740, "Results by site", 18) + _words(72, 700, "Table 1. Mean values in mg per litre")
    for r, row in enumerate([HEADS, *ROWS]):
        for c, cell in enumerate(row):
            out += _words(80 + c * 140, 666 - r * 24, cell)
    for r in range(len(ROWS) + 2):
        out += f"72 {682 - r * 24} m 492 {682 - r * 24} l S\n"
    for c in range(4):
        out += f"{72 + c * 140} 682 m {72 + c * 140} {682 - 4 * 24} l S\n"
    return out


def pdf(pages: list[str]) -> bytes:
    kids = " ".join(f"{4 + i * 2} 0 R" for i in range(len(pages)))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, content in enumerate(pages):
        objects.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + i * 2} 0 R >>")
        objects.append(f"<< /Length {len(content)} >>\nstream\n{content}\nendstream")
    out, places = b"%PDF-1.4\n", []
    for n, body in enumerate(objects, 1):
        places.append(len(out))
        out += f"{n} 0 obj\n{body}\nendobj\n".encode("latin-1")
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{p:010d} 00000 n \n".encode() for p in places)
    return out + f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
