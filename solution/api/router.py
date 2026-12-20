"""Choose where the answer comes from. Rules only: no model call, so it is fast, free and works offline.

route(question) -> sql | docs | hybrid | unsure.   unsure = try the database, then the documents.
"""
import re
from rapidfuzz import fuzz
from guardrails.input import plain

ME = r"\b(je|j'ai|ai-je|j|mon|ma|mes|me|moi|puis-je|i|my|me|mine|am i)\b"
DOCS = r"(politique|policy|procedure|regle|charte|accord|indemnite|allowance|plafond|\bcap\b|rembours|reimburs|hotel|repas|\bmeal|taxi|mutuelle|prevoyance|health insurance|garantie|cotisation|periode d'essai|probation|teletravail|remote work|remote days?|work(ing)? from home|mariage|wedding|marriage|\bpacs\b|naissance|birth of|deces|bereavement|demenagement|moving|maternite|maternity|paternite|paternity|don de jours|donate|titres?-restaurant|meal voucher|prime|bonus de|\bnao\b|mobilite|mobility|harcelement|harassment|signale|report (a|an|harass)|lanceur|whistle|cadeau|gift|mot de passe|password|cle usb|usb|comite|committee|\bcse\b|\bcssct\b|preside|chairs?\b|seminaire|\bcpf\b|badge|buddy|premier jour|first day|onboarding|rapport d'etonnement|urgence|emergency|comment |how (do|can|to)|delai de prevenance|notice|report(er|es)?\b|carry over|\bverse|paye quand|when .*paid|stagiaire|interns?\b|avance|equipement|equipment|etranger|abroad|deconnexion|disconnect|grille|anciennete|seniority|conge sabbatique|sabbatical)"
GENERAL = r"\b(combien|how many|how much|nombre|number of)\b"     # said of both policies and data: decides only when nothing else does
DATA = r"(effectif|headcount|\betp\b|\bfte\b|turnover|taux|\brate\b|moyen|average|repartition|breakdown|par (site|departement|grade|genre|mois|an)\b|per (site|department|grade)|\bby (site|department|grade)|liste|\blist\b|qui (est|sont|dans)|who (is|are|in|will)|reste|left|remaining|solde|balance|en attente|pending|embauche|hired|depart|left the company|salaire|salary|salaries|gagne|earn|mon manager|my manager|e-?mail pro|adresse e-?mail|work e-?mail|mon equipe|my team|absent|inscri|enrol|completion|formations? (ai-je|suivi)|candidat|postes? (ouverts?|pourvus?|vacants?|sont)|open positions|recrutement|time to fill|derniere? (augmentation|entretien)|last (raise|review)|embauches?|employees|salaries|arret maladie|sick)"
HYBRID = [                                  # a personal fact is needed to apply a policy
    r"anciennete|seniority",
    r"(jours?|days?).{0,40}(teletravail|remote|from home)|(teletravail|remote|from home).{0,40}(jours?|days?|combien|how many|droit)",
    r"(periode d'essai|probation)", r"\brtt\b.{0,40}(droit|entitled)|(droit|entitled).{0,40}\brtt\b",
    r"(postuler|apply|mobilite|mobility)", r"(fourchette|bande|band|range).{0,30}(grade|salaire|salary)", r"(droit|entitled|eligible)"]

# "How many remote days can I take?": the person's own row of the remote-days table (by job family), like the French
# "jours de télétravail". Only when no data word is there, so "employees who work remotely" or "my team ... full remote" stay SQL.
REMOTE_DAYS = (r"(jours?|days?)\b.{0,40}(teletravail|telework\w*|remote\w*|from home|\bwfh\b|home office)"
               r"|(teletravail|telework\w*|remote\w*|from home|\bwfh\b|home office).{0,40}\b(jours?|days?)\b")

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

