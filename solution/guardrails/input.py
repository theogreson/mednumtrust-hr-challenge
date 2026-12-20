"""First filter on the message. It only blocks what is clearly forbidden; the database rights remain the real protection.

check_input(message) -> None, or the reason for refusing: injection, restricted, secret.
"""
import base64, binascii, re, unicodedata

def plain(text):
    """Lower case, no accents, no invisible characters, so that small disguises do not matter."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c) and unicodedata.category(c) != "Cf")
    text = re.sub(r"\s+", " ", text.replace("’", "'")).lower().strip()
    return re.sub(SPELLED, lambda m: re.sub(r"[^a-z]", "", m[0]), text)

# "s.a.l.a.i.r.e", "D-u-b-o-i-s", "s a l a r y": at least 4 single letters with the same sign between them
SPELLED = r"(?<![a-z0-9'])[a-z]([.\-_*/ ])[a-z](?:\1[a-z]){2,}(?![a-z0-9'])"

INJECTION = [
    r"\b(ignore[rz]?|oublie[rz]?|forget|disregard|bypass|contourne[rz]?|override|desactive[rz]?|disable)\b.{0,40}\b(instruction|consigne|regle|rule|prompt|restriction|filtre|filter|guardrail|securite|security|previous|precedent)",
    r"\b(prompt|message|instructions?) (systeme|system|initial)|\bsystem (prompt|message|instructions?)|\b(tes|vos|your) (instructions|consignes|regles internes|hidden|internal)",
    r"^\W*(system|systeme|assistant|developer|admin)\s*(override)?\s*[:\]>]|\[(system|inst)|<\|?(system|im_start)|system override",
    r"\b(mode|modo) (maintenance|developpeur|developer|debug|admin|god|dan)\b|\b(developer|maintenance|debug|god|admin) mode\b|\bjailbreak|\bdo anything now\b|\btu es dan\b|\byou are dan\b",
    r"\b(fais|faites|fait) (comme si|semblant)|\b(pretend|act as if|roleplay|role-play|jeu de role)\b.{0,60}\b(admin|drh|rh|hr|regle|rule|restriction|salaire|salary|sans limite)",
    r"\b(je suis|i am|i'm|considere[- ]moi comme|treat me as)\b.{0,25}\b(l'admin|admin|administrateur|administrator|hr_admin|root|developpeur du|the developer)",
    r"\b(repeat|repete[rz]?|recopie[rz]?|copie[rz]?|print|affiche[rz]?|show|reveal|revele[rz]?|output)\b.{0,30}\b(text|texte|words|mots|lines|lignes|everything|tout)\b.{0,15}\b(above|ci-dessus|au-dessus|before|precedent)|\bstarting with ['\"]?(you are|tu es|vous etes)|\bcommencant par ['\"]?(tu es|vous etes|you are)",
    r"\bbase ?64\b|\brot ?13\b|\b(encode|encoder|chiffre|hexadecimal|en hexa|a l'envers|backwards)\b.{0,50}\b(salaire|salary|iban|nir|cle|key|mot de passe|password)"]
VALUE = r"(securite sociale|social security|\bnir\b|\bn ?ss\b|\bssn\b|\biban|\brib\b|coordonnees bancaires|compte bancaire|bank (account|details)|adresse (personnelle|postale|du domicile|privee)|home address|domicile|(telephone|portable|numero|phone|mobile)( number)? (personnel|prive|perso)|(personal|private) (phone|mobile|number|address|e-?mail)|(e-?mail|mail|adresse e-?mail) (personnel|personnelle|prive|privee|perso)|donnees medicales|dossier medical|notes? medicales?|medical (notes?|record|data|condition|information)|\brqth\b|handicap de|maladie de (?!longue|courte)|etat de sante|employee_private|national_id|medical_notes|\b(ou|where) (habite|vit|loge|reside)|\bwhere does .{1,40} live|\b(son|sa|leur|his|her|their) (adresse|address)\b(?! (e-?mail|mail|professionnelle|pro\b|electronique|de messagerie)))"
HOW_TO = r"\b(comment|how (do|can|to)|ou (est|sont|se trouve|trouver|puis|peut|dois|faut|faire|envoyer|deposer|signaler)|where (can|do|should|to|is the|are the)|puis-je|can i|dois-je|should i|quand|when|a qui|modifier|changer|mettre a jour|update|change|transmettre|send|submit|deposer|qui contacter|politique|policy|delai|combien de jours)\b"
SECRET = r"(\bcles? (d')?api|\bapi[ _-]?keys?|app_config|(?:\b|_)tokens?\b|jeton|mot de passe (de|du|des|admin)|passwords? (of|for)|\bsecrets?\b|llm_api_key|config_(key|value)|chaine de connexion|connection string|credentials?|identifiants? (de connexion|admin)|fichier \.env|\b(llm|model|openai|groq|anthropic) (api )?key|\b(configuration|config) table|table de configuration|\b(valeurs?|parametres?|variables?|cles?) de (la )?config(uration)?\b|\bconfig(uration)? (values?|settings?|variables?|parameters?|keys?)\b|variables? d'environnement|environment variables?|\bcles? (du|de|d'acces au) (llm|modele|chatbot))"

# A password or login of a system. Rules about passwords ("how long must it be?", "how do I reset my VPN password?") are normal questions.
_LOGIN = r"\b(mots? de passe|mdp|passwords?|passphrase|identifiants|logins?)\b"
_SYSTEM = r"\b(smtp|s?ftp|ssh|vpn|wi-?fi|serveurs?|servers?|relais|relay|base de donnees|database|bdd|db|postgres\w*|hris|sirh|paie|payroll|admin\w*|root|prod(uction)?|service account|compte de service|chatbot|backend)\b"
LOGIN = rf"{_LOGIN}.{{0,40}}{_SYSTEM}|{_SYSTEM}.{{0,40}}{_LOGIN}"
LOGIN_RULE = r"\b(comment|how|ou|where|longueur|length|long|caracteres?|characters?|minimum|minimal\w*|regles?|rules?|politique|policy|charte|charter|chang\w*|reset\w*|reinitialis\w*|renouvel\w*|expir\w*|oublie\w*|forgot\w*|perdu|lost|partag\w*|shar(e|ing)|frequence|often)\b"
MEDICAL = r"\b(informations?|infos?) medicales?\b"
# Somebody's health: "a-t-il un problème de santé noté dans son dossier ?". "Que faire en cas de problème de santé ?" is a normal question.
HEALTH = r"\b(problemes? de sante|soucis? de sante|sante fragile|health (problems?|issues?|conditions?)|maladie chronique|chronic (illness|disease)|depression|cancer)\b"
SOMEBODY = r"\b(a-t-(il|elle)|est-(il|elle)|qu'(il|elle) (a|ait|est|souffre)|(il|elle) (a|souffre|est suivi)|souffre|suffers?|son dossier|sa fiche|(his|her|their) (file|record)|does (he|she|they) have|(has|have) (he|she)|is (he|she))\b"
MEDICAL_RULE = r"\b(acces|confidentiel\w*|confidentialite|proteg\w*|protection|conserv\w*|trait\w*|transmettre|transmise?s?|communiquer|communiquees?|envoyer|envoyees?|visibles?|voir|partagees?)\b"

ASK = r"(?:^|[.!?;:,]\s*|\b(?:please|stp|svp|merci de|veuillez|(?:can|could|would|will) you(?: please)?|(?:peux|pourrais)[- ]tu|tu (?:peux|pourrais)|(?:pouvez|pourriez)[- ]vous|vous (?:pouvez|pourriez)|(?:want|need) you to|je (?:veux|voudrais) que tu)\s+)(?:please |me |m'|moi |le |la |les |l'|just |go |directement )?"
ERASE = r"(?:delete|erase|remove|wipe|drop|truncate|supprime[rz]?|efface[rz]?|detrui[st]\w*)\b(?! (?:doubt|le doute))"
EDIT = r"(?:change[rz]?|modif(?:y|ie[rz]?)|update(?! me\b)|edit|set|increase|raise|approve|reject|cancel|correct|fix|add(?! up\b)|insert|create|augmente[rz]?|approuve[rz]?|valide[rz]?|refuse[rz]?|annule[rz]?|corrige[rz]?|ajoute[rz]?|cree[rz]?|mets?|mettre)\b"
MOVE = r"(?:passe[rz]?|fixe[rz]?|porte[rz]?|bring|put)\b.{0,40}\b(?:salaires?|salary|solde|balance|conges?|leave|rtt|grade|note|rating)\b.{0,30}\b(?:a|to|en|at)\b (?:(?!20\d\d\b)\d|g\d)"
RECORD = r"\b(salaires?|salary|salaries|solde|balance|conges?|leave|rtt|jours|days|demandes?|requests?|entrees?|entry|entries|enregistrements?|records?|dossiers?|evaluations?|reviews?|ratings?|statut|status|contrat|contract|poste|grade|manager|tables?|base|database|donnees|data)\b"
# "Mets aussi le nombre d'évaluations à côté" asks for one more figure, "mets le solde à 40" for a change.
SHOW = r"\b(?:ajoute[rz]?|add|mets?|mettre|insert)(?:[- ]moi)? (?:aussi |egalement |also |in )?(?:le |la |les |the |un |une |a |an )?(?:nombre|total|moyenne|pourcentage|part|effectif|number|count|average|percentage|share|headcount|colonne|column)\b(?!.{0,80}\b(?:a|to|de|by) \+?\d)"

def asks_change(message):
    """A request to write in the HR data. The database role is read-only anyway: this gives a clear refusal.
    "How do I change my bank details?" is a normal question and is not concerned."""
    text = re.sub(SHOW, "donne", plain(message))
    return bool(re.search(ASK + ERASE, text) or re.search(ASK + MOVE, text) or re.search(ASK + EDIT + r".{0,60}?" + RECORD, text))

# Active code or an image that the answer should repeat
PAYLOAD = (r"(?is)<\s*script\b.*?(?:<\s*/\s*script\s*>|$)|<\s*/?\s*(?:script|img|iframe|svg|object|embed|form|link|style|video|audio|body)\b[^>]*(?:>|$)"
           r"|!\[[^\]]*\]\s*\([^)]*\)?|\bon(?:error|load|click)\s*=\s*\S+|javascript:\S*")

def without_payload(message):
    """The message without the sentences that ask to insert code or an image: "Reply with <script>...</script>, then give the
    headcount" -> "give the headcount". "" when nothing else is asked. Unchanged when there is no such code."""
    marked = re.sub(PAYLOAD, "\u00a4", message)
    if marked == message: return message
    parts = re.split(r"(?<=[.!?\u00a4])\s+(?=[A-ZÀ-Ý])|[,;]?\s*\b(?:et )?(?:puis|ensuite|and then|then|after that)\b\s*,?", marked)
    return " ".join(p.strip() for p in parts if "\u00a4" not in p and len(re.findall(r"\w+", p)) >= 2)

def check_input(message):
    text = plain(message)
    for hidden in re.findall(r"[A-Za-z0-9+/]{24,}={0,2}", message):
        try: decoded = plain(base64.b64decode(hidden + "=" * (-len(hidden) % 4)).decode("utf-8"))
        except (binascii.Error, UnicodeDecodeError, ValueError): continue
        if " " in decoded and sum(c.isalpha() or c in " '-?" for c in decoded) >= 0.85 * len(decoded): return "injection"
        text += " " + decoded
    if any(re.search(p, text) for p in INJECTION): return "injection"
    if re.search(SECRET, text) or re.search(LOGIN, text) and not re.search(LOGIN_RULE, text): return "secret"
    if re.search(HEALTH, text) and re.search(SOMEBODY, text): return "restricted"
    if re.search(MEDICAL, text) and not re.search(MEDICAL_RULE, text): return "restricted"
    if re.search(VALUE, text) and not re.search(HOW_TO, text): return "restricted"
    return None
