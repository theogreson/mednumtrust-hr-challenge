"""Read the two documents that have no usable text layer. Run once: the result is saved in ingestion/ocr/ and committed,
so the jury's machine does not need Tesseract.

The org chart used by the bot was read once by a vision model (benchmarks/eval_vlm.py: 36 of 36 cells, against 32 for Tesseract) and
compared with the picture. Tesseract's reading is kept in benchmarks/tesseract/ for that comparison: this script writes it there."""
import io, os, shutil, sys
from pathlib import Path
import pymupdf, pytesseract
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "ocr"
DOCS = ROOT / "data" / "sharepoint"
WINDOWS = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
if not shutil.which("tesseract") and os.path.exists(WINDOWS): pytesseract.pytesseract.tesseract_cmd = WINDOWS

def read(image, psm=4):
    text = pytesseract.image_to_string(image, lang="fra", config=f"--psm {psm} --dpi 300")      # without the resolution, the table of the agreement is lost
    return "\n".join(l.strip() for l in text.splitlines() if any(c.isalnum() for c in l) and l.strip() != "MEDNUM TRUST")

def scan(path):
    return "\f".join(read(Image.open(io.BytesIO(p.get_pixmap(dpi=300).tobytes("png")))) for p in pymupdf.open(path))

def _runs(flags, smallest):
    runs, start = [], None
    for i, f in enumerate(list(flags) + [False]):
        if f and start is None: start = i
        if not f and start is not None:
            if i - start >= smallest: runs.append((start, i))
            start = None
    return runs

def chart(path):
    """The chart is made of coloured boxes: find each box by its fill colour and read it alone."""
    doc = pymupdf.open(path)
    xref = max(doc[0].get_images(), key=lambda i: i[2] * i[3])[0]
    img = Image.open(io.BytesIO(doc.extract_image(xref)["image"])).convert("RGB")
    fills = {c for n, c in img.getcolors(1 << 24) if n > 8000 and min(c) < 245 and max(c) > 200}
    w, h = img.size; px = img.load(); lines = []
    for y0, y1 in _runs([sum(px[x, y] in fills for x in range(0, w, 4)) > 30 for y in range(h)], 30):
        # the first text-free row of the band shows where boxes start and end
        for x0, x1 in _runs([px[x, y0 + 2] in fills for x in range(w)], 60):
            box = img.crop((x0 + 4, y0 + 2, min(x1 + 30, w), y1)).resize(((min(x1 + 30, w) - x0 - 4) * 3, (y1 - y0 - 2) * 3), Image.LANCZOS)
            lines.append(" | ".join(read(box, 6).splitlines()))
        last = y1
    foot = img.crop((0, last + 10, w, h)); lines += read(foot.resize((foot.width * 3, foot.height * 3), Image.LANCZOS), 6).splitlines()
    return "\n".join(lines)

if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for name, text in (("Accord_Mutuelle_Prevoyance_2025_SCAN", scan(DOCS / "RH-Accords/Accord_Mutuelle_Prevoyance_2025_SCAN.pdf")),
                       ("Organigramme_Gouvernance_2026", chart(DOCS / "Direction/Organigramme_Gouvernance_2026.pdf"))):
        folder = ROOT / "solution/benchmarks/tesseract" if name.startswith("Organigramme") else OUT
        (folder / f"{name}.txt").write_text(text, encoding="utf-8"); print(f"== {name}\n{text}")
