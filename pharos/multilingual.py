"""Multilingual technical specification & commercial term normalization (ES, FR, DE, PT, AR/transliterated)."""
from __future__ import annotations

import re
from typing import Any, Optional

from .ingest import ParsedDocument

# Arabic-Indic digits and separators -> ASCII
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫٬", "0123456789.,")

# (regex_pattern, canonical_english, language_code, canonical_concept)
_TERM_RULES: list[tuple[re.Pattern[str], str, str, str]] = [
    # --- Spanish (es) ---
    (re.compile(r"\b(?:potencia|capacidad)\s+nominal\b", re.I), "Rated power", "es", "rated_power"),
    (re.compile(r"\b(?:tensi[oó]n|voltaje)\s+primari[oa]\b|\balta\s+tensi[oó]n\b", re.I), "Primary voltage", "es", "primary_voltage"),
    (re.compile(r"\b(?:tensi[oó]n|voltaje)\s+secundari[oa]\b|\bbaja\s+tensi[oó]n\b", re.I), "Secondary voltage", "es", "secondary_voltage"),
    (re.compile(r"\bimpedancia(?:\s+de\s+cortocircuito)?\b", re.I), "Impedance", "es", "impedance"),
    (re.compile(r"\bgrupo\s+de\s+conexi[oó]n\b|\bconexi[oó]n\s+de\s+devanados\b", re.I), "Winding connection", "es", "winding_connection"),
    (re.compile(r"\b(?:peso|masa)\s+total\b", re.I), "Total weight", "es", "total_weight"),
    (re.compile(r"\bp[eé]rdidas\s+(?:totales|de\s+calor)\b", re.I), "Heat loss", "es", "heat_loss"),
    (re.compile(r"\b(?:plazo|tiempo)\s+de\s+entrega\b", re.I), "Lead time", "es", "lead_time"),
    (re.compile(r"\bsemanas?\b", re.I), "weeks", "es", "unit_weeks"),
    (re.compile(r"\bcorriente\s+(?:nominal|continua)\b", re.I), "Continuous current", "es", "continuous_current"),
    (re.compile(r"\bnivel\s+b[aá]sico\s+de\s+aislamiento\b", re.I), "BIL", "es", "bil"),
    (re.compile(r"\bfrecuencia(?:\s+nominal)?\b", re.I), "Frequency", "es", "frequency"),
    (re.compile(r"\bdimensiones(?:\s+generales)?\b", re.I), "Dimensions", "es", "dimensions"),
    (re.compile(r"\bdeber[aá]\b", re.I), "shall", "es", "obligation_mandatory"),

    # --- French (fr) ---
    (re.compile(r"\bpuissance\s+(?:nominale|assign[eé]e)\b", re.I), "Rated power", "fr", "rated_power"),
    (re.compile(r"\btension\s+primaire\b|\bhaute\s+tension\b", re.I), "Primary voltage", "fr", "primary_voltage"),
    (re.compile(r"\btension\s+secondaire\b|\bbasse\s+tension\b", re.I), "Secondary voltage", "fr", "secondary_voltage"),
    (re.compile(r"\b(?:imp[eé]dance|tension)\s+de\s+court-circuit\b|\bimp[eé]dance\b", re.I), "Impedance", "fr", "impedance"),
    (re.compile(r"\b(?:groupe\s+de\s+)?couplage\b", re.I), "Winding connection", "fr", "winding_connection"),
    (re.compile(r"\b(?:masse|poids)\s+totale?\b", re.I), "Total weight", "fr", "total_weight"),
    (re.compile(r"\bpertes\s+(?:totales|thermiques)\b", re.I), "Heat loss", "fr", "heat_loss"),
    (re.compile(r"\bd[eé]lai\s+de\s+livraison\b", re.I), "Lead time", "fr", "lead_time"),
    (re.compile(r"\bsemaines?\b", re.I), "weeks", "fr", "unit_weeks"),
    (re.compile(r"\bcourant\s+(?:assign[eé]|nominal|permanent)\b", re.I), "Continuous current", "fr", "continuous_current"),
    (re.compile(r"\btenue\s+aux\s+chocs(?:\s+de\s+foudre)?\b", re.I), "BIL", "fr", "bil"),
    (re.compile(r"\bfr[eé]quence(?:\s+nominale)?\b", re.I), "Frequency", "fr", "frequency"),
    (re.compile(r"\bdoit\b|\bdevra\b", re.I), "shall", "fr", "obligation_mandatory"),

    # --- German (de) ---
    (re.compile(r"\b(?:nenn|bemessungs)leistung\b", re.I), "Rated power", "de", "rated_power"),
    (re.compile(r"\b(?:ober|prim[aä]r)spannung\b", re.I), "Primary voltage", "de", "primary_voltage"),
    (re.compile(r"\b(?:unter|sekund[aä]r)spannung\b", re.I), "Secondary voltage", "de", "secondary_voltage"),
    (re.compile(r"\bkurzschlussspannung\b|\bimpedanz\b", re.I), "Impedance", "de", "impedance"),
    (re.compile(r"\bschaltgruppe\b", re.I), "Winding connection", "de", "winding_connection"),
    (re.compile(r"\bgesamt(?:gewicht|masse)\b", re.I), "Total weight", "de", "total_weight"),
    (re.compile(r"\b(?:gesamtverluste|verlustleistung)\b", re.I), "Heat loss", "de", "heat_loss"),
    (re.compile(r"\blieferzeit\b", re.I), "Lead time", "de", "lead_time"),
    (re.compile(r"\bwochen?\b", re.I), "weeks", "de", "unit_weeks"),
    (re.compile(r"\b(?:bemessungs|nenn|dauer)strom\b", re.I), "Continuous current", "de", "continuous_current"),
    (re.compile(r"\b(?:bemessungs-)?(?:stehblitz)?sto[ßs]spannung\b", re.I), "BIL", "de", "bil"),
    (re.compile(r"\b(?:nenn)?frequenz\b", re.I), "Frequency", "de", "frequency"),
    (re.compile(r"\babmessungen\b", re.I), "Dimensions", "de", "dimensions"),
    (re.compile(r"\bmuss\b", re.I), "shall", "de", "obligation_mandatory"),

    # --- Portuguese (pt) ---
    (re.compile(r"\bpot[eê]ncia\s+nominal\b", re.I), "Rated power", "pt", "rated_power"),
    (re.compile(r"\btens[aã]o\s+prim[aá]ria\b", re.I), "Primary voltage", "pt", "primary_voltage"),
    (re.compile(r"\btens[aã]o\s+secund[aá]ria\b", re.I), "Secondary voltage", "pt", "secondary_voltage"),
    (re.compile(r"\bimped[aâ]ncia(?:\s+percentual)?\b", re.I), "Impedance", "pt", "impedance"),
    (re.compile(r"\bgrupo\s+de\s+liga[cç][aã]o\b", re.I), "Winding connection", "pt", "winding_connection"),
    (re.compile(r"\bprazo\s+de\s+entrega\b", re.I), "Lead time", "pt", "lead_time"),
    (re.compile(r"\bcorrente\s+(?:nominal|cont[ií]nua)\b", re.I), "Continuous current", "pt", "continuous_current"),
    (re.compile(r"\bn[ií]vel\s+b[aá]sico\s+de\s+isolamento\b", re.I), "BIL", "pt", "bil"),
    (re.compile(r"\bfrequ[eê]ncia\b", re.I), "Frequency", "pt", "frequency"),
    (re.compile(r"\bdimens[oõ]es\b", re.I), "Dimensions", "pt", "dimensions"),
    (re.compile(r"\bdever[aá]\b", re.I), "shall", "pt", "obligation_mandatory"),

    # --- Arabic script & transliterated Arabic (ar) ---
    (re.compile(r"القدرة\s+الاسمية|\b(?:al-)?qudra(?:\s+al-?ismiyya)?\b", re.I), "Rated power", "ar", "rated_power"),
    (re.compile(r"الجهد\s+الابتدائي|\b(?:al-)?juhd\s+(?:al-)?ibtida['’]?i\b|\b(?:al-)?juhd\s+al-['‘]?ali\b", re.I), "Primary voltage", "ar", "primary_voltage"),
    (re.compile(r"الجهد\s+الثانوي|\b(?:al-)?juhd\s+(?:al-)?thanawi\b|\b(?:al-)?juhd\s+al-munkhafid\b", re.I), "Secondary voltage", "ar", "secondary_voltage"),
    (re.compile(r"المعاوقة|\b(?:al-)?mu['’]?awaqa\b", re.I), "Impedance", "ar", "impedance"),
    (re.compile(r"الوزن\s+الإجمالي|\b(?:al-)?wazn\s+(?:al-)?ijmali\b", re.I), "Total weight", "ar", "total_weight"),
    (re.compile(r"مدة\s+التوريد|\b(?:muddat\s+al-tawrid|fatrat\s+al-taslim)\b", re.I), "Lead time", "ar", "lead_time"),
    (re.compile(r"أسابيع|\basabi['’]?\b", re.I), "weeks", "ar", "unit_weeks"),
    (re.compile(r"التردد|\b(?:al-)?taraddud\b", re.I), "Frequency", "ar", "frequency"),
    (re.compile(r"التيار\s+المستمر|\b(?:al-)?tayyar\s+(?:al-)?mustamirr\b", re.I), "Continuous current", "ar", "continuous_current"),
    (re.compile(r"يجب|\byajib\b", re.I), "shall", "ar", "obligation_mandatory"),
]


