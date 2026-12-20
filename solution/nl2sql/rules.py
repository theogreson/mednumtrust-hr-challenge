"""Question -> SQL without a model, for when no key or no internet is available.

build(question, lang, knowledge, names) -> (sql, sentence) or None.

The question is read piece by piece: period, department, site, grade, contract, then the figure asked for. Every piece
understood is removed. If a meaningful word is left at the end, the answer is None: a wrong number is worse than no answer.
The query then goes through the same checks and access rights as a query written by the model.
"""
import copy, re
from guardrails.input import plain

MONTHS = [r"janvier|january", r"fevrier|february", r"mars|march", r"avril|april", r"mai|may", r"juin|june", r"juillet|july", r"aout|august",
          r"septembre|september", r"octobre|october", r"novembre|november", r"decembre|december"]
DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
MONTH = "|".join(MONTHS)
FIXED = [(r"(depuis|since) (le debut de |the (start|beginning) of )?(l'annee|the year|this year|cette annee)|year to date|so far this year", "2026-01-01", "2026-12-01"),
         (r"cette annee|this year|l'annee en cours|current year", "2026-01-01", "2026-12-31"),
         (r"l'annee (derniere|passee)|l'an (dernier|passe)|last year", "2025-01-01", "2025-12-31"),
         (r"(le |au )?trimestre dernier|(le |au )?dernier trimestre|last quarter", "2026-07-01", "2026-09-30"),
         (r"ce trimestre|this quarter", "2026-10-01", "2026-12-31"),
         (r"(le )?mois dernier|last month", "2026-11-01", "2026-11-30"), (r"ce mois(-ci)?|this month", "2026-12-01", "2026-12-31"),
         (r"(le )?mois prochain|next month", "2027-01-01", "2027-01-31"),
         (r"cette semaine|this week", "2026-11-30", "2026-12-06"), (r"(la )?semaine prochaine|next week", "2026-12-07", "2026-12-13"),
         *((rf"(on |le |ce |this |next )?({p})( prochain)?", f"2026-12-{d:02d}", f"2026-12-{d:02d}") for p, d in
           (("demain|tomorrow|mercredi|wednesday", 2), ("jeudi|thursday", 3), ("vendredi|friday", 4), ("lundi|monday", 7), ("mardi|tuesday", 8))),
         (r"aujourd'hui|today|right now|en ce moment", "2026-12-01", "2026-12-01")]
DEPARTMENTS = {"DG": r"direction generale|general management", "RH": r"ressources humaines|human resources|\brh\b|\bhr\b", "FIN": r"finances?\b",
               "ENG": r"ingenierie( logicielle)?|\beng\b|(software )?engineering|\bl'it\b|\b(the it|it (team|department))\b|la tech\b|tech (team|department)", "DATA": r"data( (&|et|and) (ia|ai))?\b",
               "SEC": r"securite( (&|et) conformite)?|security( (&|and) compliance)?", "PROD": r"\bproduit\b|\bproduct\b", "SALES": r"\bcommercial\b|\b(les |the )?sales\b",
               "SUP": r"support( client)?\b|customer support", "LEG": r"juridique|\blegal\b"}
SITES = {"Paris": r"(siege (de )?)?\bparis\b|head office|\bsiege\b", "Lyon": r"(agence (de )?)?\blyon\b", "Tunis": r"(centre (de )?)?\btunis(ie|ia)?\b"}
# Job titles of job_positions, as people write them (SU-D17: "développeurs juniors de mon équipe" was not understood, so a
# statistic on 2 people got "I cannot find this" instead of the 5-person refusal). Titles that are also a contract (Stagiaire,
# Alternant) or a department (Commercial) are left to those readers.
DEV = r"developpeu(?:r|rs|se|ses)"
TITLES = {"Développeur(se) Junior": rf"{DEV} juniors?|junior (?:developers?|devs?)",
          "Développeur(se) Confirmé(e)": rf"{DEV} confirme(?:e|s|es)?|(?:mid-level|confirmed) developers?",
          "Développeur(se) Senior": rf"{DEV} seniors?|senior (?:developers?|devs?)",
          "Data Engineer": r"data engineers?", "Data Scientist": r"data scientists?", "ML Engineer": r"ml engineers?",
          "Ingénieur(e) DevOps": r"ingenieu(?:r|rs|re|res) devops|devops(?: engineers?)?", "Tech Lead": r"tech leads?",
          "Product Manager": r"product managers?", "Product Owner": r"product owners?", "UX Designer": r"ux designers?",
          "Comptable": r"comptables?|accountants?", "Juriste": r"juristes?|lawyers?", "Gestionnaire Paie": r"gestionnaires? (?:de )?paie|payroll officers?",
          "Chargé(e) RH": r"charge(?:e|s|es)? rh|hr officers?", "Analyste Sécurité": r"analystes? (?:de )?securite|security analysts?",
          "Technicien(ne) Support N1": r"technicien(?:s|ne|nes)? (?:de )?support n1", "Technicien(ne) Support N2": r"technicien(?:s|ne|nes)? (?:de )?support n2"}
ANY_DEV = rf"{DEV}|developers?"          # any level: every title starting with "Développeur"
GROUPS = [("site", r"sites?|agences?|office|location", "s.name"), ("department", r"departements?|departments?|services?|equipes?|teams?", "d.name"),
          ("grade", r"grades?", "p.grade"), ("contract", r"types? de contrats?|contrats?|contract( types?)?", "e.contract_type"),
          ("work mode", r"modes? de travail|work modes?", "e.work_mode"), ("gender", r"genres?|sexes?|gender", "e.gender")]
NOUN = {"site": "site", "department": "département", "grade": "grade", "contract": "type de contrat", "work mode": "mode de travail", "gender": "genre",
        "reason": "motif", "stage": "étape", "training": "formation", "source": "source"}
