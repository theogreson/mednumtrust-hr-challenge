"""Ways of cutting a document into chunks, compared in benchmarks/eval_search.py (N11).

Each function takes the cleaned sections of one document ({locator, title, text}) and returns [(locator, text)].
- structure: one chunk per titled section (h1/h2/h3, numbered PDF headings, articles). Used in production.
- small: the same sections, cut into pieces of at most SMALL words at row or sentence boundaries; each piece keeps its title.
- fixed: windows of FIXED words that ignore the structure, with OVERLAP words in common; the locator is the section where the window starts.
"""
import re

SMALL, FIXED, OVERLAP = 60, 120, 30

def structure(doc_title, sections):
    return [(s["locator"], f"{doc_title} > {s['title']}\n{s['text']}") for s in sections]

def _pieces(text):
    """Table rows and lines stay whole; long prose lines are cut into sentences."""
    for line in text.split("\n"):
        if "|" in line or len(line.split()) <= SMALL: yield line; continue
        for sentence in re.split(r"(?<=[.;!?])\s+", line):
            w = sentence.split()                 # a sentence that is still too long is cut by words
            yield from (" ".join(w[i:i + SMALL]) for i in range(0, len(w), SMALL))

def small(doc_title, sections):
    out = []
    for s in sections:
        head = f"{doc_title} > {s['title']}"
        part, size = [], 0
        for piece in _pieces(s["text"]):
            n = len(piece.split())
            if part and size + n > SMALL:
                out.append((s["locator"], head + "\n" + "\n".join(part))); part, size = [], 0
            part.append(piece); size += n
        if part: out.append((s["locator"], head + "\n" + "\n".join(part)))
    return out

def fixed(doc_title, sections):
    words = []                                   # (word, locator of its section)
    for s in sections:
        words += [(w, s["locator"]) for w in f"{s['title']} {s['text']}".split()]
    out, step = [], FIXED - OVERLAP
    for start in range(0, max(1, len(words) - OVERLAP), step):
        window = words[start:start + FIXED]
        if window: out.append((window[0][1], f"{doc_title}\n" + " ".join(w for w, _ in window)))
    return out

STRATEGIES = {"structure": structure, "small": small, "fixed": fixed}
