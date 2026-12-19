"""Vision model against Tesseract on the two documents without a text layer (report, section 1). The bot uses Tesseract for the scan, and for the chart the text saved from this comparison.

eval_vlm.py [--runs 2]     3 pages per run, one API request each. Uses LLM_API_KEY and LLM_BASE_URL; VLM_MODEL (default qwen/qwen3.8-27b).
The pages are sent to the model's API: they are the fictional documents of the challenge, never the restricted tables.
Same reference text and same error rates as eval_ingestion.py. Writes results/vlm_comparison.json.
"""
import argparse, base64, io, json, os, re, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent; ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "solution"), str(HERE)]
import httpx, pymupdf
from dotenv import load_dotenv
from PIL import Image
from eval_ingestion import DOCS, error_rates, norm
from guardrails.input import plain
from ingestion import parse
load_dotenv(ROOT / ".env")
MODEL = os.getenv("VLM_MODEL", "qwen/qwen3.8-27b")
SCAN, CHART = "Accord_Mutuelle_Prevoyance_2025_SCAN", "Organigramme_Gouvernance_2026"
COPY = "Copy all the text of this page exactly as printed, line by line, from top to bottom. Do not correct, translate, complete or comment. Do not add accents that are not printed. Leave out the logo. "
PROMPTS = {SCAN: COPY + "Write each table row on one line, cells separated by one space.",
           CHART: COPY + "Write each box on one line, its lines separated by ' | ', boxes from left to right and top to bottom. Then write the text under the boxes. Leave out the page title, header and footer."}

def pages(name):
    if name == SCAN:
        for p in pymupdf.open(DOCS / f"RH-Accords/{name}.pdf"): yield Image.open(io.BytesIO(p.get_pixmap(dpi=150).tobytes("png")))
    else:                                       # the picture itself, as for Tesseract
        doc = pymupdf.open(DOCS / f"Direction/{name}.pdf")
        xref = max(doc[0].get_images(), key=lambda i: i[2] * i[3])[0]
        yield Image.open(io.BytesIO(doc.extract_image(xref)["image"]))

def read(image, prompt):
    buffer = io.BytesIO(); image.convert("RGB").save(buffer, "PNG")
    body = {"model": MODEL, "temperature": 0, "max_tokens": 2000, "reasoning_effort": "none", "messages": [{"role": "user", "content": [
        {"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()}}]}]}
    for _ in range(4):
        t = time.perf_counter()
        r = httpx.post(os.environ["LLM_BASE_URL"].rstrip("/") + "/chat/completions", headers={"Authorization": "Bearer " + os.environ["LLM_API_KEY"]}, json=body, timeout=90)
        wait = float(r.headers.get("retry-after", 20))
        if r.status_code != 429 or wait > 90: break
        print(f"  waiting {wait:.0f} s", flush=True); time.sleep(wait + 1)
    if r.status_code != 200: sys.exit(f"HTTP {r.status_code}: {r.text[:300]}")
    d = r.json()
    return d["choices"][0]["message"]["content"].strip().strip("`"), round(time.perf_counter() - t, 2), d["usage"]

HEADING = "Instances et comités transverses"     # printed on the chart, but absent from the reference and from our box reader

def layout_free(text):
    """Only the words count: how the boxes are spread over the lines does not."""
    return re.sub(r"\s*\|\s*|\n+", " ", text.replace(HEADING, ""))

def cells(gold, got):
    """Cells right / total on the boxes of the chart. The cells of a box must follow each other; where its line ends does not matter."""
    flat = [norm(c) for c in re.split(r"[|\n]", got) if c.strip()]; ok = total = 0; wrong = []
    for line in (l for l in gold.splitlines() if "|" in l):
        g = [norm(c) for c in line.split("|")]
        best = max((flat[i:i + len(g)] for i in range(len(flat))), key=lambda r: sum(a == b for a, b in zip(g, r)), default=[])
        for j, c in enumerate(g):
            total += 1
            if j < len(best) and best[j] == c: ok += 1
            else: wrong.append((c, best[j] if j < len(best) else None))
    return ok, total, wrong

def measure(name, gold, got):
    reference, full = gold, got
    if name == CHART: gold, got = [layout_free(t) for t in gold], [layout_free(t) for t in got]
    out = {"exact": error_rates("\n".join(gold), "\n".join(got)), "without_accents": error_rates(plain("\n".join(gold)), plain("\n".join(got)))}
    if name == CHART: out["cells"] = cells(reference[0], full[0])
    numbers = lambda t: sorted(re.findall(r"\d+(?:[.,]\d+)?", t))
    out["numbers_identical"] = numbers("\n".join(gold)) == numbers("\n".join(got))
    return out

def show(label, name, m):
    print(f"{label:<14} {name[:22]:<22} CER {m['exact']['cer']:.2%} WER {m['exact']['wer']:.2%} | without accents CER {m['without_accents']['cer']:.2%} | numbers identical {m['numbers_identical']}"
          + (f" | cells {m['cells'][0]}/{m['cells'][1]} {m['cells'][2]}" if "cells" in m else ""), flush=True)

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--runs", type=int, default=2); ap.add_argument("--rescore", help="score the saved texts of a previous result again, without a request"); a = ap.parse_args()
    gold = {k: v for k, v in json.loads((HERE / "gold/ocr_gold.json").read_text(encoding="utf-8")).items() if not k.startswith("_")}
    report = {"model": MODEL, "tesseract": {}, "runs": []}
    for name, g in gold.items():
        saved = HERE / "tesseract" if name == CHART else parse.OCR       # the bot uses the vision model's reading of the chart
        report["tesseract"][name] = measure(name, g, (saved / f"{name}.txt").read_text(encoding="utf-8").split("\f")); show("Tesseract", name, report["tesseract"][name])
    if a.rescore:
        for i, old in enumerate(json.loads(Path(a.rescore).read_text(encoding="utf-8"))["runs"], 1):
            report["runs"].append({n: r | measure(n, gold[n], r["text"]) for n, r in old.items()})
            for n, m in report["runs"][-1].items(): show(f"saved run {i}", n, m)
    for i in range(a.runs):
        run = {}
        for name, g in gold.items():
            got = [read(image, PROMPTS[name]) for image in pages(name)]
            run[name] = measure(name, g, [t for t, _, _ in got]) | {"text": [t for t, _, _ in got], "seconds": [s for _, s, _ in got], "usage": [u for _, _, u in got]}
            show(f"{MODEL.split('/')[-1]} {i + 1}", name, run[name]); print("   seconds", run[name]["seconds"], "tokens", [(u["prompt_tokens"], u["completion_tokens"]) for u in run[name]["usage"]])
        report["runs"].append(run)
        (ROOT / "results").mkdir(exist_ok=True); (ROOT / "results/vlm_comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

if __name__ == "__main__": main()