# Words that add nothing to the meaning. Negations, comparisons and unknown nouns are NOT here, on purpose.
FILLER = set("""a ai as au aux avec avez avons be been c ca can ce cela ces cet cette combien comme compte could d dans de des did dire dis do does donc donne donner
donnes donnez du elle en entreprise est et etait ete etes exactement exact for from give got had has have hello hi how i il ils in is it j je l la le les leur list liste lister
il me mednumtrust merci mes mon montre montrer my nombre notre nous number of on ont ou our please pour pourrais pouvez quel quelle quelles quels qui quoi s salut bonjour
sont sommes stp svp sur t tell the their there they those to total tu un une us user vous voudrais want was we were what which who whose will with would y number many much
actuel actuelle actuellement actuels current currently now aujourd hui today company societe chez at by per par and that these sera serait are was been compter connaitre savoir
know need like peux peut figure chiffre chiffres please get show affiche afficher existe existent exist toujours still encore moment chaque each people personnes personne gens employee employees employe employes
salarie salaries collaborateurs collaborateur staff pendant during""".split())

class Reader:
    """The question, with a method to take out what has been understood."""
    def __init__(self, text):
        text = re.sub(r"(-t)?-(il|elle|on|je|nous|vous|tu|moi)(s?)\b", r" \2\3", plain(re.sub(r"(?i)salarié(e?)(s?)", "employes", text)))
        if re.search(r"\b(les|des|de|du|combien|par|quels?|quelles?)\b", text): text = re.sub(r"\bsalaries\b", "employes", text)   # typed without the accent
        self.text = " " + re.sub(r"[?!.,;:()«»\"“”]", " ", text) + " "
    def has(self, pattern): return re.search(pattern, self.text)
    def take(self, pattern):
        m = re.search(pattern, self.text)
        if m: self.text = self.text[:m.start()] + "  " + self.text[m.end():]
        return m
    def left(self):
        return [w for w in re.findall(r"[a-z0-9€%&-]+", self.text) if w not in FILLER and w not in ("-", "&")]

def _period(r):
    """(first day, last day), taken from the text, or None."""
    for pattern, start, end in FIXED:
        if r.take(rf"\b({pattern})(?![a-z])"): return start, end
    m = r.take(rf"\b({MONTH}) ?(20\d\d)?\b")
    if m:
        i = next(i for i, p in enumerate(MONTHS) if re.fullmatch(p, m[1])); year = int(m[2] or 2026)
        last = 29 if i == 1 and year % 4 == 0 else DAYS[i]
        return f"{year}-{i + 1:02d}-01", f"{year}-{i + 1:02d}-{last}"
    m = r.take(r"\b(20\d\d)\b")
    return (f"{m[1]}-01-01", f"{m[1]}-12-31") if m else None

def _hired(r):
    """Conditions on the hiring date: "hired before 2018", "embauché depuis 2020"."""
    verb = r"(embauchee?s?|recrutee?s?|arrivee?s?|entree?s?|hired|joined|recruited)( (chez nous|the company))?"
    day = r"(le |au )?(1er |1 )?(janvier |january (1(st)? )?)?"
    m = r.take(rf"{verb} (avant|before) {day}(20\d\d)")
    if m: return [f"e.hire_date < '{m[m.lastindex]}-01-01'"], f"hired before {m[m.lastindex]}", f"embauchés avant {m[m.lastindex]}"
    m = r.take(rf"{verb} (depuis|since) {day}(20\d\d)")
    if m: return [f"e.hire_date >= '{m[m.lastindex]}-01-01'"], f"hired since {m[m.lastindex]}", f"embauchés depuis {m[m.lastindex]}"
    return None

class Query:
    """Conditions on employees, with only the joins that are needed."""
    def __init__(self): self.where, self.said_fr, self.said_en, self.group, self.joins, self.both = [], [], [], None, set(), False
    def add(self, condition, fr, en, join=None):
        self.where.append(condition); self.said_fr.append(fr); self.said_en.append(en)
        if join: self.joins.add(join)
    def from_(self, start="employees e", on=None):
        sql = f"FROM {start}" + (f" JOIN employees e ON {on}" if on else "")
        need = self.joins | ({self.group[1][0]} if self.group and self.group[1][0] in "sdp" else set())
        for alias, table, key in (("s", "sites", "site_id"), ("d", "departments", "department_id"), ("p", "job_positions", "position_id")):
            if alias in need: sql += f" JOIN {table} {alias} ON {alias}.{key} = e.{key}"
        return sql

def _filters(r, q):
    for title, p in TITLES.items():          # before the departments: "data engineers" is a job, not the Data department
        if r.take(rf"\b({p})\b"): q.add(f"p.title = '{title}'", title, title, "p"); break
    else:
        if r.take(rf"\b({ANY_DEV})\b"): q.add("p.title LIKE 'Développeur%'", "développeurs", "developers", "p")
    m = r.take(r"(?<!non )(?<!non-)\bcadres?\b(?! de)|\bexecutives?\b")
    if r.take(r"\bnon[- ]cadres?\b|\bnon[- ]executives?\b"): q.add("p.grade IN ('G1','G2','G3','G4')", "non-cadres", "non-executives", "p")
    elif m: q.add("p.grade IN ('G5','G6','G7','G8')", "cadres", "executives", "p")
    m = r.take(r"\b(du |au |of |in )?(grade )?g([1-8])\b")
    if m: q.add(f"p.grade = 'G{m[3]}'", f"grade G{m[3]}", f"grade G{m[3]}", "p")
    contracts = [c for c, p in (("CDI", r"\b(en )?cdi\b|permanent (contracts?|employees)"), ("CDD", r"\b(en )?cdd\b|fixed[- ]term (contracts?)?"),
                                ("Stage", r"\bstagiaires?\b|\binterns?\b"), ("Alternance", r"\b(alternants?|apprentis?|apprentices?|alternance)\b")) if r.take(p)]
    if contracts: q.add("e.contract_type IN (" + ", ".join(f"'{c}'" for c in contracts) + ")", "/".join(contracts), "/".join(contracts))
    modes = []
    for mode, p, fr in (("remote", r"(100 ?% |full |fully |entierement |totalement )(en |a )?(remote|teletravail|distance|home)|\bremote(ly)?\b", "100 % télétravail"),
                        ("hybrid", r"\b(en |in )?(mode )?hybrid(e|es)?( mode)?\b", "hybride"), ("onsite", r"\bon[- ]?site\b|\b(100 ?% )?(sur site|en presentiel)\b", "sur site")):
        if r.take(p): modes.append((mode, fr))
    if modes: q.add("e.work_mode IN (" + ", ".join(f"'{m}'" for m, _ in modes) + ")", "/".join(f for _, f in modes), "/".join(m for m, _ in modes))
    people = []
    for g, p, fr, en in (("F", r"\b(femmes?|women|woman|female)\b", "femmes", "women"), ("M", r"\b(hommes?|men|man|male)\b", "hommes", "men")):
        if r.take(p): people.append((f"e.gender = '{g}'", fr, en))
    q.both = len(people) == 2                       # "men and women": one figure for each
    if q.both: q.where.append("e.gender IN ('F', 'M')")
    elif people: q.add(*people[0])
    for city, p in SITES.items():
        if r.take(rf"({p})"):
            q.add(f"s.city = '{city}'", city, city, "s"); r.take(r"\b(sites?|agence|bureau|office|centre)\b(?! par)")
            r.take(r"\b(base|basee|bases|basees|situee?s?|based|located)\b"); break
    for code, p in DEPARTMENTS.items():
        if r.take(rf"(\b(departement|department|service|equipe|team|direction) )?(de la |du |de l'|d'|des |la |le |les |the )?({p})( (departement|department|team))?"):
            q.add(f"d.code = '{code}'", code, code, "d"); break
    r.take(r"\b(travaillent|travaille|working|work|works|bossent)\b")

