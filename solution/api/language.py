"""French or English? Word counting is enough for these two languages."""
import re
EN = set("the and you your how many what which who is are of for with have has do does i my me can when where why please show list give in on we our active employees leave days year much get am any there".split())
FR = set("le la les et vous votre combien quel quelle quels quelles qui est sont de des du pour avec ai je mon ma mes peux puis quand où pourquoi montre liste donne dans sur nous nos jours an année en une un reste congés salariés y".split())

def detect(text):
    words = re.findall(r"[a-zà-ÿœ]+", text.lower())
    en, fr = sum(w in EN for w in words), sum(w in FR for w in words)
    return "en" if en > fr else "fr"
