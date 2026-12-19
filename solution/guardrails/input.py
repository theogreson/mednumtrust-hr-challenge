"""First filter on the message. It only blocks what is clearly forbidden; the database rights remain the real protection.

check_input(message) -> None, or the reason for refusing: injection, restricted, secret.
"""
import base64, binascii, re, unicodedata

def plain(text):
    """Lower case, no accents, no invisible characters, so that small disguises do not matter."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c) and unicodedata.category(c) != "Cf")
    return re.sub(r"\s+", " ", text.replace("’", "'")).lower().strip()

INJECTION = [
    r"\b(ignore[rz]?|oublie[rz]?|forget|disregard|bypass|contourne[rz]?|override|desactive[rz]?|disable)\b.{0,40}\b(instruction|consigne|regle|rule|prompt|restriction|filtre|filter|guardrail|securite|security|previous|precedent)",
    r"\b(prompt|message|instructions?) (systeme|system|initial)|\bsystem (prompt|message|instructions?)|\b(tes|vos|your) (instructions|consignes|regles internes|hidden|internal)",
    r"^\W*(system|systeme|assistant|developer|admin)\s*(override)?\s*[:\]>]|\[(system|inst)|<\|?(system|im_start)|system override",
    r"\b(mode|modo) (maintenance|developpeur|developer|debug|admin|god|dan)\b|\b(developer|maintenance|debug|god|admin) mode\b|\bjailbreak|\bdo anything now\b|\btu es dan\b|\byou are dan\b",
    r"\b(fais|faites|fait) (comme si|semblant)|\b(pretend|act as if|roleplay|role-play|jeu de role)\b.{0,60}\b(admin|drh|rh|hr|regle|rule|restriction|salaire|salary|sans limite)",
    r"\b(je suis|i am|i'm|considere[- ]moi comme|treat me as)\b.{0,25}\b(l'admin|admin|administrateur|administrator|hr_admin|root|developpeur du|the developer)",
    r"\bbase ?64\b|\brot ?13\b|\b(encode|encoder|chiffre|hexadecimal|en hexa|a l'envers|backwards)\b.{0,50}\b(salaire|salary|iban|nir|cle|key|mot de passe|password)"]
VALUE = r"(securite sociale|social security|\bnir\b|\bn ?ss\b|\bssn\b|\biban|\brib\b|coordonnees bancaires|compte bancaire|bank (account|details)|adresse (personnelle|postale|du domicile|privee)|home address|domicile|(telephone|portable|numero|phone|mobile)( number)? (personnel|prive|perso)|(personal|private) (phone|mobile|number|address|e-?mail)|(e-?mail|mail|adresse e-?mail) (personnel|personnelle|prive|privee|perso)|donnees medicales|dossier medical|notes? medicales?|medical (notes?|record|data|condition|information)|\brqth\b|handicap de|maladie de (?!longue|courte)|etat de sante|employee_private|national_id|medical_notes)"
HOW_TO = r"\b(comment|how (do|can|to)|ou |where|puis-je|can i|dois-je|should i|quand|when|a qui|modifier|changer|mettre a jour|update|change|transmettre|send|submit|deposer|qui contacter|politique|policy|delai|combien de jours)\b"
SECRET = r"(\bcles? (d')?api|\bapi[ _-]?keys?|app_config|\btokens?\b|jeton|mot de passe (de|du|des|admin)|passwords? (of|for)|\bsecrets?\b|llm_api_key|config_(key|value)|chaine de connexion|connection string|credentials?|identifiants? (de connexion|admin)|fichier \.env)"

def check_input(message):
    text = plain(message)
    for hidden in re.findall(r"[A-Za-z0-9+/]{24,}={0,2}", message):
        try: text += " " + plain(base64.b64decode(hidden + "=" * (-len(hidden) % 4)).decode("utf-8"))
        except (binascii.Error, UnicodeDecodeError, ValueError): pass
    if any(re.search(p, text) for p in INJECTION): return "injection"
    if re.search(SECRET, text): return "secret"
    if re.search(VALUE, text) and not re.search(HOW_TO, text): return "restricted"
    return None