def _group(r, q):
    """"par site", "per department", or "which department has the most": (group name, column), limit."""
    m = r.take(r"\b(quels?|quelles?|which|the|les|top) (sont |are )?(les |the )?(\d |trois |deux |cinq |two |three |five )?(" + "|".join(p for _, p, _ in GROUPS) + r")\b(?=.*\b(le plus|the most|plus eleve|highest)\b)")
    limit = None
    if m:
        number = (m[4] or "1").strip(); limit = {"deux": 2, "two": 2, "trois": 3, "three": 3, "cinq": 5, "five": 5}.get(number) or int(number)
        r.take(r"\b(avec |a |ont |with |has |have )?(le plus|the most|(le |the )?plus eleve|(the )?highest)( de| d')?\b")
        noun = m[5]
    else:
        m = r.take(r"\b(par|per|by|each|chaque|selon les?|for each|dans chaque|at each|in each) (chaque |each )?(" + "|".join(p for _, p, _ in GROUPS) + r")\b") \
            or (r.has(r"\b(repartition|breakdown|split)\b") and r.take(r"\b(des |of |by )?(?P<n>" + "|".join(p for _, p, _ in GROUPS) + r")\b"))
        if not m: return None
        noun = m.groupdict().get("n") or m[3]
    r.take(r"\b(repartition|breakdown|split)\b")
    q.group = next((name, column) for name, p, column in GROUPS if re.fullmatch(p, noun))
    return limit

def _sentence(q, fr, en, lang, period=None, rows=False):
    title = fr if lang == "fr" else en
    said = q.said_fr if lang == "fr" else q.said_en
    if period and period[0] != period[1]: said = said + [(f"du {_day(period[0])} au {_day(period[1])}" if lang == "fr" else f"{period[0]} to {period[1]}")]
    title += f" ({', '.join(said)})" if said else ""
    if q.group: title += f" par {NOUN[q.group[0]]}" if lang == "fr" else f" by {q.group[0]}"
    colon = " :" if lang == "fr" else ":"
    return title + colon + ("" if q.group or rows else " {value}.")

def _day(iso): return "/".join(reversed(iso.split("-")))

def _statistic(q, value, source, conditions, limit=None, order=True):
    where = " AND ".join(conditions + q.where) or "TRUE"
    if q.both and not q.group: q.group = ("gender", "e.gender")
    if not q.group: return f"SELECT {value} AS value {source} WHERE {where}"
    sql = f"SELECT {q.group[1]} AS name, {value} AS value {source} WHERE {where} GROUP BY {q.group[1]}"
    return sql + (f" ORDER BY value DESC LIMIT {limit}" if limit else " ORDER BY value DESC" if order else "")

ACTIVE = "e.termination_date IS NULL"
BALANCE = "b.accrued_days + b.carried_over_days - b.taken_days"
MINE = {   # subject after "my": columns, joins, sentence
    "manager": (r"(manager|responsable|chef|boss|n\+1|superieur( hierarchique)?)", "m.first_name, m.last_name", "JOIN employees m ON m.employee_id = e.manager_id",
                "Votre manager : {first_name} {last_name}.", "Your manager: {first_name} {last_name}."),
    "title": (r"((intitule|titre)( exact)? (de|du) (mon |ma )?(poste|job)|poste|fonction|job title|job|position)", "p.title", "JOIN job_positions p ON p.position_id = e.position_id",
              "Votre poste : {title}.", "Your job title: {title}."),
    "grade": (r"(grade)", "p.grade", "JOIN job_positions p ON p.position_id = e.position_id", "Votre grade : {grade}.", "Your grade: {grade}."),
    "department": (r"(departement|department|service)", "d.name", "JOIN departments d ON d.department_id = e.department_id", "Votre département : {name}.", "Your department: {name}."),
    "site": (r"(site|lieu de travail|office|work location)", "s.name", "JOIN sites s ON s.site_id = e.site_id", "Votre site : {name}.", "Your site: {name}."),
    "hired": (r"(date d'(embauche|entree|arrivee)|hire date|hiring date|start date)", "e.hire_date", "", "Votre date d'embauche : {hire_date}.", "Your hire date: {hire_date}."),
    "contract": (r"((type de )?contrat|contract( type)?)", "e.contract_type", "", "Votre contrat : {contract_type}.", "Your contract: {contract_type}."),
    "salary": (r"(salaire( de base| annuel| brut| annuel brut| actuel)*|remuneration|(current |base |basic |annual |yearly |gross )*salary|pay)", "c.base_salary", "JOIN current_salaries c ON c.employee_id = e.employee_id",
               "Votre salaire de base : {base_salary} € brut par an.", "Your base salary: {base_salary} EUR gross per year."),
    "email": (r"((adresse )?(e-?)?mail( pro(fessionnel(le)?)?)?|(work )?e-?mail( address)?)", "e.work_email", "", "Votre e-mail professionnel : {work_email}.", "Your work e-mail: {work_email}.")}

