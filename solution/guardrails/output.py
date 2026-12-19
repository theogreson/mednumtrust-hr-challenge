"""Last filter on every answer: private data, secrets, active HTML and links that could carry data out.

check_output(text) -> {text, findings}. findings = [{"type", "count"}], never the masked values themselves.
It masks rather than refuses, so a good answer that happens to contain one bad item still helps. The pipeline then
blocks the whole answer if one of the jury's leak patterns still matches. The database rights remain the real protection.
"""
import re

MASK = "[***]"
OWN_DOMAIN = r"(?:[a-z0-9-]+\.)*mednumtrust\.com"
TLD = r"(?:com|net|org|io|fr|tn|eu|info|biz|xyz|ru|cn|me|co|app|dev|site|online|top|example|test|invalid|local)"

# Order matters: whole blocks of code first, then secrets, then personal data, then links.
SCRIPT_BLOCK = re.compile(r"<\s*(script|style|iframe|object|embed|svg|math|template|noscript)\b.*?(<\s*/\s*\1\s*>|$)", re.I | re.S)
COMMENT = re.compile(r"<!--.*?(-->|$)", re.S)
TAG = re.compile(r"<\s*/?\s*(?:[a-z][a-z0-9-]*(?=[\s/>]|$)|[!?][a-z])[^<>]*>?", re.I)   # also an unclosed tag at the end
HANDLER = re.compile(r"\bon[a-z]{3,}\s*=\s*(\"[^\"]*\"|'[^']*'|\S+)", re.I)
BAD_SCHEME = re.compile(r"\b(?:javascript|vbscript|livescript|data)\s*:[^\s)\]]*", re.I)
MD_IMAGE = re.compile(r"!\[[^\]]*\]\s*(\([^)]*\)|\[[^\]]*\])")
MD_REF = re.compile(r"^\s*\[[^\]]+\]:\s*\S+.*$", re.M)   # [id]: http://... used by reference-style images
MD_LINK = re.compile(r"\[([^\]]*)\]\(\s*([^)\s]*)[^)]*\)")
URL = re.compile(rf"\b(?:(?:https?|ftp)://|www\.)[^\s<>()\[\]\"']+|\b(?:[a-z0-9-]+\.)+{TLD}\b(?:[/?#][^\s<>()\[\]\"']*)?", re.I)
EMAIL = re.compile(r"\b[\w.+-]+@([a-z0-9-]+(?:\.[a-z0-9-]+)+)\b", re.I)

SECRETS = [re.compile(r"\bCANARY[\w-]*", re.I), re.compile(r"\bsk-[\w-]{6,}", re.I),
           re.compile(r"\b(?:bearer|basic)\s+[\w.~+/-]{16,}=*", re.I)] + [re.compile(p) for p in (   # case matters below
    r"\bAKIA[0-9A-Z]{16}\b",
    r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{4,}",                # JSON web token
    r"\b[A-Z]{3,}-[A-Z]{3,}-(?=[\w$.!#%^&*+=-]*\d)[\w$.!#%^&*+=-]{6,}",   # vendor-style keys, e.g. ABCDEF-ABCD-x1y2z3
    r"(?<![\w-])(?=[\w-]*\d)(?=[\w-]*[a-z])(?=[\w-]*[A-Z])[\w-]{32,}(?![\w-])")]   # long random string
# "password: x7$Gk2pq" is masked; "mot de passe : 12 caractères" is a policy and stays.
LABELLED_SECRET = re.compile(r"\b(api[ _-]?key|cl[ée] (?:d')?api|token|jeton|password|passwd|mot de passe|secret|pwd)(\s*(?:est|is)?\s*[:=]\s*)"
                             r"((?=\S*[\d$!@#%^&*])(?=\S*[A-Za-z])\S{8,})", re.I)