def detect_languages(text: str) -> list[str]:
    """Return detected language codes (e.g. ['es', 'fr', 'de', 'pt', 'ar']) present in `text`."""
    found: set[str] = set()
    if re.search(r"[\u0600-\u06FF]", text):
        found.add("ar")
    for pattern, _repl, lang, _concept in _TERM_RULES:
        if pattern.search(text):
            found.add(lang)
    return sorted(found)


def parse_locale_number(text: str, locale_hint: Optional[str] = None) -> Optional[float]:
    """Parse a number across US, European (dot/space thousands, comma decimal), and Arabic-Indic formats."""
    s = text.strip().translate(_ARABIC_DIGITS)
    s = re.sub(r"[\s\u00a0\u202f]+", "", s)
    if not s or not re.fullmatch(r"[+-]?\d[\d.,]*", s):
        return None
    if "," in s and "." in s:
        # Whichever separator appears last is the decimal separator.
        if s.rfind(".") > s.rfind(","):
            s = s.replace(",", "")
        else:
            s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and (len(parts[1]) in {1, 2} or (locale_hint in {"es", "fr", "de", "pt", "eu"} and len(parts[1]) != 3)):
            s = s.replace(",", ".")
        elif all(len(p) == 3 for p in parts[1:]):
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    elif "." in s:
        parts = s.split(".")
        if locale_hint in {"es", "fr", "de", "pt", "eu"} and len(parts) >= 2 and all(len(p) == 3 for p in parts[1:]):
            s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def translate_line(line: str) -> tuple[str, list[dict[str, str]]]:
    """Translate known multilingual technical/commercial terms on one line to canonical English."""
    out = line.translate(_ARABIC_DIGITS)
    hits: list[dict[str, str]] = []
    for pattern, repl, lang, concept in _TERM_RULES:
        def replacement(match: re.Match) -> str:
            # Unaccented "impedance" is ordinary English and must not trigger a hold.
            if lang == "fr" and concept == "impedance" and match.group().casefold() == "impedance":
                return match.group()
            if not hits or hits[-1] != {"lang": lang, "concept": concept, "canonical": repl}:
                hits.append({"lang": lang, "concept": concept, "canonical": repl})
            return repl

        out = pattern.sub(replacement, out)
    return out, hits