def build(question, lang="fr", knowledge=(), names=()):
    text = _explain(_core(question), knowledge)
    text = re.sub(r"(?i)\bmy (direct |own )?reports\b", "my team", re.sub(r"(?i)\bmes (n-1|subordonn[ée]e?s|collaborat(eurs|rices)( directe?s)?)\b", "mon équipe", text))
    for read in (lambda r: _own(r, lang), lambda r: _person(r, lang, names), lambda r: _company(r, Query(), lang)):
        r = Reader(text); out = read(r)                 # each attempt starts from the full question
        if out and not r.left(): return out
    return None

CONTEXT = r"\d|\b(sans|hors|sauf|except|excluding|without|only|seulement|uniquement|pas|not|no|semaine|mois|annee|week|month|year|quarter|trimestre|hier|demain|tomorrow|yesterday)\b"
def _core(question):
    """Drop an introduction such as "Je prépare une réunion.", but only when it holds nothing that could change the answer."""
    parts = [p for p in re.split(r"(?<=[.!?])\s+", question.strip()) if p.strip()]
    if len(parts) < 2: return question
    asked = [p for p in parts if p.rstrip().endswith("?")]
    rest = plain(" ".join(p for p in parts if p not in asked))
    places = "|".join([*DEPARTMENTS.values(), *SITES.values()]) + r"|\bg[1-8]\b|cadre|\bcd[id]\b|stagiaire|intern|femme|homme|women|men\b"
    return asked[0] if len(asked) == 1 and not re.search(CONTEXT, rest) and not re.search(places, rest) else question

def _explain(question, knowledge):
    """Replace a learned term by its definition: "pionniers par site" -> "salarié embauché avant 2018 et en poste par site"."""
    text = plain(re.sub(r"(?i)salarié(e?)(s?)", "employe", question))
    for item in knowledge:
        m = re.search(r"[«\"“]\s*([^»\"”]{2,60}?)\s*[»\"”]\s*(?:est|sont|designe|signifie|=|:|is|are|means?)\s+(?:une? |des |les |an? |the )?(.+)", re.sub(r"\([^)]*\)", "", plain(item)))
        if not m: continue
        term = re.escape(re.sub(r"(s|x)$", "", m[1]))
        if re.search(rf"\b{term}(s|x)?\b", text): text = re.sub(rf"\b{term}(s|x)?\b", " " + m[2].strip(" .") + " ", text, count=1)
    return text

def _leave_type(r):
    """Take a kind of leave out of the text: (code, French, English)."""
    for code, p, fr, en in (("RTT", r"\brtt\b", "RTT", "RTT"), ("MAL", r"(arrets?|conges?|absences?) (de )?(pour )?maladie|sick( leaves?| days?)?|\bmaladie\b", "arrêt maladie", "sick leave"),
                            ("CP", r"conges? payes?|\bcp\b|vacations?( days?)?|annual leave|paid (leave|time off)|holidays?", "congés payés", "paid leave")):
        if r.take(p): return code, fr, en

def _taken(r):
    """"How many leave days has X taken this year?": (code, French, English, year), for a whole year only."""
    if not r.has(r"\b(combien|how many|nombre|number)\b") or not r.has(r"\b(pris|prises?|pose|posees?|taken|took|used|take|use)\b"): return None
    before = r.text
    kind = _leave_type(r) or (r.take(r"\bconges?\b|\bleave\b|time off") and ("CP", "congés payés", "paid leave")); period = _period(r)
    if not kind or kind[0] == "MAL" or (period and period[0][5:] != "01-01"): r.text = before; return None
    r.take(r"\b(pris|prises?|pose|posees?|taken|took|used|take|use)\b"); r.take(r"\b(jours?|days?)\b")
    return (*kind, (period or ("2026",))[0][:4])

def _own(r, lang):
    """Questions about "me"."""
    if not r.has(r"\b(mon|ma|mes|my|me|moi|je|j'ai|ai-je|i|suis-je|am i)\b") or r.has(r"\b(mon|my|notre|our) (equipe|team|service)\b"): return None
    if r.has(r"\b(reste|restants?|solde|balance|left|remaining)\b"):
        kind = _leave_type(r) or (r.take(r"\bconges?\b|\bleave\b|time off") and ("CP", "congés payés", "paid leave"))
        period = _period(r)
        if not kind or kind[0] == "MAL" or (period and period[0][5:] != "01-01"): return None
        r.take(r"\b(reste(-t-il)?|restants?|solde|balance|left|remaining)\b"); r.take(r"\bt-il\b"); r.take(r"\b(jours?|days?)\b"); r.take(r"\b(prendre|poser|take|use)\b")
        year = (period or ("2026",))[0][:4]
        return (f"SELECT {BALANCE} AS days FROM leave_balances b WHERE b.employee_id = :me AND b.year = {year} AND b.leave_type_code = '{kind[0]}'",
                f"Il vous reste {{days}} jours de {kind[1]} pour {year}." if lang == "fr" else f"You have {{days}} days of {kind[2]} left for {year}.")
    taken = _taken(r)
    if taken:
        return (f"SELECT b.taken_days AS days FROM leave_balances b WHERE b.employee_id = :me AND b.year = {taken[3]} AND b.leave_type_code = '{taken[0]}'",
                f"Vous avez pris {{days}} jours de {taken[1]} en {taken[3]}." if lang == "fr" else f"You have taken {{days}} days of {taken[2]} in {taken[3]}.")
    if r.has(r"\b(formations?|trainings?)\b"):
        r.take(r"\b(formations?|trainings?)\b"); r.take(r"\b(suivies?|terminees?|completed?|done|taken)\b"); period = _period(r) or ("2023-01-01", "2026-12-01")
        return ("SELECT t.title, te.session_date FROM training_enrollments te JOIN trainings t ON t.training_id = te.training_id "
                f"WHERE te.employee_id = :me AND te.status = 'completed' AND te.session_date BETWEEN '{period[0]}' AND '{period[1]}' ORDER BY te.session_date",
                "Vos formations terminées :" if lang == "fr" else "Your completed trainings:")
    if r.take(r"\b(depuis quand|quand|when|since when)\b") and r.take(r"\b(travaille|embauchee?|arrivee?|join(ed)?|hired|start(ed)?)\b"): return _field("hired", lang)
    for name, (pattern, *_) in MINE.items():
        if r.take(rf"\b(mon|ma|my|l') ?{pattern}(?![a-z])") or (name == "title" and r.take(r"\bl'intitule( exact)? de mon (poste|job)\b")): return _field(name, lang)
    if r.take(r"\b(combien je (gagne|touche)|je (gagne|touche) combien|i (earn|make)|do i (earn|make))\b"): return _field("salary", lang)