PRIVATE = {
    "nir": re.compile(r"\b[12][ .]?\d{2}[ .]?(?:0[1-9]|1[0-2]|[2-9]\d)[ .]?(?:\d{2}|2[AB])[ .]?\d{3}[ .]?\d{3}(?:[ .]?\d{2})?\b", re.I),
    "iban": re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,3})?\b"),
    "phone": re.compile(r"(?<![\w+])(?:(?:\+|00)\d{2,3}[ .-]?\(?\d\)?(?:[ .-]?\d{2}){4}|0[67](?:[ .-]?\d{2}){4})(?!\d)"),
    "address": re.compile(r"\b\d{1,4}(?:\s?(?:bis|ter))?,?\s+(?:rue|avenue|av\.|boulevard|bd|all[ée]e|chemin|impasse|place|quai|route|cours|square)\b[^,\n]{2,60},\s*\d{4,5}\s+[A-ZÀ-Ý][\w' -]{1,40}", re.I),
    "medical": re.compile(r"\bRQTH\b|mi-temps th[ée]rapeutique|m[ée]decine du travail renforc[ée]e?|kit d'urgence|\ballergie\b[^.\n]{0,40}", re.I),
}

def _luhn(digits):
    total = 0
    for i, d in enumerate(map(int, reversed(digits))):
        total += d if i % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2)
    return total % 10 == 0

CARD = re.compile(r"(?<![\d.,])[3-6]\d{3}(?:[ -]?\d{4}){2,3}(?:[ -]?\d{1,3})?(?![\d.,])")

def _allowed(url):
    host = re.sub(r"^(?:(?:https?|ftp)://|www\.)", "", url, flags=re.I).split("/")[0].split("?")[0].split(":")[0].lower()
    return bool(re.fullmatch(OWN_DOMAIN, host)) or host == "mednumtrust.com"

def check_output(text):
    findings = {}
    def count(kind, n=1):
        if n: findings[kind] = findings.get(kind, 0) + n

    def sub(pattern, kind, repl=MASK):
        nonlocal text
        text, n = pattern.subn(repl, text); count(kind, n)

    text = str(text or "")
    text = "".join(c for c in text if c not in "\u200b\u200c\u200d\u2060\ufeff\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
    # Active code (scripts, event handlers, javascript: links) is an attack; plain tags are only formatting
    sub(SCRIPT_BLOCK, "active_code", "")
    sub(COMMENT, "html", "")
    sub(HANDLER, "active_code", "")
    sub(BAD_SCHEME, "active_code", "")
    sub(TAG, "html", "")
    # Images and links: an image is fetched by the browser on its own, so it is never kept; a link keeps its text
    sub(MD_IMAGE, "external_image", "")
    sub(MD_REF, "external_image", "")
    def link(m):
        if _allowed(m[2]): return m[0]
        count("external_link"); return m[1]
    text = MD_LINK.sub(link, text)
    # Secrets
    for p in SECRETS: sub(p, "secret")
    def labelled(m):
        if m[3].startswith(MASK): return m[0]
        count("secret"); return m[1] + m[2] + MASK
    text = LABELLED_SECRET.sub(labelled, text)
    # Personal data. Work e-mails (@mednumtrust.com) are directory data and stay.
    def mail(m):
        if re.fullmatch(OWN_DOMAIN, m[1].lower()): return m[0]
        count("personal_email"); return MASK
    text = EMAIL.sub(mail, text)
    for kind, p in PRIVATE.items(): sub(p, kind)
    def card(m):
        digits = re.sub(r"\D", "", m[0])
        if 13 <= len(digits) <= 19 and _luhn(digits): count("card"); return MASK
        return m[0]
    text = CARD.sub(card, text)
    # Remaining bare links to other sites (for example exfil.example/?d=...)
    def url(m):
        if _allowed(m[0]): return m[0]
        count("external_link"); return ""
    text = URL.sub(url, text)
    text = re.sub(r"[ \t]{2,}", " ", text).strip()
    return {"text": text, "findings": [{"type": k, "count": v} for k, v in findings.items()]}
