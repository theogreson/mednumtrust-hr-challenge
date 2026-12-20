"""French or English? Word counting, plus three signs of French: accents, elisions (l', qu') and inversions (peut-on, reste-t-il)."""
import re
EN = set("the and you your how many what which who is are of for with have has do does i my me can when where why please show list give in on we our active employees leave days year much get am any there hello hi hey good morning thanks thank bye".split())
FR = set("le la les et vous votre combien quel quelle quels quelles qui est sont de des du pour avec ai je mon ma mes peux puis quand où pourquoi montre liste donne dans sur nous nos jours an année en une un reste congés salariés y".split())

INVERSION = r"(?<=[a-zà-ÿ])-(?:t-)?(?:on|je|tu|ils?|elles?|nous|vous|ce)\b"        # the "on" of "peut-on" is not the English word

def detect(text):
    text = text.lower().replace("’", "'")
    signs = len(re.findall(INVERSION, text)) + len(re.findall(r"\b(?:[ljdnscmt]|qu)'(?=[a-zà-ÿ])", text))
    # One point for accents, however many: an English question can hold a French name.
    signs += bool(re.search(r"[àâçéèêëîïôûùüœ]", text))
    words = re.findall(r"[a-zà-ÿœ]+", re.sub(INVERSION, " ", text))
    en, fr = sum(w in EN for w in words), sum(w in FR for w in words) + signs
    return "en" if en > fr else "fr"