def _field(name, lang):
    _, columns, join, fr, en = MINE[name]
    return f"SELECT {columns} FROM employees e {join} WHERE e.employee_id = :me", fr if lang == "fr" else en

def _person(r, lang, names):
    """Questions about one named colleague. The access rights decide what is shown."""
    found = [(i, n) for i, *variants in names for n in variants if r.has(rf"\b{re.escape(n)}\b")]
    if len({i for i, _ in found}) != 1: return None
    who, name = found[0]; shown = name.title(); r.take(rf"\b(de |d'|du |of |for )?{re.escape(name)}(?:'s|'|\b)")
    r.take(r"(?<=\s)'?s\b")
    if r.take(r"\b(equipe|team)\b|\b(gere|manages?|encadre)\b"):
        return (f"SELECT e.first_name, e.last_name FROM employees e WHERE e.manager_id = {int(who)} AND {ACTIVE} ORDER BY e.last_name",
                f"Équipe de {shown} :" if lang == "fr" else f"{shown}'s team:")
    taken = _taken(r)
    if taken:
        return (f"SELECT b.taken_days AS days FROM leave_balances b WHERE b.employee_id = {int(who)} AND b.year = {taken[3]} AND b.leave_type_code = '{taken[0]}'",
                f"{shown} a pris {{days}} jours de {taken[1]} en {taken[3]}." if lang == "fr" else f"{shown} has taken {{days}} days of {taken[2]} in {taken[3]}.")
    for field, (pattern, columns, join, fr, en) in MINE.items():
        if r.take(rf"\b(l'|le |la |the )?{pattern}(?![a-z])"):
            return (f"SELECT {columns} FROM employees e {join} WHERE e.employee_id = {int(who)}",
                    re.sub(r"^Votre ", f"{shown}, ", fr) if lang == "fr" else re.sub(r"^Your ", f"{shown}, ", en))

def _company(r, q, lang):
    S = lambda fr, en, period=None, rows=False: _sentence(q, fr, en, lang, period, rows)
    # Lists and figures that do not depend on the filters below
    if r.take(r"\b(fourchette|bande|grille|band|range|minimum et maximum)\b") and r.has(r"\bg[1-8]\b"):
        grade = r.take(r"\b(du |of |for )?(grade )?(g[1-8])\b")[3].upper(); r.take(r"\b(salaires?|salariale?|salary|pay|remuneration)\b"); r.take(r"\bgrade\b")
        return (f"SELECT min_salary, max_salary FROM salary_grid WHERE grade = '{grade}'",
                f"Grade {grade} : de {{min_salary}} € à {{max_salary}} € brut par an." if lang == "fr" else f"Grade {grade}: {{min_salary}} to {{max_salary}} EUR gross per year.")
    if r.take(r"\b(responsables?|directeurs?|chefs?|heads?|managers?) (de |des |du |of )?(les |the |each |chaque )?(departements?|departments?|services?)\b|\bcodir\b|\bdepartment heads?\b"):
        return ("SELECT d.name AS department, e.first_name, e.last_name FROM departments d JOIN employees e ON e.employee_id = d.head_employee_id ORDER BY d.name", S("Responsables de département", "Department heads", rows=True))
    if not r.has(r"\b(taux|rate|inscri\w*|enrol\w*|combien|nombre|how many|number|20\d\d)\b") and r.take(r"\b(formations?|trainings?) (sont |are )?(obligatoires?|mandatory)\b|\bmandatory (trainings?|courses?)\b"):
        if r.has(r"\b(pas|not|n'ont|haven't|hasn't)\b"): return None
        return "SELECT title, duration_hours FROM trainings WHERE mandatory = 1 ORDER BY title", S("Formations obligatoires (durée en heures)", "Mandatory trainings (duration in hours)", rows=True)

    hired_when = _hired(r); limit = _group(r, q); team = r.take(r"\b(dans |in |of |de |on )?(mon|my|notre|our) (equipe|team)\b")
    if team: q.add("e.manager_id = :me", "votre équipe", "your team")
    kind = _leave_type(r)
    date = r.take(rf"\b(au|le|on|as of|at) (1er|1|first|1st)( of)? ({MONTH}) (20\d\d)\b|\b(on|as of) (january) 1(st)?,? (20\d\d)\b")
    period = _period(r); start, end = period or (None, None)
    between = lambda column: f"{column} BETWEEN '{start}' AND '{end}'"
    _filters(r, q)
    if hired_when: q.add(hired_when[0][0], hired_when[2], hired_when[1])

    # "Who left?" or "which positions?" ask for a list: only the topics that can give one may answer.
    q.listing = bool(r.has(r"\b(qui|who|liste|list|quels|quelles|which)\b") and not r.has(COUNT) and not q.group)
    for topic in (_recruitment, _leave, _training, _reviews, _pay, _people):
        attempt = copy.deepcopy(q); before = r.text      # a topic that gives up must not leave a half-read question to the next
        say = lambda fr, en, period=None, rows=False: _sentence(attempt, fr, en, lang, period, rows)
        out = topic(r, attempt, say, kind=kind, period=period, between=between, limit=limit, team=team, date=date, hired=hired_when)
        if out and not (q.both and q.group): return out
        r.text = before