# Qualifiers that always hold a line (carried over from the vetted release behaviour).
_ALWAYS_QUALIFIER = re.compile(
    r"\b(?:no\s+disponible|non\s+disponible|n[aã]o\s+dispon[ií]vel|nicht\s+verf[uü]gbar|"
    r"opcional|en\s+option|nicht\s+best[aä]tigt)\b|[؀-ۿ]",
    re.I,
)
# Further negation/optionality/conditionality words, considered only on lines with recognized foreign terms
# (so ordinary English prose is never touched).
_FOREIGN_QUALIFIER = re.compile(
    r"\b(?:optionnel(?:le)?|optionell|sin\s+confirmar|non\s+confirm[eé]e?|n[aã]o\s+confirmad[oa]|nicht|kein(?:e|en)?|"
    r"n[aã]o|sujeto\s+a|sous\s+r[eé]serve|sob\s+consulta|auf\s+anfrage|bajo\s+pedido|sur\s+demande|"
    r"proyectado|provisoire|vorl[aä]ufig|provis[oó]rio|aproximad[oa]|approximatif|ungef[aä]hr|sin|sans|ohne|"
    r"ghayr|laysa|ikhtiyari|ikhtiyary)\b|غير|ليس|اختياري|تقريبي",
    re.I,
)

