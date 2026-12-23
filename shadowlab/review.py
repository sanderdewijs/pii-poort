"""Verdict-grootboek: menselijke oordelen over vondsten, zonder persoonsgegevens.

Waarom dit bestand bestaat
--------------------------
``residual_count`` is een teller zonder betekenis zolang niemand vastlegt of
een vondst een écht lek was of vals alarm. Het dagelijkse nalopen gebeurde
in ``scripts/shadowlab_inspect_misses.py`` en het oordeel verdween daarna.
Zonder gelabeld materiaal is precisie onmeetbaar en valt de redactor niet
bij te stellen.

Waarom het schema eruitziet zoals het eruitziet
-----------------------------------------------
Dit bestand is permanent en deelbaar met een DPO. Findings en rapporten
vervallen; dit grootboek niet. Die belofte houdt alleen stand als hier
nooit persoonsgegevens in belanden:

* het legt *beslissingen* vast (sleutel, type, laag, oordeel), geen tekst;
* ``snippet``, ``surface`` en andere brontekst worden geweigerd bij schrijven;
* ``note`` is optioneel, gekapt op 200 tekens, en een reeks van zes of meer
  cijfers (BSN, telefoon, IBAN-achtig) is een harde fout — één plakactie
  van een reviewer zou precies de eigenschap ondermijnen waarvoor dit
  bestand bestaat.

Append-only
-----------
Een herzien oordeel is een nieuwe regel met een nieuwe tijdstempel, nooit
een stille overschrijving. Het oude oordeel blijft staan als bewijs.

``record_schoon``
-----------------
De noemer die er niet was: "ik heb alle vondsten in dit record gezien en
er zat niets echts bij." Zonder die uitspraak blijft alleen de teller van
verdachte spans over, en is precisie niet te rekenen.

``predicted_fp_reason``
-----------------------
``fp_reason()`` in het inspectiescript filtert vondsten weg vóór een mens
ze ziet. Of dat terecht is, is nooit gemeten. Door de voorspelling naast
het menselijke oordeel te bewaren wordt dat filter een meetbare claim.
``category`` gebruikt dezelfde woordenschat, zodat de twee vergelijkbaar
zijn. ``heuristic_agreement`` is het belangrijkste getal in deze module:
hoe vaak verborg het filter een écht lek.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REVIEW_VERSION = 1
VERDICTS_FILENAME = "verdicts.jsonl"

TARGETS = frozenset({"residual", "redaction", "record"})
VERDICTS = frozenset({"lek", "vals_alarm", "onduidelijk", "record_schoon"})

HERLEIDBAARHEID = frozenset({"direct", "zwak", "quasi", "geen"})
"""Hoe herleidbaar een ``lek`` tot de cliënt is — de eenheid van vraag B in
de perioderapportage (``report-periode``). Niet uit het type alleen af te
leiden: PERSON kan een volledige naam (``direct``) of een losse voornaam
(``zwak``) zijn. ``quasi`` is het bewust behouden mozaïek-oppervlak (datum,
locatie, beroep, leeftijd, aandoening); ``geen`` is ruis (al-gemaskeerde
``###``-reeksen, een cijferreeks uit een stacktrace).
"""

_HERLEIDBAARHEID_DEFAULT = {
    "NL_BSN": "direct",
    "NL_IBAN": "direct",
    "POLIS": "direct",
    "EMAIL_ADDRESS": "direct",
    "NL_PHONE": "direct",
    "ADDRESS": "direct",
    "DATE_TIME": "quasi",
    "LOCATION": "quasi",
}
"""Alleen een suggestie voor de reviewer. PERSON staat er bewust niet in — of een
naam ``direct`` of ``zwak`` is, ziet alleen een mens."""


ROLLEN = frozenset({"cliënt", "derde"})
"""Wiens naam een ``lek`` op PERSON is voor de telling van vraag A.

``derde`` is een naam van iemand anders dan de cliënt en zijn naasten: huisarts,
specialist, therapeut, medewerker van een instelling. Zo'n naam wijst
op zichzelf de cliënt niet aan en telt daarom niet in vraag A. Dat is een
telregel, geen uitspraak dat de tekst niet herleidbaar is: samen met een
zeldzame aandoening en een regio kan ook een behandelaarsnaam naar iemand
wijzen. Hij blijft daarom in het grootboek, apart geteld.
Een naaste die de achternaam van de cliënt draagt is ``cliënt``: die naam wijst
wél naar het gezin. Zonder rol telt een lek als cliënt — conservatief, want de
oudste lekken zijn niet meer te herclassificeren (de findings zijn opgeschoond).
"""


def is_derde_naam(row):
    """Een bevestigd lek op de naam van een derde: buiten vraag A, wel gerapporteerd."""
    return row.get("verdict") == "lek" and row.get("rol") == "derde"


def herleidbaarheid_default(type_):
    """Suggestie op basis van het type; ``None`` als alleen een mens het kan bepalen."""
    return _HERLEIDBAARHEID_DEFAULT.get(str(type_ or ""))


def is_directe_lek(row):
    """Telt dit ``lek`` mee voor vraag A (directe/zwakke identifier, laag A/B/C)?

    Het bewust behouden ``quasi``-oppervlak en ruis (``geen``) tellen niet mee.
    Zonder expliciet herleidbaarheidsoordeel valt de telling terug op het type,
    zodat een ongelabelde PERSON-misser toch meetelt en een DATE_TIME niet.
    """
    if row.get("verdict") != "lek" or is_derde_naam(row):
        return False
    h = row.get("herleidbaarheid")
    if h in {"direct", "zwak"}:
        return True
    if h in {"quasi", "geen"}:
        return False
    return _optional_str(row.get("type")) in REDACTED_TYPES


def herleidbaarheid_toegestaan(verdict, type_):
    """Welke herleidbaarheid past bij dit oordeel op dit type.

    De vier waarden zijn geen glijdende schaal maar twee paren: ``direct``/``zwak``
    zijn identificatoren (vraag A), ``quasi``/``geen`` zijn het niet (vraag B of
    ruis). ``zwak`` betekent "naamdeel", niet "een beetje herleidbaar". Daaruit
    volgen twee regels:

    - een ``vals_alarm`` is per definitie geen identificator → ``quasi``/``geen``;
    - een ``lek`` op een type dat de redactor hoort weg te nemen is wél een
      identificator → ``direct``/``zwak``. Als ``quasi`` of ``geen`` verdwijnt een
      bevestigd naamlek stil uit vraag A (``is_directe_lek``).

    Bij een ``lek`` op een ander type blijft alles open: het detectortype is geen
    grondwaarheid, een naam kan als LOCATION binnenkomen.
    """
    if verdict == "vals_alarm":
        return frozenset({"quasi", "geen"})
    if verdict == "lek" and _optional_str(type_) in REDACTED_TYPES:
        return frozenset({"direct", "zwak"})
    return HERLEIDBAARHEID


QUASI_CATEGORIEEN = frozenset(
    {
        "niet-herleidbare datum",
        "leeftijdsomschrijving",
        "beroep/rol",
        "ziektenaam/afkorting",
        "medicijn/supplement",
        "organisatie, geen persoon",
    }
)
"""Vals-alarmcategorieën die wél echte inhoud over de casus zijn: geen
identificator, maar mozaïek-oppervlak voor vraag B (datum, leeftijd, beroep,
aandoening — medicijn als stand-in daarvoor — en instelling als
behandellocatie). De overige categorieën zijn ruis en suggereren ``geen``."""


def herleidbaarheid_suggestie(verdict, type_, category):
    """De suggestie achter Enter in de reviewlus.

    Bij een vals alarm beslist de categorie, niet het type: een ziektenaam die
    als PERSON binnenkwam is nog steeds een aandoening en dus ``quasi``. Zonder
    categorie valt het terug op het type (DATE_TIME/LOCATION zijn ``quasi``).
    """
    if verdict == "vals_alarm":
        if category in QUASI_CATEGORIEEN:
            return "quasi"
        if category is None and _optional_str(type_) in {"DATE_TIME", "LOCATION"}:
            return "quasi"
        return "geen"
    return herleidbaarheid_default(type_)


def herleidbaarheid_twijfel(row):
    """Waarom het herleidbaarheidsoordeel op deze regel herzien moet, of ``None``.

    Eerst de harde regels uit ``herleidbaarheid_toegestaan`` (oude regels van
    vóór de guard). Daarna een zachte: een categorie uit ``QUASI_CATEGORIEEN``
    met ``geen``. Een echte datum of aandoening is ``quasi`` — "vals alarm" zegt
    alleen "geen directe identificator". Zacht omdat de reviewer ``geen`` mag
    houden als er geen echte waarde staat; daarom niet geweigerd bij schrijven.
    """
    h = row.get("herleidbaarheid")
    if h is None:
        return None
    toegestaan = herleidbaarheid_toegestaan(row.get("verdict"), row.get("type"))
    if h not in toegestaan:
        return (
            f"{h} past niet bij {row.get('verdict')} op {row.get('type')}; "
            f"kies uit {'/'.join(sorted(toegestaan))}"
        )
    if row.get("verdict") == "lek" and row.get("category") == "initialen":
        return (
            "lek op initialen: staat er een achternaam bij? zo niet, dan vals_alarm "
            "met categorie 'losse initialen' (besluit 05-12)"
        )
    if row.get("verdict") == "lek" and row.get("type") == "PERSON" and not row.get("rol"):
        return "naamlek zonder rol; cliënt of derde (besluit 15-10)"
    if row.get("category") in QUASI_CATEGORIEEN and h == "geen":
        return (
            f"{row.get('category')} is echte inhoud over de casus en dus quasi; "
            "geen alleen als er geen echte waarde staat"
        )
    return None


def _optional_herleidbaarheid(value):
    parsed = _optional_str(value)
    if parsed is not None and parsed not in HERLEIDBAARHEID:
        raise ValueError(
            f"onbekende herleidbaarheid: {parsed!r}; kies uit {sorted(HERLEIDBAARHEID)}"
        )
    return parsed

CANARY_KINDS = frozenset({"redactor_miss", "redactor_partial"})
"""Canary-vondsten met bekende ground truth — daar valt niets te beoordelen."""

_RX_MASK = re.compile(r"#{3,}")
_MASK_SNIPPET_RADIUS = 30  # spiegelt SNIPPET_RADIUS in shadowlab/analyze/layer_presidio.py

REVIEWABLE_STREAMS = frozenset({"productie", "gemengd", "onbekend"})
"""Canary-tekst is verzonnen; een 'lek' daarin is geen lek naar buiten."""

UNSAFE_FILTER_CATEGORIES = frozenset({"familie-/relatiewoord"})
"""Voorspellingen die je wél meet maar nooit blind wegfiltert.

Gemeten, niet aangenomen: het enige echte lek dat het ruisfilter in de eerste
reviewronde verborg, kwam van deze regel. De andere
categorieën verborgen er nul. ``RX_RELATIE`` classificeert op de héle
gedetecteerde tekst, dus een spanning als "mijn moeder <naam>" verdwijnt
compleet zodra het relatiewoord matcht.

Aanscherpen op één waarneming is gokken; hem uit de filterset houden is dat
niet. Zodra er meer oordelen liggen kan dit terug — dan met bewijs.
"""


def safe_filter_categories() -> frozenset[str]:
    """Categorieën die ``review --filter`` mag verbergen."""
    return frozenset(FP_CATEGORIES) - UNSAFE_FILTER_CATEGORIES


def _detected_hit(item: Mapping[str, Any]) -> str | None:
    """Gedetecteerde tekst, dezelfde rekensom als ``_hit_of`` in de CLI.

    ``off = min(30, start)`` en dan ``end - start`` tekens uit de snippet.
    Past die slice niet in de snippet, dan geeft ``_hit_of`` de hele snippet
    terug. Dat is het venster, niet de kandidaat; hier wordt dat ``None``,
    zodat de leesvolgorde niet op de context eromheen sorteert. Een ontbrekende
    span telt als ``[0, 0]`` — dezelfde keus als ``_hit_of`` — en levert dan
    een lege tekst op, geen stuk van de snippet.
    """
    snippet = item.get("snippet") or ""
    if not isinstance(snippet, str):
        snippet = str(snippet)
    span = item.get("span")
    if span is None:
        span = (0, 0)
    if not isinstance(span, (list, tuple)) or len(span) != 2:
        return None
    try:
        start = int(span[0] or 0)
        end = int(span[1] or 0)
    except (TypeError, ValueError):
        return None
    off = min(_MASK_SNIPPET_RADIUS, start)
    length = max(0, end - start)
    if off + length > len(snippet):
        return None
    return snippet[off : off + length]


def _last_word_starts_uppercase(text: str) -> bool:
    """Begint de laatste letter-/cijferrun met een hoofdletter?

    Zelfde woordgrens als ``laatste_woord_hoofdletter`` in de
    kenmerkenanalyse: letters en cijfers vormen een woord, leestekens en
    witruimte niet. "Anne de Vries." eindigt op "Vries", "Jean-pierre" op
    "pierre" (het koppelteken breekt de run, ``X-x`` in de vorm-signatuur),
    een cijferreeks op die reeks zelf. Geen enkele run → ``False``.
    """
    first: str | None = None
    in_word = False
    for ch in text:
        if ch.isalpha() or ch.isdigit():
            if not in_word:
                first = ch
                in_word = True
        else:
            in_word = False
    return first is not None and first.isupper()


def _review_queue_sort_key(item: Mapping[str, Any]) -> tuple[int, int]:
    """``(reden, kleine-letter-einde)``. Lager = eerder lezen.

    Een lege of onleesbare kandidaat telt niet als hoofdletter-einde: die
    promoveren we niet, ook niet als de snippet toevallig op een naam eindigt.
    """
    has_reason = 0 if not item.get("predicted_fp_reason") else 1
    hit = _detected_hit(item)
    capital_ending = hit is not None and _last_word_starts_uppercase(hit)
    return (has_reason, 0 if capital_ending else 1)


def sort_review_queue(items: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Leesvolgorde van de reviewwachtrij. Sorteersleutel, geen filter.

    Gemeten op een kleine set beoordeelde kandidaten. Geen enkel lek had een
    voorspelde ruisreden en geen enkel lek eindigde op een woord in kleine
    letters. Met beide regels samen hoefde ruwweg een kwart van de lijst
    gelezen te worden om alle lekken te vinden. Sorteren op detectorscore
    deed het slechter dan schudden; die score speelt hier geen rol.

    Regel 1 weegt zwaarder dan regel 2. De sleutel is het tupel
    ``(heeft predicted_fp_reason, eindigt op een kleine-letterwoord)``, niet
    de som uit ``decide_review_kenmerken.py``. De som legt wie aan precies
    één regel voldoet in één middenband; hier wint "geen reden" ook van een
    hoofdletter-einde mét reden. De bovenste groep blijft dezelfde als in de
    meting. Binnen een gelijke sleutel blijft de bestaande volgorde staan
    (de CLI levert nieuwste batch eerst); ``sorted`` is stabiel.

    "Eindigt op een woord in kleine letters" slaat op de gedetecteerde tekst,
    niet op de snippet. Het laatste woord is de laatste aaneengesloten run
    van letters en cijfers. "Anne de Vries" eindigt op "Vries" en gaat dus
    voor, een losse hoofdletter-naam ook, "VRIES" ook. Een komma of punt erachter verandert dat niet.
    Een leeg span, een span die buiten de snippet valt, of een kandidaat
    zonder zo'n run wordt niet naar voren gehaald.

    Niets valt weg. ``--filter`` is een ander mechanisme en draait vóór deze
    functie; wat hij laat staan, blijft hier staan, ook onderaan.

    **Alleen residuals schuiven.** Een redaction-item stelt de andere vraag
    ("dit is weggehaald, klopt dat?") en krijgt van ``_predict_fp`` per
    definitie nooit een voorspelde reden. Zonder deze uitzondering zou regel 1
    élke redactie boven élk residual mét reden zetten — een herschikking die
    nergens gemeten is en die de over-redactiemeting stilletjes naar voren
    haalt. Ze houden daarom hun plek in de rij; de residuals eromheen worden
    onderling geordend.
    """
    ordered = list(items)
    residual_slots = [
        i for i, item in enumerate(ordered) if item.get("target") != "redaction"
    ]
    sorted_residuals = sorted(
        (ordered[i] for i in residual_slots), key=_review_queue_sort_key
    )
    for slot, item in zip(residual_slots, sorted_residuals, strict=True):
        ordered[slot] = item
    return ordered


REDACTED_TYPES = frozenset(
    {"PERSON", "ADDRESS", "EMAIL_ADDRESS", "NL_BSN", "NL_IBAN", "NL_PHONE", "POLIS"}
)
"""Typen die de redactor hoort weg te nemen.

Waarom dit onderscheid in de precisiemeting moet: LOCATION en DATE_TIME worden
wél gedetecteerd maar bewust níét geredigeerd. Een reviewer die daar "lek"
antwoordt bedoelt "ja, dat is echt een datum" — geen beleidsschending. Zonder
splitsing trekken die het precisiecijfer scheef: DATE_TIME leek een veel betere
laag dan PERSON, terwijl die twee getallen niet dezelfde vraag beantwoorden.

Zelfde verzameling als ``IN_SCOPE`` in ``scripts/shadowlab_inspect_misses.py``;
bewust gedupliceerd omdat dat script standalone draait zonder de package.
"""

NOTE_MAX_LEN = 200
_DIGIT_RUN = re.compile(r"\d{6,}")
_PII_FIELDS = frozenset(
    {
        "snippet",
        "surface",
        "text",
        "redacted_text",
        "leaked_fragments",
        "fragment",
        "hit",
    }
)

# Zelfde woordenschat als ``fp_reason()`` in het inspectiescript, zodat een
# menselijke ``category`` naast ``predicted_fp_reason`` gelegd kan worden.
FP_CATEGORIES = (
    "briefwending",
    "typewoord zonder waarde",
    "familie-/relatiewoord",
    "leeftijdsomschrijving",
    "niet-herleidbare datum",
    "beroep/rol",
    "groet of NL-werkwoord",
    "medicijn/supplement",
    "diernaam",
    "organisatie, geen persoon",
    "ziektenaam/afkorting",
    "te kort voor een naam",
    "al-gemaskeerde ###-reeks",
    "geen geldig BSN-formaat",
    "geen geldig IBAN-formaat",
    # Besluit 05-12-2026: initialen zonder achternaam zijn geen identificator.
    # Achteraan, zodat de nummers in het reviewmenu niet verschuiven.
    "losse initialen",
)

LOSSE_INITIALEN = "losse initialen"
"""Initialen zonder achternaam (``P.R.T.``, ``mw. L.``): nooit een ``lek``.

Besluit 05-12-2026: met initialen alleen
is een persoon niet of nauwelijks te herleiden, en ze redigeren maakt de tekst
voor het externe model slechter leesbaar. Initialen mét achternaam
(``W.V. Williamson``) zijn een naam en blijven een lek.
"""

VerdictKey = tuple[str, str, str, tuple[int, int] | None]


def verdicts_path(review_dir: Path) -> Path:
    return review_dir / VERDICTS_FILENAME


def verdict_key(row: Mapping[str, Any]) -> VerdictKey:
    """Identiteit van een beoordeeld item: plek, niet tekst."""
    return (
        str(row.get("batch_id") or ""),
        str(row.get("request_id") or ""),
        str(row.get("target") or ""),
        _span_tuple(row.get("span")),
    )


def append_verdict(path: Path, row: Mapping[str, Any]) -> dict[str, Any]:
    """Voeg één oordeel toe. Hersschrijft het bestand nooit.

    Een herzien oordeel hoort als nieuwe regel te verschijnen. Overschrijven
    zou het bewijs van de eerdere beslissing wissen, en dat is precies wat
    een grootboek niet mag.
    """
    record = _normalize_verdict(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def load_verdicts(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def latest_verdicts(rows: Sequence[Mapping[str, Any]]) -> dict[VerdictKey, dict[str, Any]]:
    """Per sleutel het laatste oordeel: ``reviewed_at``, dan bestandsvolgorde.

    Bestandsvolgorde is de tiebreak omdat twee regels dezelfde tijdstempel
    kunnen delen (twee toetsaanslagen in dezelfde seconde). De latere regel
    is de herziening.
    """
    latest: dict[VerdictKey, dict[str, Any]] = {}
    for row in rows:
        record = row if isinstance(row, dict) else dict(row)
        key = verdict_key(record)
        previous = latest.get(key)
        if previous is None or _reviewed_at(record) >= _reviewed_at(previous):
            latest[key] = record
    return latest


def _masked_span_text(item: Mapping[str, Any]) -> str:
    """De tekst ónder de span, teruggerekend uit de snippet.

    Volgt dezelfde rekensom als ``snippet()`` in de analyze-laag: die knipt op
    ``start - SNIPPET_RADIUS``, dus de span begint op ``min(radius, start)`` in
    de snippet. Valt terug op de hele snippet als de span erbuiten valt — dat
    is bewust conservatief: bij twijfel houden we het item in de wachtrij.
    """
    snippet = str(item.get("snippet") or "")
    span = item.get("span")
    if span is not None:
        start, end = int(span[0] or 0), int(span[1] or 0)
    else:
        start, end = int(item.get("start") or 0), int(item.get("end") or 0)
    off = min(_MASK_SNIPPET_RADIUS, start)
    length = max(0, end - start)
    if off + length > len(snippet):
        return snippet
    return snippet[off : off + length]


def _is_masked_noise(item: Mapping[str, Any]) -> bool:
    """Een span die (vrijwel) volledig uit een ``###``-masker bestaat.

    Zulke spans zijn al geredigeerd en bevatten per definitie geen PII. Een
    NER-laag die over de gemaskeerde uitvoer heen leest, flagt zo'n
    ``##########``-reeks opnieuw als DATE_TIME/LOCATION/PERSON — dubbele
    redactie, geen lek. In de eerste meting was dit bijna elk
    redaction-item en een groot deel van de hele reviewwachtrij, terwijl geen
    enkele ervan een bevestigd lek was. ``_predict_fp`` sloeg de heuristiek op
    redaction-items bewust over ("artefact van de vorm"), waardoor ze
    ongefilterd in de wachtrij kwamen; hier houden we ze er juist uit.

    De ``< 3``-drempel is conservatief: een gedeeltelijke redactie zoals
    ``mevrouw ###### op de Zwiersen`` houdt een achternaam over het masker heen
    en blijft dus in de wachtrij. Alleen spans die na het weghalen van het
    masker minder dan drie alfanumerieke tekens overhouden, worden onderdrukt.
    """
    hit = _masked_span_text(item)
    if not _RX_MASK.search(hit):
        return False
    rest = re.sub(r"[^0-9A-Za-zÀ-ÿ]", "", _RX_MASK.sub("", hit))
    return len(rest) < 3


def pending_items(
    findings: Sequence[Mapping[str, Any]],
    verdicts: Sequence[Mapping[str, Any]],
    *,
    batch_id: str,
) -> list[dict[str, Any]]:
    """Vondsten zonder oordeel, gegroepeerd op de verdict-sleutel.

    Twee lagen op dezelfde span zijn één item: het oordeel gaat over de
    plek, niet over de laag. Een ``record_schoon``-oordeel sluit alle
    openstaande items van dat record — dat is de noemer die ``residual_count``
    niet heeft.
    """
    latest = latest_verdicts(verdicts)
    clean_records = {
        key[1]
        for key, row in latest.items()
        if key[0] == batch_id
        and key[2] == "record"
        and row.get("verdict") == "record_schoon"
    }

    groups: dict[tuple[str, str, tuple[int, int]], list[Mapping[str, Any]]] = {}
    order: list[tuple[str, str, tuple[int, int]]] = []
    for finding in findings:
        if not _is_reviewable(finding):
            continue
        request_id = str(finding.get("request_id") or "")
        if request_id in clean_records:
            continue
        target = _finding_target(finding)
        span = _finding_span(finding)
        if target is None or span is None:
            continue
        key = (request_id, target, span)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(finding)

    pending: list[dict[str, Any]] = []
    for request_id, target, span in order:
        item = _group_to_item(groups[(request_id, target, span)], batch_id, target, span)
        if verdict_key(item) in latest:
            continue
        if _is_masked_noise(item):
            # Al-gemaskeerde ###-reeks: dubbele redactie, geen PII. Uit de
            # wachtrij, niet uit de findings — het blijft auditeerbaar.
            continue
        pending.append(item)
    return pending


def herzie_items(
    findings: Sequence[Mapping[str, Any]],
    verdicts: Sequence[Mapping[str, Any]],
    *,
    batch_id: str,
) -> list[dict[str, Any]]:
    """Al beoordeelde items waarvan de herleidbaarheid herzien moet.

    Spiegel van ``pending_items``: zelfde groepering, maar dan de items wél met
    een oordeel, en alleen als ``herleidbaarheid_twijfel`` iets zegt. Het vorige
    oordeel en de reden gaan mee, zodat de reviewer ziet wat er schuurde. Het
    nieuwe oordeel wordt een gewone nieuwe regel; ``latest_verdicts`` maakt het
    leidend en de oude regel blijft staan.
    """
    latest = latest_verdicts(verdicts)
    groups: dict[tuple[str, str, tuple[int, int]], list[Mapping[str, Any]]] = {}
    order: list[tuple[str, str, tuple[int, int]]] = []
    for finding in findings:
        if not _is_reviewable(finding):
            continue
        target = _finding_target(finding)
        span = _finding_span(finding)
        if target is None or span is None:
            continue
        key = (str(finding.get("request_id") or ""), target, span)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(finding)

    items: list[dict[str, Any]] = []
    for request_id, target, span in order:
        item = _group_to_item(groups[(request_id, target, span)], batch_id, target, span)
        previous = latest.get(verdict_key(item))
        if previous is None:
            continue
        reden = herleidbaarheid_twijfel(previous)
        if reden is None:
            continue
        item["vorig_oordeel"] = {
            key: previous.get(key) for key in ("verdict", "category", "herleidbaarheid")
        }
        item["twijfel"] = reden
        items.append(item)
    return items


def batch_review_state(
    findings: Sequence[Mapping[str, Any]],
    verdicts: Sequence[Mapping[str, Any]],
    *,
    batch_id: str,
) -> dict[str, Any]:
    """Hoeveel van déze batch is beoordeeld, en wat kwam eruit.

    Bestaat omdat het nachtrapport tot nu toe alleen ``residual_count``
    toonde: een teller zonder betekenis. Na een reviewronde bleek veruit
    het meeste vals alarm — het gerapporteerde getal stond dus een
    orde van grootte te hoog, en niets in het rapport liet dat zien.

    Dezelfde groepering als :func:`pending_items` (één item per plek, niet per
    laag), zodat de noemer hier en in de reviewlus hetzelfde betekent.
    """
    latest = latest_verdicts(verdicts)
    counts: Counter[str] = Counter()
    keys: set[tuple[str, str, tuple[int, int]]] = set()

    for finding in findings:
        if not _is_reviewable(finding):
            continue
        request_id = str(finding.get("request_id") or "")
        target = _finding_target(finding)
        span = _finding_span(finding)
        if target is None or span is None:
            continue
        keys.add((request_id, target, span))

    clean_records = {
        key[1]
        for key, row in latest.items()
        if key[0] == batch_id
        and key[2] == "record"
        and row.get("verdict") == "record_schoon"
    }

    judged = 0
    for request_id, target, span in keys:
        row = latest.get((batch_id, request_id, target, span))
        if row is not None:
            counts[str(row.get("verdict") or "")] += 1
            judged += 1
        elif request_id in clean_records:
            counts["record_schoon"] += 1
            judged += 1

    return {
        "reviewable": len(keys),
        "judged": judged,
        "open": len(keys) - judged,
        "lek": counts.get("lek", 0),
        "vals_alarm": counts.get("vals_alarm", 0),
        "onduidelijk": counts.get("onduidelijk", 0),
        "record_schoon": counts.get("record_schoon", 0),
    }


def precision_summary(verdicts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Precisie = ``lek / (lek + vals_alarm)``; ``None`` bij noemer nul.

    Onduidelijk telt wel in de totalen maar niet in de noemer: een
    onbesliste regel als vals alarm rekenen zou de precisie vleien.
    """
    latest = latest_verdicts(verdicts)
    totals: Counter[str] = Counter()
    by_type: dict[str, Counter[str]] = {}
    by_layer: dict[str, Counter[str]] = {}
    by_recognizer: dict[str, Counter[str]] = {}
    over: Counter[str] = Counter()

    for row in latest.values():
        verdict = str(row.get("verdict") or "")
        if verdict:
            totals[verdict] += 1
        target = row.get("target")
        if target == "residual" and verdict in {"lek", "vals_alarm"}:
            type_name = str(row.get("type") or "") or "(onbekend)"
            by_type.setdefault(type_name, Counter())[verdict] += 1
            layers = row.get("layers") or []
            if not layers:
                by_layer.setdefault("(geen)", Counter())[verdict] += 1
            for layer in layers:
                name = str(layer) or "(geen)"
                by_layer.setdefault(name, Counter())[verdict] += 1
        if target == "redaction" and verdict in {"lek", "vals_alarm", "onduidelijk"}:
            # Een NER-laag die een ``###``-masker opnieuw als entiteit leest is
            # geen redactiebeslissing van de redactor: in de eerste ronde
            # waren dat bijna alle "onterechte" redacties, en meegeteld
            # stond er "100% over-redactie" in elk nachtrapport.
            if row.get("category") == "al-gemaskeerde ###-reeks":
                over["artefact"] += 1
                continue
            over[verdict] += 1
            if verdict in {"lek", "vals_alarm"}:
                rec = str(row.get("recognizer") or "") or "(onbekend)"
                by_recognizer.setdefault(rec, Counter())[verdict] += 1

    in_scope: Counter[str] = Counter()
    out_scope: Counter[str] = Counter()
    for type_name, bucket in by_type.items():
        target_bucket = (
            in_scope if type_name in REDACTED_TYPES else out_scope
        )
        for verdict_name, count in bucket.items():
            target_bucket[verdict_name] += count

    return {
        "totals": {name: totals.get(name, 0) for name in sorted(VERDICTS)},
        # Het kopcijfer: alleen typen die de redactor hoort weg te nemen.
        # Een "lek" op LOCATION of DATE_TIME is geen gemiste redactie.
        "in_scope": {
            "lek": in_scope.get("lek", 0),
            "vals_alarm": in_scope.get("vals_alarm", 0),
            "precision": _precision(
                in_scope.get("lek", 0), in_scope.get("vals_alarm", 0)
            ),
        },
        "out_of_scope": {
            "lek": out_scope.get("lek", 0),
            "vals_alarm": out_scope.get("vals_alarm", 0),
            "precision": _precision(
                out_scope.get("lek", 0), out_scope.get("vals_alarm", 0)
            ),
        },
        "by_type": _precision_buckets(by_type),
        "by_layer": _precision_buckets(by_layer),
        "by_recognizer": _precision_buckets(by_recognizer),
        "over_redaction": {
            "lek": over.get("lek", 0),
            "vals_alarm": over.get("vals_alarm", 0),
            "onduidelijk": over.get("onduidelijk", 0),
            "artefact": over.get("artefact", 0),
            "rate": _ratio(over.get("vals_alarm", 0), over.get("lek", 0)),
        },
    }


def heuristic_agreement(verdicts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Hoe vaak bevestigde de mens de voorspelling ``predicted_fp_reason``.

    Alleen items waar de heuristiek "dit is vals alarm" voorspelde. Het
    getal dat ertoe doet is ``hidden_leak``: het filter haalde een écht lek
    uit de dagelijkse review voordat iemand het zag.
    """
    confirmed_fp = 0
    hidden_leak = 0
    unresolved = 0
    predicted_fp = 0
    for row in latest_verdicts(verdicts).values():
        if row.get("target") != "residual":
            continue
        if not row.get("predicted_fp_reason"):
            continue
        predicted_fp += 1
        verdict = row.get("verdict")
        if verdict == "vals_alarm":
            confirmed_fp += 1
        elif verdict == "lek":
            hidden_leak += 1
        elif verdict == "onduidelijk":
            unresolved += 1
    return {
        "predicted_fp": predicted_fp,
        "confirmed_fp": confirmed_fp,
        "hidden_leak": hidden_leak,
        "unresolved": unresolved,
        "hidden_leak_rate": _ratio(hidden_leak, confirmed_fp),
    }


def batch_stream(summary: Mapping[str, Any]) -> str:
    """Stroomlabel van een summary, met dezelfde afleiding als het inspectiescript.

    Oude summaries zonder ``stream``-veld moeten hier hetzelfde land belanden
    als in de dagelijkse review, anders loopt de wachtrij uit de pas met het
    getal in het rapport.
    """
    value = summary.get("stream")
    if value in {"canary", "productie", "gemengd", "onbekend"}:
        return str(value)
    injections = summary.get("injections") or {}
    total = int(injections.get("total", summary.get("injections_seen", 0)) or 0)
    if total > 0:
        return "canary"
    if (
        summary.get("strict_recall") is not None
        or summary.get("redactor_recall") is not None
    ):
        return "canary"
    return "onbekend"


# ------------------------------------------------------------------ intern


def _normalize_verdict(row: Mapping[str, Any]) -> dict[str, Any]:
    leaked = sorted(key for key in row if key in _PII_FIELDS)
    if leaked:
        raise ValueError(
            "een verdict mag geen brontekst bevatten "
            f"({', '.join(leaked)}); het grootboek is permanent en deelbaar"
        )
    if row.get("verdict") == "lek" and row.get("category") == LOSSE_INITIALEN:
        raise ValueError(
            "losse initialen zijn geen lek (besluit 05-12-2026); kies vals_alarm, "
            "of laat de categorie weg als er een achternaam bij staat"
        )

    target = str(row.get("target") or "")
    if target not in TARGETS:
        raise ValueError(f"onbekend target: {target!r}")
    verdict = str(row.get("verdict") or "")
    if verdict not in VERDICTS:
        raise ValueError(f"onbekend verdict: {verdict!r}")

    span = row.get("span")
    if target == "record":
        span_out: list[int] | None = None
    else:
        parsed = _span_tuple(span)
        if parsed is None:
            raise ValueError("span is verplicht voor residual- en redaction-oordelen")
        span_out = [parsed[0], parsed[1]]

    note = _capped_note(row.get("note"))
    score = row.get("score")
    score_out: float | None
    if score is None or score == "":
        score_out = None
    else:
        score_out = float(score)

    layers = row.get("layers") or []
    if isinstance(layers, str):
        layers = [layers]

    herleidbaarheid = _optional_herleidbaarheid(row.get("herleidbaarheid"))
    if herleidbaarheid is not None:
        toegestaan = herleidbaarheid_toegestaan(verdict, row.get("type"))
        if herleidbaarheid not in toegestaan:
            raise ValueError(
                f"herleidbaarheid {herleidbaarheid!r} past niet bij {verdict} op "
                f"{_optional_str(row.get('type'))}; kies uit {sorted(toegestaan)}"
            )

    rol = _optional_str(row.get("rol"))
    if rol is not None:
        if rol not in ROLLEN:
            raise ValueError(f"onbekende rol: {rol!r}; kies uit {sorted(ROLLEN)}")
        if verdict != "lek":
            raise ValueError("rol hoort alleen bij een lek: wiens naam bleef er staan")

    return {
        "review_version": int(row.get("review_version") or REVIEW_VERSION),
        "batch_id": str(row.get("batch_id") or ""),
        "request_id": str(row.get("request_id") or ""),
        "target": target,
        "span": span_out,
        "type": _optional_str(row.get("type")),
        "layers": [str(layer) for layer in layers if layer],
        "recognizer": _optional_str(row.get("recognizer")),
        "score": score_out,
        "verdict": verdict,
        "category": _optional_str(row.get("category")),
        "predicted_fp_reason": _optional_str(row.get("predicted_fp_reason")),
        "herleidbaarheid": herleidbaarheid,
        "rol": rol,
        "reviewer": str(row.get("reviewer") or ""),
        "reviewed_at": str(row.get("reviewed_at") or datetime.now(UTC).isoformat()),
        "note": note,
    }


def _capped_note(raw: Any) -> str | None:
    if raw is None:
        return None
    note = str(raw).strip()
    if not note:
        return None
    if _DIGIT_RUN.search(note):
        raise ValueError(
            "note mag geen reeks van zes of meer cijfers bevatten "
            "(BSN, telefoonnummer, IBAN-achtig); het grootboek is permanent "
            "en deelbaar"
        )
    if len(note) > NOTE_MAX_LEN:
        note = note[:NOTE_MAX_LEN]
    return note


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _span_tuple(span: Any) -> tuple[int, int] | None:
    if span is None:
        return None
    if isinstance(span, (list, tuple)) and len(span) == 2:
        if span[0] is None or span[1] is None:
            return None
        return (int(span[0]), int(span[1]))
    return None


def _reviewed_at(row: Mapping[str, Any]) -> str:
    return str(row.get("reviewed_at") or "")


def _is_reviewable(finding: Mapping[str, Any]) -> bool:
    if finding.get("kind") in CANARY_KINDS:
        return False
    if finding.get("canary") is True:
        return False
    return True


def _finding_target(finding: Mapping[str, Any]) -> str | None:
    kind = finding.get("kind")
    if kind in CANARY_KINDS:
        return None
    if kind == "redaction":
        return "redaction"
    return "residual"


def _finding_span(finding: Mapping[str, Any]) -> tuple[int, int] | None:
    if finding.get("start") is not None and finding.get("end") is not None:
        return (int(finding["start"]), int(finding["end"]))
    if finding.get("token_start") is not None and finding.get("token_end") is not None:
        return (int(finding["token_start"]), int(finding["token_end"]))
    return None


def _group_to_item(
    group: Sequence[Mapping[str, Any]],
    batch_id: str,
    target: str,
    span: tuple[int, int],
) -> dict[str, Any]:
    representative = max(group, key=lambda item: float(item.get("score") or 0.0))
    layers = sorted(
        {
            str(item.get("layer"))
            for item in group
            if item.get("layer")
        }
    )
    return {
        "batch_id": batch_id,
        "request_id": str(representative.get("request_id") or ""),
        "target": target,
        "span": [span[0], span[1]],
        "type": _optional_str(representative.get("type")),
        "layers": layers,
        "recognizer": _optional_str(representative.get("recognizer")),
        "score": (
            float(representative["score"])
            if representative.get("score") is not None
            else None
        ),
        "snippet": representative.get("snippet") or "",
    }


def _precision(lek: int, vals_alarm: int) -> float | None:
    denom = lek + vals_alarm
    if denom == 0:
        return None
    return lek / denom


def _ratio(numerator: int, other: int) -> float | None:
    denom = numerator + other
    if denom == 0:
        return None
    return numerator / denom


def _precision_buckets(
    buckets: Mapping[str, Counter[str]],
) -> dict[str, dict[str, Any]]:
    return {
        name: {
            "lek": counts.get("lek", 0),
            "vals_alarm": counts.get("vals_alarm", 0),
            "precision": _precision(counts.get("lek", 0), counts.get("vals_alarm", 0)),
        }
        for name, counts in sorted(buckets.items())
    }


__all__ = [
    "UNSAFE_FILTER_CATEGORIES",
    "HERLEIDBAARHEID",
    "QUASI_CATEGORIEEN",
    "herleidbaarheid_default",
    "herleidbaarheid_suggestie",
    "herleidbaarheid_toegestaan",
    "herleidbaarheid_twijfel",
    "herzie_items",
    "is_derde_naam",
    "is_directe_lek",
    "ROLLEN",
    "safe_filter_categories",
    "batch_review_state",
    "CANARY_KINDS",
    "FP_CATEGORIES",
    "LOSSE_INITIALEN",
    "NOTE_MAX_LEN",
    "REVIEW_VERSION",
    "REVIEWABLE_STREAMS",
    "TARGETS",
    "VERDICTS",
    "VERDICTS_FILENAME",
    "append_verdict",
    "batch_stream",
    "heuristic_agreement",
    "latest_verdicts",
    "load_verdicts",
    "pending_items",
    "precision_summary",
    "sort_review_queue",
    "verdict_key",
    "verdicts_path",
]
