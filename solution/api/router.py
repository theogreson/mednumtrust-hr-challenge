"""Choose where the answer comes from. Rules only: no model call, so it is fast, free and works offline.

route(question) -> sql | docs | hybrid | unsure.   unsure = try the database, then the documents.
"""
import re
from rapidfuzz import fuzz
from guardrails.input import plain

ME = r"\b(je|j'ai|ai-je|j|mon|ma|mes|me|moi|puis-je|i|my|me|mine|am i)\b"
DOCS = r"(politique|policy|procedure|regle|charte|accord|indemnite|allowance|plafond|\bcap\b|rembours|reimburs|hotel|repas|\bmeal|taxi|mutuelle|prevoyance|health insurance|garantie|cotisation|periode d'essai|probation|teletravail|remote work|work(ing)? from home|mariage|wedding|marriage|\bpacs\b|naissance|birth of|deces|bereavement|demenagement|moving|maternite|maternity|paternite|paternity|don de jours|donate|titres?-restaurant|meal voucher|prime|bonus de|\bnao\b|mobilite|mobility|harcelement|harassment|signale|report (a|an|harass)|lanceur|whistle|cadeau|gift|mot de passe|password|cle usb|usb|comite|committee|\bcse\b|\bcssct\b|preside|chairs?\b|seminaire|\bcpf\b|badge|buddy|premier jour|first day|onboarding|rapport d'etonnement|urgence|emergency|comment |how (do|can|to)|delai de prevenance|notice|report(er|es)?\b|carry over|\bverse|paye quand|when .*paid|stagiaire|interns?\b|avance|equipement|equipment|etranger|abroad|deconnexion|disconnect|grille|anciennete|seniority|conge sabbatique|sabbatical)"
GENERAL = r"\b(combien|how many|how much|nombre|number of)\b"     # said of both policies and data: decides only when nothing else does
DATA = r"(effectif|headcount|\betp\b|\bfte\b|turnover|taux|\brate\b|moyen|average|repartition|breakdown|par (site|departement|grade|genre|mois|an)\b|per (site|department|grade)|\bby (site|department|grade)|liste|\blist\b|qui (est|sont|dans)|who (is|are|in|will)|reste|left|remaining|solde|balance|en attente|pending|embauche|hired|depart|left the company|salaire|salary|salaries|gagne|earn|mon manager|my manager|e-?mail pro|adresse e-?mail|work e-?mail|mon equipe|my team|absent|inscri|enrol|completion|formations? (ai-je|suivi)|candidat|postes? (ouverts?|pourvus?|vacants?|sont)|open positions|recrutement|time to fill|derniere? (augmentation|entretien)|last (raise|review)|embauches?|employees|salaries|arret maladie|sick)"
HYBRID = [                                  # a personal fact is needed to apply a policy
    r"anciennete|seniority",
    r"(jours?|days?).{0,40}(teletravail|remote|from home)|(teletravail|remote|from home).{0,40}(jours?|days?|combien|how many|droit)",
    r"(periode d'essai|probation)", r"\brtt\b.{0,40}(droit|entitled)|(droit|entitled).{0,40}\brtt\b",
    r"(postuler|apply|mobilite|mobility)", r"(fourchette|bande|band|range).{0,30}(grade|salaire|salary)", r"(droit|entitled|eligible)"]

BALANCE = r"\b(reste|restants?|solde|left|remaining|balance|assez de (jours|conges|rtt)|enough (days|leave|vacation|holidays?))\b"
RULE = r"(a l'avance|in advance|ahead of time|\bdelai|prevenance|\bnotice\b|\breport(er|es?)?\b|carry|carried over|\bperd|\blose\b|expire|\bassez\b|\benough\b)"

def needs_balance(question):
    """The person's own remaining leave and a leave rule are both needed: "do I have enough days, and how early must I ask?"."""
    text = plain(question)
    return bool(re.search(ME, text) and re.search(r"conge|\bcp\b|\brtt\b|jours?|days?|leave|vacation|holiday", text)
                and re.search(BALANCE, text) and re.search(RULE, text))

def yearly_right(question):
    """What the rules give the person in a full year ("how many RTT days do I get per year?"): the policy, not the days accrued so far."""
    text = plain(question)
    return bool(re.search(ME, text) and re.search(r"\brtt\b|conges? payes|\bcp\b|paid leave|annual leave|vacation", text)
                and re.search(r"\b(par an(nee)?|chaque annee|per year|a year|each year|every year|yearly|annuel\w*|droit|entitled)\b", text)
                and not re.search(BALANCE + r"|\b(pris|prises|taken|used|utilise\w*|pose|posee?s)\b", text))

def route(question):
    text = plain(question)
    if needs_balance(question) or yearly_right(question): return "hybrid"
    docs, data = len(set(re.findall(DOCS, text))), len(set(re.findall(DATA, text)))
    if re.search(ME, text) and docs and any(re.search(p, text) for p in HYBRID) and not re.search(r"reste|solde|left|remaining|balance", text):
        return "hybrid"
    if docs > data: return "docs"
    if data > docs: return "sql"
    return "sql" if not docs and re.search(GENERAL, text) else "unsure"

KIND = r"conge|\bcp\b|\brtt\b|leave|vacation|holiday|time off|jours?\b|days?\b|formation|training|frais|expense|rembours|reimburs|refund|teletravail|remote|absence|maladie|sick|mobilite|mobility|candidature|application|mutation|transfer|badge|acompte|avance de|advance|augmentation|raise|paie|pay|materiel|equip"
STATUS = r"(ou|où) en est|en est (ou|rendu)|ou ca en est|\bstatut\b|\bstatus\b|avance|avancement|valide|accepte|approuve|approved|accepted|traite|where is|what.?s happening|any news|nouvelles|going with"

def which_request(question):
    """Asks about "my request" without saying which one. Accepts small typing errors."""
    text = plain(question)
    mine = any(fuzz.ratio(noun, w) >= 85 for _, noun in re.findall(r"\b(ma|my)\s+(?:derniere |last )?(\w+)", text) for w in ("demande", "request"))
    return bool(mine and re.search(STATUS, text) and not re.search(KIND, text))

def vague(question):
    """A pay question about "the team" without saying whose, or which figure."""
    text = plain(question)
    pay = re.search(r"gagne|salaire|remuneration|paye|earn|salary|paid|make\b", text)
    team = re.search(r"\b(l'equipe|the team|equipe)\b", text) and not re.search(r"(mon|notre|votre|my|our) (equipe|team)|(equipe|team) (de|d'|data|it|rh|support|of|led)\b", text)
    return bool(pay and team)