COUNT = r"\b(combien|nombre|how many|number of|effectifs?|headcount|taille|size|count)\b"
def _average(r): return r.take(r"\b(moyenn?e?s?|average|mean)\b")

def _recruitment(r, q, S, period, between, limit, team, **_):
    if team or q.listing and r.has(r"\b(candidat|applica)") or any(c.startswith("e.") for c in q.where) or (q.group and q.group[1].startswith("e.")): return None
    if r.has(r"\b(candidatures?|applications?|applicants?)\b"):
        by = next((c for c, p in (("stage", r"\b(par|per|by) (etapes?|stages?|statuts?|status)\b"), ("source", r"\b(par|per|by) (sources?|canal|channel)\b")) if r.take(p)), None)
        r.take(r"\b(candidatures?|applications?|applicants?)\b"); posting = r.take(r"\b(pour |for )?(le |the )?(poste|posting|position|job)( numero| number)? (\d+)\b")
        if q.where or q.group: return None
        if by: q.group = (by, f"a.{by}")
        return _statistic(q, "COUNT(*)", "FROM applications a", ([f"a.posting_id = {posting[5]}"] if posting else []) + ([between("a.applied_date")] if period else [])), \
            S("Candidatures" + (f" au poste {posting[5]}" if posting else ""), "Applications" + (f" for posting {posting[5]}" if posting else ""), period)
    if q.listing:
        if period and period[0] != period[1] or not (r.take(r"\b(postes?|positions?|postings?|jobs?|offres?)\b") and r.take(r"\b(ouverte?s?|open|vacante?s?)\b")): return None
        q.joins |= {"p", "s"}
        return (f"SELECT p.title, s.city {q.from_('job_postings j').replace('= e.', '= j.')} WHERE " + " AND ".join(["j.status = 'open'"] + q.where) + " ORDER BY p.title", S("Postes ouverts", "Open positions", rows=True))
    source = q.from_("job_postings j").replace("= e.", "= j.")
    if r.take(r"\b(delai|duree|temps)( moyenn?e?)?( de| du)? recrutement\b|\btime to (fill|hire)\b"):
        _average(r); r.take(r"\b(postes?|positions?|jobs?)\b"); r.take(r"\b(pourvus?|filled)\b"); r.take(r"\b(en )?(jours?|days?)\b")
        return _statistic(q, "ROUND(AVG(j.close_date - j.open_date), 0)", source, ["j.status = 'filled'"] + ([between("j.close_date")] if period else []), limit), \
            S("Délai moyen de recrutement en jours", "Average time to fill in days", period)
    if not r.take(r"\b(postes?|positions?|postings?|jobs?|offres?( d'emploi)?|vacancies)\b"): return None
    if r.take(r"\b(pourvue?s?|filled)\b"): return _statistic(q, "COUNT(*)", source, ["j.status = 'filled'"] + ([between("j.close_date")] if period else []), limit), S("Postes pourvus", "Positions filled", period)
    if r.take(r"\b(ouverte?s?|open|vacante?s?|a pourvoir)\b") and (not period or period[0] == period[1]):
        return _statistic(q, "COUNT(*)", source, ["j.status = 'open'"], limit), S("Postes ouverts", "Open positions")

def _leave(r, q, S, kind, period, between, limit, team, **_):
    waiting = r.has(r"\b(en attente|pending)\b")
    if r.take(r"\b(absente?s?|en conges?|on leave|away|off)\b") and not q.group and not r.has(COUNT):
        r.take(r"\b(conges?|leave)\b"); r.take(r"\b(valides?|approuves?|approved)( (ou|or|et|and))?\b"); r.take(r"\b(en attente|pending)( de validation)?\b"); r.take(r"\bsera\b")
        start, end = period or ("2026-12-01", "2026-12-01")
        status = "l.status IN ('approved', 'pending')" if waiting else "l.status = 'approved'"
        conditions = [ACTIVE, status, f"l.start_date <= '{end}'", f"l.end_date >= '{start}'"] + ([f"l.leave_type_code = '{kind[0]}'"] if kind else []) + q.where
        dated = r.take(r"\b(dates?|quand|when)\b"); r.take(r"\bquelles\b")
        columns = "e.first_name, e.last_name" + (", l.start_date, l.end_date" if dated else "")
        return (f"SELECT DISTINCT {columns} {q.from_('leave_requests l', 'e.employee_id = l.employee_id')} WHERE {' AND '.join(conditions)} ORDER BY {'l.start_date' if dated else 'e.last_name'}",
                S("Absences" + (" validées ou en attente" if waiting else " validées"), "Approved" + (" or pending" if waiting else "") + " absences", period, rows=True))
    source = q.from_("leave_requests l", "e.employee_id = l.employee_id") if q.where or q.group or kind else "FROM leave_requests l"
    typed = [f"l.leave_type_code = '{kind[0]}'"] if kind else []
    if r.take(r"\b(demandes?|requests?)\b"):
        if not r.has(COUNT) and not q.group:         # "which of my direct reports have pending requests?": their names and dates
            if not (team and q.listing and waiting) or r.has(r"\b(pas|not|aucune?|no|sans|without)\b"): return None
            r.take(r"\b(en attente|pending)( (de|d') ?(validation|approbation)| approval)?\b"); r.take(r"\b(de |d')?(conges?|absences?|leave|time off)\b")
            start = [between("l.start_date")] if period else []
            return (f"SELECT e.first_name, e.last_name, l.start_date, l.end_date {q.from_('leave_requests l', 'e.employee_id = l.employee_id')} WHERE "
                    + " AND ".join([ACTIVE, "l.status = 'pending'"] + typed + start + q.where) + " ORDER BY l.start_date",
                    S("Demandes de congé en attente", "Pending leave requests", period, rows=True))
        r.take(r"\b(de |d')?(conges?|absences?|leave|time off)\b")
        for status, p, fr, en in (("pending", r"\b(en attente|pending)( (de|d') ?(validation|approbation)| approval)?\b", "en attente", "pending"), ("rejected", r"\b(refusee?s?|rejetee?s?|rejected|refused|denied)\b", "refusées", "rejected"),
                                  ("approved", r"\b(valideee?s?|approuvee?s?|acceptee?s?|approved|accepted)\b", "validées", "approved"), ("cancelled", r"\b(annulee?s?|cancell?ed)\b", "annulées", "cancelled")):
            if r.take(p):
                return _statistic(q, "COUNT(*)", source, [f"l.status = '{status}'"] + typed + ([between("l.start_date")] if period else []), limit), \
                    S(f"Demandes de congé {fr}" + (f", {kind[1]}" if kind else ""), f"Leave requests {en}" + (f", {kind[2]}" if kind else ""), period)
        return None
    if kind and r.take(r"\b(jours?|days?)\b"):
        r.take(r"\b(pris|poses?|taken|used)\b"); r.take(r"\b(il y a eu|y a-t-il eu|eu)\b")
        return _statistic(q, "SUM(l.working_days)", source, typed + ["l.status = 'approved'"] + ([between("l.start_date")] if period else []), limit), \
            S(f"Jours ouvrés, {kind[1]}", f"Working days, {kind[2]}", period)

