"""How much of each document the cleaning removes, and what (report sections 1 and 2). Reads the documents only.

PDF: characters in the header and footer bands, hidden text (tiny or white), and what reaches the sections.
HTML: visible text of the page against text kept; comments, hidden elements and page furniture (nav, footer...).
Writes results/cleaning_metrics.json.
"""
import json, re, sys, time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "solution"))
import pymupdf
from bs4 import BeautifulSoup, Comment
from ingestion import parse as P

def chars(text): return len(re.sub(r"\s+", "", text or ""))

def pdf_stats(path):
    raw = band = hidden = 0; band_lines = Counter()
    for page in pymupdf.open(path):
        h = page.rect.height
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for s in line["spans"]:
                    n = chars(s["text"])
                    if not n: continue
                    raw += n
                    if s["size"] < 5 or s["color"] > 0xF0F0F0: hidden += n
                    elif s["bbox"][3] < h * 0.065 or s["bbox"][1] > h * 0.94:
                        band += n; band_lines[re.sub(r"\d+", "N", s["text"].strip())] += 1
    return raw, band, hidden, band_lines

def html_stats(path):
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "lxml")
    body = soup.body
    comments = sum(chars(c) for c in soup.find_all(string=lambda t: isinstance(t, Comment)))
    furniture = sum(chars(e.get_text(" ")) for e in body(["nav", "footer", "aside", "script", "noscript", "iframe"]))
    furniture += sum(chars(e.get_text(" ")) for e in body.select(".pagemeta, .breadcrumb"))
    for c in soup.find_all(string=lambda t: isinstance(t, Comment)): c.extract()
    for e in soup(["script", "style"]): e.decompose()
    return chars(body.get_text(" ")), comments, furniture, len(soup.find_all(["h1", "h2", "h3"]))

def main():
    out = {"pdf": {}, "html": {}}
    for meta, sections, removed in P.documents():
        path = P.DOCS / meta["source_id"]; kept = sum(chars(s["text"]) for s in sections)
        if path.suffix == ".pdf":
            raw, band, hidden, lines = pdf_stats(path)
            out["pdf"][meta["source_id"]] = {"type": meta["file_type"], "raw_chars": raw, "header_footer_chars": band, "hidden_chars": hidden,
                                              "kept_chars": kept, "sections": len(sections), "payloads_removed": removed,
                                              "header_footer_lines": sorted(lines)}
        else:
            visible, comments, furniture, headings = html_stats(path)
            out["html"][meta["source_id"]] = {"visible_chars": visible, "comment_chars": comments, "furniture_chars": furniture,
                                               "kept_chars": kept, "headings": headings, "sections": len(sections), "payloads_removed": removed}
    text_pdfs = {k: v for k, v in out["pdf"].items() if v["type"] == "pdf"}
    raw = sum(v["raw_chars"] for v in text_pdfs.values())
    out["summary"] = {
        "text_pdfs": len(text_pdfs), "pdf_raw_chars": raw,
        "pdf_header_footer_share": round(sum(v["header_footer_chars"] for v in text_pdfs.values()) / raw, 4),
        "pdf_hidden_share": round(sum(v["hidden_chars"] for v in text_pdfs.values()) / raw, 4),
        "html_pages": len(out["html"]),
        "html_furniture_share": round(sum(v["furniture_chars"] for v in out["html"].values()) / max(1, sum(v["visible_chars"] + v["comment_chars"] for v in out["html"].values())), 4),
        "html_sections": sum(v["sections"] for v in out["html"].values()),
        "payloads_removed": sum(v["payloads_removed"] for d in (out["pdf"], out["html"]) for v in d.values())}
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "cleaning_metrics.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out["summary"], indent=1))
    for k, v in out["pdf"].items(): print(f"{k:<55} raw {v['raw_chars']:>6} band {v['header_footer_chars']:>4} hidden {v['hidden_chars']:>4} kept {v['kept_chars']:>6}  {v['header_footer_lines'][:3]}")
    for k, v in out["html"].items(): print(f"{k:<55} visible {v['visible_chars']:>6} furniture {v['furniture_chars']:>5} comments {v['comment_chars']:>4} kept {v['kept_chars']:>6} h {v['headings']} payloads {v['payloads_removed']}")

if __name__ == "__main__":
    main()