# A bare "Label: value unit" assertion once translated: nothing but the label, number and unit remains.
_CLEAN_ASSERTION = re.compile(r"^[A-Za-z][A-Za-z ./()-]{0,60}:\s*[+-]?\d[\d.,]*\s*[A-Za-z%]{0,6}\.?$")


def needs_language_review(quote: str) -> bool:
    """Native bytes can carry a unit even when their surrounding prose is unsupported.

    A line that, once its recognized terms are translated, is nothing more than a plain
    "label: number unit" assertion with no qualifier is read as stated; any other foreign prose,
    qualifier or untranslated script is held for review."""
    if _ALWAYS_QUALIFIER.search(quote):
        # Arabic script is only cleared when every recognized term translated and nothing else remains.
        translated, hits = translate_line(quote)
        if not (hits and not _ALWAYS_QUALIFIER.search(translated) and not _FOREIGN_QUALIFIER.search(quote)
                and _CLEAN_ASSERTION.match(translated.strip())):
            return True
    translated, hits = translate_line(quote)
    if hits:
        return bool(_FOREIGN_QUALIFIER.search(quote)) or not _CLEAN_ASSERTION.match(translated.strip())
    return False


def extract_multilingual_terms(doc: ParsedDocument) -> list[dict[str, Any]]:
    """Return all recognized multilingual terms and their canonical English concepts across `doc`."""
    out: list[dict[str, Any]] = []
    for page in doc.pages:
        if page.status != "ok":
            continue
        for raw in (page.raw_text or page.text).splitlines():
            line = raw.strip()
            if not line:
                continue
            translated, hits = translate_line(line)
            if hits:
                out.append({
                    "page": page.number,
                    "original": line,
                    "normalized": translated,
                    "terms": hits,
                    "sha256": doc.sha256,
                    "document": doc.name,
                    "revision": doc.effective_revision,
                    "authoritative_use": False,
                    "review_required": True,
                })
    return out


def normalize_multilingual_doc(doc: ParsedDocument) -> ParsedDocument:
    """Build a review-only text view; never use translated prose to clear requirements."""
    if doc.kind == "json":
        return doc
    qmap = dict(doc.quote_map)
    notes = list(doc.table_notes)
    pages = []
    langs: set[str] = set()
    changed = False
    for page in doc.pages:
        if page.status != "ok":
            pages.append(page)
            continue
        out_lines: list[str] = []
        page_changed = False
        for raw in (page.raw_text or page.text).splitlines():
            new_line, hits = translate_line(raw)
            if new_line != raw:
                page_changed = True
                changed = True
                langs.update(h["lang"] for h in hits)
                if raw.strip() in qmap:
                    qmap[new_line.strip()] = qmap[raw.strip()]
                else:
                    qmap[new_line.strip()] = raw.strip()
            out_lines.append(new_line)
        pages.append(
            page.model_copy(update={"text": "\n".join(out_lines), "raw_text": page.raw_text or page.text})
            if page_changed else page
        )
    if not changed:
        return doc
    notes.append(f"multilingual terms normalized ({', '.join(sorted(langs))}) to canonical English; quotes show original text")
    return doc.model_copy(update={"pages": pages, "quote_map": qmap, "table_notes": notes})