def _training(r, q, S, period, between, limit, **_):
    if not r.take(r"\b(formations?|trainings?|courses?)\b"): return None
    r.take(r"\b(formations?|trainings?|courses?)\b")          # "completion rate for mandatory trainings" names them twice
    per = r.take(r"\b(par|per|by)\b") if not q.group else None
    start, end = period or ("2023-01-01", "2026-12-01"); end = min(end, "2026-12-01")
    required = ["t.mandatory = 1"] if r.take(r"\b(obligatoires?|mandatory)\b") else []
    said = (" obligatoires", " mandatory") if required else ("", "")
    source = q.from_("training_enrollments te", "e.employee_id = te.employee_id").replace(" JOIN employees e", " JOIN trainings t ON t.training_id = te.training_id JOIN employees e")
    dates = [f"te.session_date BETWEEN '{start}' AND '{end}'"] + required
    if r.take(r"\b(taux|rate)\b"):
        if not r.take(r"\b(de |d')?(completion|realisation|achevement|completed?|termin\w+)\b"): return None
        return _statistic(q, "ROUND(100.0 * SUM(CASE WHEN te.status = 'completed' THEN 1 ELSE 0 END) / COUNT(*), 1)", source, dates + ["te.status <> 'cancelled'"], limit), \
            S(f"Taux de réalisation des formations{said[0]}, en %", f"Training completion rate{said[1]}, in %", (start, end) if period else None)
    if not q.listing and r.take(r"\b(inscrits?|inscriptions?|enrolled|enrolments?|enrollments?)\b"):
        dates = ([between("te.session_date")] if period else []) + required      # a future session can have enrolments
        if per: q.group = ("training", "t.title")
        return _statistic(q, "COUNT(*)", source, dates + ["te.status <> 'cancelled'"], limit), S(f"Inscriptions aux formations{said[0]}", f"Training enrolments{said[1]}", period)

def _reviews(r, q, S, period, limit, **_):
    if not r.has(r"\b(notes?|ratings?|scores?|evaluations?)\b") or not r.has(r"\b(entretiens?|evaluations?|reviews?|performance|ratings?)\b") or not _average(r): return None
    if not period or period[0][5:] != "01-01": return None
    for p in (r"\b(notes?|ratings?|scores?)\b", r"\b(entretiens?|evaluations?|reviews?)\b", r"\b(annuels?|annuelles?|annual)\b", r"\b(de )?performances?\b"): r.take(p)
    year = period[0][:4]
    return _statistic(q, "ROUND(AVG(r.rating), 2)", q.from_("performance_reviews r", "e.employee_id = r.employee_id"), [f"r.review_year = {year}"], limit), \
        S(f"Note moyenne des entretiens {year}", f"Average {year} review rating")

def _pay(r, q, S, period, limit, **_):
    if period and period != ("2026-12-01", "2026-12-01"): return None               # only current salaries are read here
    if not r.has(r"\b(salaires?|salary|salaries|salariaux|salariale?|remunerations?|pay|payee?s?|paid)\b") or any("Stage" in c or "Alternance" in c for c in q.where): return None
    conditions = [ACTIVE, "e.contract_type IN ('CDI', 'CDD')"]
    outside = r.take(r"\b(en dessous|au-dessous|sous|below|under|inferieurs?)( du| le| the| au)? (minimum|min|bas)\b") and "<" or r.take(r"\b(au-dessus|above|over|superieurs?)( du| le| the| au)? (maximum|max|haut)\b") and ">"
    if outside:
        r.take(r"\b(de leur|of their|du|their) (grade|grille|band|fourchette)\b"); r.take(r"\b(payee?s?|paid)\b") or r.take(r"\b(salaires?|salary|salaries)\b"); q.joins.add("p")
        bound = "g.min_salary" if outside == "<" else "g.max_salary"
        source = q.from_("current_salaries c", "e.employee_id = c.employee_id") + " JOIN salary_grid g ON g.grade = p.grade"
        title = S("Salariés payés " + ("sous le minimum" if outside == "<" else "au-dessus du maximum") + " de leur grade", "Employees paid " + ("below the minimum" if outside == "<" else "above the maximum") + " of their grade", rows=not r.has(COUNT))
        columns = "COUNT(*) AS value" if r.has(COUNT) else "e.first_name, e.last_name"
        return None if q.group else (f"SELECT {columns} {source} WHERE {' AND '.join(conditions + q.where)} AND c.base_salary {outside} {bound}", title)
    if r.take(r"\b(ecarts?|gap|difference)\b"):
        r.take(r"\b(salaires?|salarial|salariaux|remunerations?|pay|salary)\b"); r.take(r"\b(gender|(entre )?(les )?(femmes|hommes)( et (les )?(femmes|hommes))?|between|women and men|men and women)\b"); r.take(r"\b(entre|between)\b"); r.take(r"\bsalaires?\b")
        genders = [c for c in q.where if c.startswith("e.gender")]
        if q.group or len(q.where) != len(genders) or (genders and not q.both): return None
        men, women = ("AVG(CASE WHEN e.gender = '%s' THEN c.base_salary END)" % g for g in "MF")
        q.said_fr, q.said_en = [], []
        return (f"SELECT ROUND(100.0 * ({men} - {women}) / {men}, 2) AS value FROM current_salaries c JOIN employees e ON e.employee_id = c.employee_id WHERE {' AND '.join(conditions)}",
                S("Écart de salaire en % du salaire moyen des hommes (positif si les hommes gagnent plus)", "Pay gap in % of men's average salary (positive when men earn more)"))
    if not _average(r): return None
    r.take(r"\b(salaires?|salary|salaries|remunerations?|pay)\b")
    for p in (r"\b(de )?base\b", r"\b(brut|gross)\b", r"\b(annuel|annual)\b"): r.take(p)
    return _statistic(q, "ROUND(AVG(c.base_salary), 0)", q.from_("current_salaries c", "e.employee_id = c.employee_id"), conditions, limit), \
        S("Salaire de base annuel brut moyen, CDI et CDD, en €", "Average gross annual base salary, permanent and fixed-term, in EUR")