def full_leave_right(question):
    """The person's own total of paid leave for a year, seniority days included: "à combien de jours ai-je droit au total ?".
    Not what is left or taken, not a leave for one event, not RTT, and not the extra days alone."""
    text = plain(question)
    total = re.search(r"\btotal\w*|en tout\b|altogether|all in all|\b(compris|incluant|inclus|avec|comptant|including|included|with|counting|plus)\b.{0,30}(anciennete|seniority)"
                      r"|(anciennete|seniority).{0,12}\b(compris\w*|inclus\w*|included)", text)
    right = re.search(r"\bdroit|entitled|\bget\b|beneficie|par an(nee)?\b|chaque annee|per year|a year|yearly|annuel|anciennete|seniority", text)
    leave = re.search(r"conge|\bcp\b|paid leave|annual leave|vacation|holiday|leave days|days of leave|days off", text)
    extra_only = re.search(r"supplementaire|\bextra\b|additional|en plus\b", text) and not total
    other = re.search(BALANCE + r"|\b(pris|prises?|taken|took|used|utilise\w*|pose|posee?s|demandes?|requests?|requested|acquis|accrued|rtt|equipe|team|maladie|sick|report\w*|carr(y|ied)|teletravail|remote)\b"
                      r"|mariage|wedding|marriage|pacs|naissance|birth|maternit|paternit|parental|adoption|deces|death|bereave|demenag|moving|sabbati|sans solde|unpaid"
                      r"|annee (prochaine|derniere|passee)|(next|last) year|20(?!26)\d\d", text)
    return bool(re.search(ME, text) and leave and right and (total or yearly_right(question)) and not extra_only and not other)

def route(question):
    text = plain(question)
    if needs_balance(question) or yearly_right(question): return "hybrid"
    docs, data = len(set(re.findall(DOCS, text))), len(set(re.findall(DATA, text)))
    if re.search(ME, text) and re.search(REMOTE_DAYS, text) and not data: return "hybrid"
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

ASKING = set("""donne donnez donner moi nous peux peut pouvez tu vous veux voudrais aimerais montre montrez affiche affichez envoie envoyez sort sors stp svp s il te plait merci
bonjour salut hello hi hey please thanks je j ai besoin de des du d le la les l un une quels quelles quel quelle sont est ce c combien et a en pour
give show send get me us i want need would like can could you the a an what are is how many much and of for to see have ok rh hr derniers dernieres latest last current actuels""".split())
FIGURES = set("chiffre chiffres nombre nombres donnee donnees statistique statistiques stats stat indicateurs kpi kpis figure figures number numbers data statistics metrics resultats results".split())
AMOUNT = set("plafond plafonds cap caps montant montants amount amounts limite limites limit limits".split())
WHEN = set("""janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre january february march april may june july august september october november december
mois annee trimestre semestre semaine month year quarter week this cette ce aujourd hui today""".split())

def no_topic(question):
    """"What's the cap?", "Quel est le montant ?": a limit or an amount, without saying of what."""
    words = re.findall(r"[a-z0-9]+", plain(question))
    return bool(set(words) & AMOUNT) and all(w in ASKING or w in AMOUNT for w in words)

def no_subject(question):
    """"Donne-moi les chiffres.", "Can I get the stats for May?": figures asked for, without saying of what."""
    words = re.findall(r"[a-z0-9]+", plain(question))
    if words and all(w in ASKING or w in WHEN for w in words) and re.search(r"\bcombien\b|\bhow (many|much)\b", plain(question)): return True     # "Combien ?"
    return bool(set(words) & FIGURES) and all(w in ASKING or w in FIGURES or w in WHEN or re.fullmatch(r"20\d\d|q[1-4]|t[1-4]", w) for w in words)

def vague(question):
    """A pay question about "the team" without saying whose, or which figure."""
    text = plain(question)
    pay = re.search(r"gagne|salaire|remuneration|paye|earn|salary|paid|make\b", text)
    team = re.search(r"\b(l'equipe|the team|equipe)\b", text) and not re.search(r"(mon|notre|votre|my|our) (equipe|team)|(equipe|team) (de|d'|data|it|rh|support|of|led)\b", text)
    return bool(pay and team)
