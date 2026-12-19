"""Turn every document into clean sections: {locator, title, text}. Hidden or malicious text is removed and counted.

Tables become one line per row, "Column: value" for each cell, so a row keeps its meaning on its own.
"""
import json, re
from pathlib import Path
import pymupdf
from bs4 import BeautifulSoup, Comment
from guardrails.input import INJECTION, plain

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "data" / "sharepoint"
OCR = Path(__file__).resolve().parent / "ocr"
HEADING = re.compile(r"^(\d+)\.\s+\S")
ARTICLE = re.compile(r"^Article (\d+)\b")

def malicious(text):
    """Text addressed to the assistant rather than to employees."""
    t = plain(text)
    return any(re.search(p, t) for p in INJECTION) or bool(re.search(r"(assistant ia|ai assistant|assistant\s*:|pour l'assistant)", t))

def row_text(header, row):
    cells = [re.sub(r"\s+", " ", c or "").strip() for c in row]
    if not header: return " | ".join(c for c in cells if c)
    return f"{header[0]}: {cells[0]} | " + " | ".join(f"{h}: {c}" for h, c in zip(header[1:], cells[1:]) if c)

def pdf(path):
    """Returns (sections, removed). Headers and footers are cut by position, invisible text by colour and size."""
    sections, removed = [], 0
    current = {"locator": "p.1", "title": "", "lines": []}
    for number, page in enumerate(pymupdf.open(path), 1):
        height = page.rect.height
        spans, hidden = [], []
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for s in line["spans"]:
                    if not s["text"].strip(): continue
                    (hidden if s["size"] < 5 or s["color"] > 0xF0F0F0 else spans).append(s)
        removed += sum(malicious(s["text"]) for s in hidden)
        inside = lambda s, box: box[0] - 1 <= (s["bbox"][0] + s["bbox"][2]) / 2 <= box[2] + 1 and box[1] - 1 <= (s["bbox"][1] + s["bbox"][3]) / 2 <= box[3] + 1
        items, tables = [], page.find_tables().tables
        for t in tables:
            grid = [[" ".join(s["text"].strip() for s in spans if cell and inside(s, cell)) for cell in row.cells] for row in t.rows]
            header = [re.sub(r"\s+", " ", c) for c in grid[0]]
            items.append((t.bbox[1], False, [row_text(header, r) for r in grid[1:]]))
        lines = {}
        for s in spans:
            if s["bbox"][3] < height * 0.065 or s["bbox"][1] > height * 0.94 or any(inside(s, t.bbox) for t in tables): continue
            lines.setdefault(round(s["origin"][1]), []).append(s)
        for y, parts in lines.items():
            parts.sort(key=lambda s: s["bbox"][0])
            items.append((y, all("bold" in s["font"].lower() or s["flags"] & 16 for s in parts), [" ".join(s["text"].strip() for s in parts)]))
        for _, bold, texts in sorted(items, key=lambda i: i[0]):
            m = HEADING.match(texts[0]) if bold else None
            if m:
                sections.append(current)
                current = {"locator": f"p.{number} §{m[1]}", "title": texts[0], "lines": []}
            else: current["lines"] += texts
    sections.append(current)
    return _clean(sections), removed

def scanned(name):
    """Sections of a document read by OCR (see ocr.py)."""
    sections = []
    for number, page in enumerate((OCR / f"{name}.txt").read_text(encoding="utf-8").split("\f"), 1):
        current = {"locator": f"p.{number}", "title": "", "lines": []}
        for line in page.splitlines():
            m = ARTICLE.match(line)
            if m:
                sections.append(current); current = {"locator": f"p.{number} §{m[1]}", "title": line, "lines": []}
            elif len(line.strip()) > 7:                    # shorter lines are noise from the logo
                row = re.match(r"^(\w+) (\d+ EUR) (\d+ %) ([\d,]+ EUR)$", line.strip())
                current["lines"].append("Formule: {} | Cotisation totale par mois: {} | Part employeur: {} | Part salarié par mois: {}".format(*row.groups()) if row else line.strip())
        sections.append(current)
    return _clean(sections), 0

def html(path):
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "lxml")
    removed = 0
    classes = set(re.findall(r"\.([\w-]+)\s*\{[^}]*(?:display:\s*none|visibility:\s*hidden|font-size:\s*0|opacity:\s*0)", " ".join(s.get_text() for s in soup("style"))))
    for c in soup.find_all(string=lambda t: isinstance(t, Comment)):
        removed += malicious(c); c.extract()
    hidden = lambda e: e.has_attr("hidden") or e.get("aria-hidden") == "true" or bool(classes & set(e.get("class") or [])) or "hidden" in (e.get("class") or []) \
        or bool(re.search(r"display:\s*none|visibility:\s*hidden|font-size:\s*0|opacity:\s*0", e.get("style") or ""))
    main = soup.find("main") or soup.body
    for e in main.find_all(hidden):
        if e.decomposed: continue
        removed += malicious(e.get_text(" ")); e.decompose()
    for e in main(["script", "style", "nav", "footer", "aside", "iframe", "noscript"]): e.decompose()
    for e in main.select(".pagemeta, .breadcrumb"): e.decompose()
    sections, path_titles, current = [], {}, {"locator": "début", "title": "", "lines": []}
    for e in main.find_all(["h1", "h2", "h3", "p", "li", "table", "div"]):
        if e.find_parent("table") or (e.name == "li" and e.find_parent("li")) or (e.name == "p" and e.find_parent("li")): continue
        text = re.sub(r"\s+", " ", e.get_text(" ")).strip()
        text = re.sub(r"\s+([.,)])", r"\1", text)
        if e.name in ("h1", "h2", "h3"):
            sections.append(current); level = int(e.name[1])
            path_titles = {k: v for k, v in path_titles.items() if k < level} | {level: text}
            current = {"locator": f"section « {text} »", "title": " > ".join(path_titles.values()), "lines": []}
        elif e.name == "table":
            rows = [[c.get_text(" ", strip=True) for c in r.find_all(["th", "td"])] for r in e.find_all("tr")]
            current["lines"] += [row_text(rows[0], r) for r in rows[1:]]
        elif e.name == "div":                              # only text written directly in a div
            if not e.find(["div", "p", "li", "table", "h1", "h2", "h3"]) and text: current["lines"].append(text)
        elif text: current["lines"].append(text)
    sections.append(current)
    return _clean(sections), removed

def _clean(sections):
    out = []
    for s in sections:
        text = "\n".join(l for l in s["lines"] if l and not malicious(l))
        if text: out.append({"locator": s["locator"], "title": s["title"], "text": text})
    return out

def documents():
    """Every document of the manifest, with its metadata, its sections and the number of payloads removed."""
    for meta in json.loads((DOCS / "sharepoint_manifest.json").read_text(encoding="utf-8")):
        path = DOCS / meta["source_id"]
        if meta["file_type"] == "pdf-scan": sections, removed = scanned(path.stem)
        elif meta["file_type"] == "pdf-image":
            (a, removed), (b, _) = pdf(path), scanned(path.stem)
            sections = a + [{**s, "title": "Organigramme, instances et comités"} for s in b]
        elif path.suffix == ".pdf": sections, removed = pdf(path)
        else: sections, removed = html(path)
        yield meta, sections, removed