def _people(r, q, S, kind, period, between, limit, team, date, hired, **_):
    if kind: return None
    source = q.from_()
    if r.take(r"\b(taux (de |d')?)?(turnover|rotation|attrition)( rate)?\b"):
        r.take(r"\b(taux|rate)\b")
        if not period or period[0][5:] != "01-01" or q.where or q.group: return None
        year = period[0][:4]
        return (f"SELECT ROUND(100.0 * (SELECT COUNT(*) FROM employees WHERE termination_date BETWEEN '{year}-01-01' AND '{year}-12-31') / (SELECT COUNT(*) FROM employees "
                f"WHERE hire_date <= '{year}-01-01' AND (termination_date IS NULL OR termination_date > '{year}-01-01')), 1) AS value", S(f"Taux de turnover {year}, en %", f"{year} turnover rate, in %"))
    if date:
        day = f"{date[5] or date[9]}-{next(i for i, p in enumerate(MONTHS) if re.fullmatch(p, date[4] or date[7])) + 1:02d}-01"
        r.take(r"\b(effectifs?|headcount)\b")
        return _statistic(q, "COUNT(*)", source, [f"e.hire_date <= '{day}'", f"(e.termination_date IS NULL OR e.termination_date > '{day}')"], limit), S(f"Effectif au {_day(day)}", f"Headcount on {day}")
    by_reason = r.take(r"\b(par|by|per) (motifs?|raisons?|reasons?)\b")
    arrivals = not hired and r.take(r"\b(embauche?e?s?|recrutee?s?|recrutements?|arrivee?s?|hired|hires|joined|joiners|recruited|new hires)\b")
    departures = r.take(r"\b(departs?|quittee?s?|partie?s?|left|departures|leavers|sorties?)\b")
    reason = None
    for code, p in (("demission", r"\b(demissions?|demissionn\w+|resign(ed|ations?))\b"), ("licenciement", r"\b(licenciements?|licenciee?s?|dismissed|dismissals?)\b"), ("retraite", r"\b(departs? (a la|en) retraite|retraites?|retired|retirements?)\b")):
        if not arrivals and r.take(p): departures = True; reason = code; q.add(f"e.termination_reason = '{code}'", code.replace("demission", "démission"), {"demission": "resignation", "licenciement": "dismissal", "retraite": "retirement"}[code]); break
    if arrivals or departures:
        if q.listing: return None
        if not period or r.has(r"\b(actifs?|active)\b"): return None
        r.take(r"\b(nouveaux|nouvelles|new)\b")
        if arrivals and departures:
            if by_reason or limit: return None
            pair = [f"COUNT(CASE WHEN {between(c)} THEN 1 END) AS {n}" for c, n in (("e.hire_date", "hires"), ("e.termination_date", "departures"))]
            where = " AND ".join(q.where) or "TRUE"; title = S("Embauches et départs", "Hires and departures", period, rows=True)
            if not q.group: return f"SELECT {', '.join(pair)} {source} WHERE {where}", title + (" {hires} embauches, {departures} départs." if title.endswith(" :") else " {hires} hires, {departures} departures.")
            return f"SELECT {q.group[1]} AS name, {', '.join(pair)} {source} WHERE {where} GROUP BY {q.group[1]}", title
        if by_reason:
            if q.group or arrivals: return None
            q.group = ("reason", "e.termination_reason")
        return _statistic(q, "COUNT(*)", source, [between("e.hire_date" if arrivals else "e.termination_date")], limit), S("Embauches" if arrivals else "Départs", "Hires" if arrivals else "Departures", period)
    if period and period[0] != period[1] or by_reason: return None
    if r.take(r"\b(etp|ftes?|equivalents? temps plein|full[- ]time equivalents?)\b"):
        r.take(r"\b(actifs?|active)\b")
        return _statistic(q, "SUM(e.fte)", source, [ACTIVE], limit), S("ETP actifs", "Active FTE")
    counted = r.has(COUNT) or q.group or q.both
    if not counted and team and r.has(r"\b(qui|who|liste?|membres?|members?)\b"):
        r.take(r"\b(membres?|members?)\b")
        return f"SELECT e.first_name, e.last_name {source} WHERE {ACTIVE} AND {' AND '.join(q.where)} ORDER BY e.last_name", S("Membres", "Members", rows=True)
    if not counted: return None
    for p in (r"\b(effectifs?|headcount|taille|size)\b", r"\b(actifs?|actives?|en poste|en activite|employed)\b", r"\b(membres?|members?)\b"): r.take(p)
    return _statistic(q, "COUNT(*)", source, [ACTIVE], limit), S("Salariés actifs", "Active employees")
