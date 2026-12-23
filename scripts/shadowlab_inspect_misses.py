#!/usr/bin/env python3
"""
Toon de productievondsten waarin de redactor PII liet staan, in de console.

De monitor zegt "minstens N gemist" maar toont bewust geen tekst. Dit script
laat je diezelfde N met eigen ogen beoordelen: is het echt een naam, of weer
een ziektenaam die als PERSON scoort.

Gebruik
-------
    python3 scripts/shadowlab_inspect_misses.py                 # alle kandidaat-missers
    python3 scripts/shadowlab_inspect_misses.py --batch 20260816
    python3 scripts/shadowlab_inspect_misses.py --type PERSON
    python3 scripts/shadowlab_inspect_misses.py --all-residuals # ook de weggefilterde ruis
    python3 scripts/shadowlab_inspect_misses.py --json          # machineleesbaar

Draait volledig lokaal op ``~/shadowlab/findings`` en schrijft niets weg. De
uitvoer is echte dossiertekst: niet in een AI-sessie draaien, en nooit in een
issue, chat of pull request plakken.

Wat je te zien krijgt
---------------------
De snippet uit ``findings-*.jsonl``: de vondst met 30 tekens context aan beide
kanten, zoals de analyselaag hem vastlegde. Het gevonden fragment staat tussen
``»»»`` en ``«««``.

Meer context dan die 30 tekens is er lokaal niet. De geëxporteerde batches met
volledige tekst worden direct na analyse gewist (dataminimalisatie); het hele
record staat alleen nog in de vault op de VPS. In de praktijk volstaat de
snippet: alle vondsten tot nu toe waren eraan te beoordelen. Blijkt er ooit
een geval waar dat niet lukt, dan is ``Vault.fetch_shadow_by_request_ids`` op
de VPS de weg — dat is bewust geen kant-en-klaar script, want het haalt
ontsleutelde cliënttekst van de server.

Selectie
--------
Dezelfde filtering als de dagmonitor, zodat het aantal overeenkomt met het
getal in het rapport:

* alleen batches met stroom ``productie``/``gemengd``/``onbekend``;
* vondsten met een bekend ruispatroon vallen af (``###``-maskers, familiewoorden,
  ziektenamen, briefwendingen);
* alleen typen die de redactor hoort te redigeren — LOCATION en DATE_TIME
  worden wel gedetecteerd maar niet geredigeerd en tellen niet mee.

``--all-residuals`` zet die twee filters uit en toont álles, met de reden erbij
waarom iets normaal wegvalt.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

# Typen die de redactor hoort weg te nemen (de canary-typeset).
IN_SCOPE = frozenset(
    {"PERSON", "ADDRESS", "EMAIL_ADDRESS", "NL_BSN", "NL_IBAN", "NL_PHONE", "POLIS"}
)

# Contextstraal waarmee de analyselagen de snippet schreven
# (shadowlab/analyze/layer_presidio.py: SNIPPET_RADIUS).
SNIPPET_RADIUS = 30


# Bekende valse positieven — gesynchroniseerd met ~/shadowlab/.cowork/build_report.py.
# 17-08-2026 geherkalibreerd: classificeer de GEDETECTEERDE tekst, niet de context.
# Getoetst aan 429 canary-vondsten met bekende inhoud; daarvan valt er nul weg.
_RELATIE = (r"(man|vrouw|vriend|vriendin|partner|moeder|vader|ouders?|dochter|zoon|kind(eren)?"
            r"|nichtje|neefje|nicht|neef|broer|zus|oma|opa|schoon\w+|zwager|echtgenoot|echtgenote|familie)")
RX_RELATIE  = re.compile(rf"\b(mijn|m'n|onze|zijn|haar|de|een)\s+{_RELATIE}\b", re.I)
RX_RELATIE2 = re.compile(rf"\b{_RELATIE}\s+van\s+(mij|ons|hem|haar)\b", re.I)
RX_ROL = re.compile(r"\b(\w*arts(en)?|osteopaat|cardioloog|neuroloog"
                    r"|neurochirurg|chirurg|internist|fysio\w*|apotheker|specialist|therapeut"
                    r"|verpleegkundige|psycholoog|psychiater|verloskundige|di[eë]tist|patiënt|patient"
                    r"|cliënt|client|behandelaar|zorgverlener|heilpraktiker|praktijk\w*)\b", re.I)
RX_DESCR = re.compile(r"\b\d{1,3}\s*[- ]?\s*jarige?\b", re.I)
RX_BRIEF = re.compile(r"^(beste|geachte|hooggeachte)\b", re.I)
# Verruimd op 22-09-2026 (veldlabels met interpunctie en eigenaarwoord). Gemeten effect in
# de eerste maand: NUL — oud en nieuw voorspellen dezelfde valse alarmen. De uitbreiding blijft staan omdat de patronen over een
# gesloten verzameling veldlabels lopen en aantoonbaar geen naam kunnen raken
# (tests/test_fp_reason.py), niet omdat ze iets hebben opgelost. Wat de gemiste wél zijn,
# staat in --agreement: kale losse woorden, geen labels. Dat vraagt woordenlijsten en dus
# mensenogen op de tekst.
# Alleen ``groet`` en vaste meerwoordsformules krijgen slotleestekens; zo wordt ``Ben,`` geen ruis.
RX_GROET = re.compile(r"^(hallo|hoi|hey|dag|beste|geachte|ich|telefonisch|schriftelijk|bedankt|dank|ben|heb|had"
                      r"|was|ik|wij|met|bij|van|voor|goedemorgen|goedendag|goedemiddag|goedenavond"
                      r"|(?:groet(en|jes)?|(?:met\s+)?(?:vriendelijke|hartelijke)\s+groet(en)?)\s*[,.:;!?]?)$", re.I)
# Alleen deze vaste eigenaarwoorden mogen om een label staan; vrije tekst blijft buiten de match.
_TYPE_EIGENAAR = r"(?:cliënt|client|patiënt|patient|betrokkene)"
# Afkortingen ``Tel``/``Telefoonnr`` en ``Geb. datum`` zijn gangbare veldlabels zonder waarde.
_TYPE_KERN = (r"(?:(?:e[ -]?mail|mail)(?:\s*adres)?|mobiele?(?:\s+(?:nummer|telefoon))?"
              r"|tel(?:efoon)?(?:\s*\.?\s*(?:nr\.?|nummer))?|nummer|adres|postadres|postcode"
              r"|woonplaats|geb(?:oorte)?\.?\s*datum|bsn|iban|polis(?:nummer)?|contactgegevens)")
# Een dubbele punt sluit een veldlabel af; de ankers voorkomen een match op tekst of een naam ernaast.
RX_TYPEWOORD = re.compile(
    rf"^(?:{_TYPE_EIGENAAR}\s*:\s*)?{_TYPE_KERN}(?:\s+(?:van\s+)?{_TYPE_EIGENAAR})?\s*[:;]?$",
    re.I,
)
RX_ORG = re.compile(r"\b(U?MC|ziekenhuis|kliniek|apotheek|centrum|zorggroep|huisartsenpraktijk"
                    r"|praktijk|instituut|stichting|vereniging|DVN)\b")
RX_ZIEKTE = re.compile(r"\b(COPD|ME|Ebsteinbarr|lyme|carcinoom|mamma|ferritine|thoracic outlet"
                       r"|fibromyalgie|artrose|reuma)\b", re.I)
RX_MASK = re.compile(r"#{3,}")
MEDICIJN = ("brintalix", "brintellix", "valeriaan", "ivermectine", "magnesium", "melatonine",
            "paracetamol", "omeprazol", "metformine", "vitamine", "rode gist",
            "resveratrol", "vitakruid", "kräuter", "krauter", "kruidenextract", "best choice")
DIER = {"daas", "dazen", "teek", "teken", "vlieg", "mug", "muggen"}

SNIPPET_RADIUS = 30  # shadowlab/analyze/layer_presidio.py

def hit_of(row):
    """De gedetecteerde tekst uit een finding: snippet = tekst[start-30 : end+30]."""
    snip = row.get("snippet") or ""
    start, end = row.get("start") or 0, row.get("end") or 0
    off = min(SNIPPET_RADIUS, start)
    length = max(0, end - start)
    if off + length > len(snip):
        return snip
    return snip[off:off + length]

# ---- formaatvalidatie voor gestructureerde typen ----
# De LLM-laag labelt zonder te valideren: 'BSN 123456AB789' kwam zo als
# NL_BSN binnen, terwijl dat door de letters geen burgerservicenummer kán
# zijn. Een gestructureerd type dat zijn eigen formaat niet haalt, is geen
# lek. Presidio valideert zelf al (nl_bsn.py), dit vangt de andere lagen af.
RX_BSN_SHAPE = re.compile(r"\b\d{8,9}\b|\b\d{3}([.\- ])\d{3}\1\d{3}\b")
RX_IBAN_SHAPE = re.compile(r"\b[A-Z]{2}\d{2}[ ]?[A-Z0-9]{4}(?:[ ]?[A-Z0-9]{2,4}){2,5}\b", re.I)

def passes_elfproef(digits):
    """BSN-checksum: som van cijfer×gewicht (9..2, laatste -1) deelbaar door 11."""
    d = [int(c) for c in digits if c.isdigit()]
    if len(d) not in (8, 9):
        return False
    if len(d) == 8:
        d = [0] + d
    return sum(a * b for a, b in zip(d, [9, 8, 7, 6, 5, 4, 3, 2, -1], strict=True)) % 11 == 0

def iban_valid(value):
    """IBAN mod-97: verplaats de eerste vier tekens naar achteren, letters -> cijfers."""
    v = re.sub(r"[^0-9A-Za-z]", "", value).upper()
    if not (15 <= len(v) <= 34) or not re.match(r"^[A-Z]{2}\d{2}", v):
        return False
    rear = v[4:] + v[:4]
    try:
        n = int("".join(str(int(c, 36)) for c in rear))
    except ValueError:
        return False
    return n % 97 == 1

def fp_reason(hit, ftype=None):
    """Bekende ruisreden voor de gedetecteerde tekst, of None."""
    h = (hit or "").strip()
    if not h:
        return None
    flat = re.sub(r"\s+", " ", h.lower())
    if ftype == "NL_BSN":
        m = RX_BSN_SHAPE.search(h)
        if not m or not passes_elfproef(m.group(0)):
            return "geen geldig BSN-formaat"
    if ftype == "NL_IBAN":
        m = RX_IBAN_SHAPE.search(h)
        if not m or not iban_valid(m.group(0)):
            return "geen geldig IBAN-formaat"
    if RX_MASK.search(h):
        # Op aandeel en niet op "minder dan 3 tekens ernaast": bijna alle
        # gevallen waren letterlijk `BSN` + maskerreeks, en `BSN` is precies
        # drie tekens. Daardoor glipte juist de grootste groep er langs.
        # Dezelfde grens als ``is_mask_finding`` in de analyse-pipeline,
        # getoetst aan menselijke oordelen: nul bevestigde lekken geraakt.
        if h.count("#") / len(h) >= 0.5:
            return "al-gemaskeerde ###-reeks"
    # Losse fragmenten: een PERSON van 1-2 tekens is nooit een naam.
    if ftype == "PERSON" and len(re.sub(r"[^0-9A-Za-zÀ-ÿ]", "", h)) < 3:
        return "te kort voor een naam"
    if RX_BRIEF.match(flat): return "briefwending"
    if RX_TYPEWOORD.match(flat): return "typewoord zonder waarde"
    if RX_RELATIE.search(h) or RX_RELATIE2.search(h): return "familie-/relatiewoord"
    if RX_DESCR.search(h): return "leeftijdsomschrijving"
    if RX_ROL.search(h): return "beroep/rol"
    if RX_GROET.match(flat): return "groet of NL-werkwoord"
    if any(m in flat for m in MEDICIJN): return "medicijn/supplement"
    if flat in DIER: return "diernaam"
    if RX_ORG.search(h): return "organisatie, geen persoon"
    if RX_ZIEKTE.search(h): return "ziektenaam/afkorting"
    return None


STREAM_VALUES = ("canary", "productie", "gemengd", "onbekend")
PRODUCTION_LIKE = ("productie", "gemengd", "onbekend")

BOLD, DIM, HIT, RESET = "\033[1m", "\033[2m", "\033[7m", "\033[0m"


def load_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    if not path.exists():
        return rows
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return rows


def stream_of(summary: dict) -> str:
    """Stroom van een batch: gelezen label boven afleiding."""
    s = summary.get("stream")
    if s in STREAM_VALUES:
        return str(s)
    inj = summary.get("injections") or {}
    if int(inj.get("total", summary.get("injections_seen", 0)) or 0) > 0:
        return "canary"
    if summary.get("strict_recall") is not None or summary.get("redactor_recall") is not None:
        return "canary"
    return "onbekend"


def collect(findings_dir: Path, *, all_residuals: bool, batch: str | None,
            only_type: str | None) -> list[dict]:
    """Vondsten in productiestromen, gegroepeerd per plek in de tekst."""
    out: list[dict] = []
    for summary_path in sorted(findings_dir.glob("summary-*.json")):
        if summary_path.name.endswith(".pre-stream-backfill"):
            continue
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        bid = summary.get("batch_id")
        if not bid or (batch and batch not in bid):
            continue
        stream = stream_of(summary)
        if stream not in PRODUCTION_LIKE:
            continue

        rows = [r for r in load_jsonl(findings_dir / f"findings-{bid}.jsonl")
                if r.get("canary") is False]
        places: dict[tuple, list[dict]] = {}
        for r in rows:
            places.setdefault((r.get("request_id"), r.get("start"), r.get("end")), []).append(r)

        for (req, start, end), items in places.items():
            rep = sorted(
                items, key=lambda i: (i.get("layer") == "ollama", -(i.get("score") or 0))
            )[0]
            typ = rep.get("type")
            reason = fp_reason(hit_of(rep), typ)
            in_scope = typ in IN_SCOPE
            counted = (reason is None) and in_scope
            if not all_residuals and not counted:
                continue
            if only_type and typ != only_type:
                continue
            out.append({
                "batch_id": bid,
                "stream": stream,
                "request_id": req,
                "start": start,
                "end": end,
                "type": typ,
                "layers": sorted({i.get("layer") for i in items if i.get("layer")}),
                "score": rep.get("score"),
                "record_timestamp": rep.get("record_timestamp"),
                "snippet": rep.get("snippet") or "",
                "noise_reason": reason,
                "in_scope": in_scope,
                "counted": counted,
            })
    out.sort(key=lambda r: (r["batch_id"], str(r["request_id"]), r["start"] or 0))
    return out


def _shape_fn():
    """De vorm-signatuur uit de kenmerkenanalyse, of ``None`` als die er niet is.

    Niet hier nagebouwd: ``vorm_signatuur`` in ``decide_review_kenmerken.py``
    is de bron en heeft zijn eigen tests die bewijzen dat er geen lengte of
    inhoud in zit. Een tweede kopie zou stil uit de pas kunnen lopen met
    precies de eigenschap waarvoor hij bestaat. De import is lui en mag
    mislukken: dat module trekt ``decide/`` mee, en dit script moet ook
    zonder venv kunnen starten.
    """
    try:
        from decide_review_kenmerken import vorm_signatuur
    except Exception:
        return None
    return vorm_signatuur


def print_agreement(rows: list[dict], review_dir: Path) -> None:
    """Meet de heuristiek tegen de menselijke oordelen, en print alleen tellingen.

    Waarom dit bestaat: ``fp_reason()`` uitbreiden is een claim ("deze vormen
    zijn ruis") en die claim is machinaal te toetsen. Zonder deze modus zou
    een uitbreiding een gevoel zijn. Het getal onderaan is het enige dat over
    veiligheid gaat — een lek dat een voorspelde reden krijgt, verdwijnt uit
    de dagelijkse review voordat iemand het ziet (``shadowlab/review.py``,
    ``heuristic_agreement``).

    Twee kolommen, want ze zeggen iets anders. "gelijk" is de heuristiek die
    dezelfde reden noemt als de mens. "een reden" is élke voorspelling, ook
    een andere dan de menselijke categorie — en dát is wat een item uit beeld
    haalt. De tweede is dus altijd minstens de eerste.

    De import staat bewust in de functie: dit script draait ook standalone,
    zonder venv en zonder ``shadowlab`` op ``sys.path`` (zie de kop). Alleen
    deze modus heeft het pakket nodig, en wie hem aanroept draait uit de repo.
    """
    try:
        from shadowlab.review import (
            FP_CATEGORIES,
            latest_verdicts,
            load_verdicts,
            verdict_key,
            verdicts_path,
        )
    except ModuleNotFoundError:
        repo_root = Path(__file__).resolve().parent.parent
        sys.path.insert(0, str(repo_root))
        from shadowlab.review import (
            FP_CATEGORIES,
            latest_verdicts,
            load_verdicts,
            verdict_key,
            verdicts_path,
        )

    latest = latest_verdicts(load_verdicts(verdicts_path(review_dir)))
    false_alarms: Counter[str] = Counter()
    predicted_equal: Counter[str] = Counter()
    predicted_any: Counter[str] = Counter()
    leaks = 0
    leaks_with_reason = 0
    missed_shapes: Counter[str] = Counter()
    leak_shapes: Counter[str] = Counter()
    shape_of = _shape_fn()

    for row in rows:
        # Sleutel uit review.py zelf, niet nagebouwd: een tweede kopie van die
        # vorm is precies de stille afwijking die CLAUDE.md verbiedt.
        verdict = latest.get(verdict_key({
            "batch_id": row.get("batch_id"),
            "request_id": row.get("request_id"),
            "target": "residual",
            "span": [row.get("start"), row.get("end")],
        }))
        if verdict is None:
            continue
        oordeel = verdict.get("verdict")
        reason = row.get("noise_reason")
        hit = hit_of({"snippet": row.get("snippet"), "start": row.get("start"),
                      "end": row.get("end")})
        if oordeel == "lek":
            leaks += 1
            if reason is not None:
                leaks_with_reason += 1
            if shape_of is not None:
                leak_shapes[shape_of(hit)] += 1
        elif oordeel == "vals_alarm":
            category = verdict.get("category")
            if category in FP_CATEGORIES:
                false_alarms[str(category)] += 1
                if reason is not None:
                    predicted_any[str(category)] += 1
                else:
                    if shape_of is not None:
                        missed_shapes[shape_of(hit)] += 1
                if reason == category:
                    predicted_equal[str(category)] += 1

    print("Menselijke categorie                        vals alarm    gelijk  een reden")
    for category in FP_CATEGORIES:
        if not false_alarms[category]:
            continue
        print(f"{category:<42}{false_alarms[category]:>10}"
              f"{predicted_equal[category]:>10}{predicted_any[category]:>11}")
    print(f"{'totaal':<42}{sum(false_alarms.values()):>10}"
          f"{sum(predicted_equal.values()):>10}{sum(predicted_any.values()):>11}")
    print()
    print(f"Bevestigde lekken met voorspelde reden: {leaks_with_reason} van {leaks}")
    if leaks_with_reason:
        print("  LET OP: boven nul verbergt de heuristiek een echt lek. Dat is de dure fout;")
        print("  zie UNSAFE_FILTER_CATEGORIES in shadowlab/review.py.")

    if missed_shapes:
        print()
        print("Vorm van de valse alarmen die géén reden kregen — en van de lekken ernaast.")
        print("Alleen de signatuur (Xx/x/X/9), dus geen inhoud en geen lengte. Overlappen de")
        print("twee kolommen, dan is de vorm geen grond om iets weg te filteren.")
        print()
        print(f"{'vorm':<16}{'gemist vals alarm':>19}{'lek':>7}")
        for shape, count in missed_shapes.most_common(12):
            print(f"{shape:<16}{count:>19}{leak_shapes.get(shape, 0):>7}")


def mark(row: dict, colour: bool) -> str:
    """Snippet met het gevonden fragment gemarkeerd.

    De lagen schreven ``snippet = tekst[start-30 : end+30]``, dus binnen de
    snippet begint de vondst op ``min(30, start)``. Bij een vondst aan het
    begin van het record is er minder context en schuift dat naar links.
    """
    snip = row.get("snippet") or ""
    start, end = row.get("start") or 0, row.get("end") or 0
    off = min(SNIPPET_RADIUS, start)
    length = max(0, end - start)
    if off + length > len(snip):  # snippet afwijkend opgeslagen: niet gokken
        return snip
    before, hit, after = snip[:off], snip[off:off + length], snip[off + length:]
    if colour:
        return f"{DIM}{before}{RESET}{HIT}{hit}{RESET}{DIM}{after}{RESET}"
    return f"{before}»»»{hit}«««{after}"


def main(argv: list[str] | None = None) -> int:
    default_findings = Path(
        os.environ.get("SHADOWLAB_FINDINGS_DIR", Path.home() / "shadowlab" / "findings")
    )
    default_review = Path(
        os.environ.get("SHADOWLAB_REVIEW_DIR", Path.home() / "shadowlab" / "review")
    )
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--findings", type=Path, default=default_findings,
                   help=f"map met findings/summaries (default: {default_findings})")
    p.add_argument("--review-dir", type=Path, default=default_review,
                   help="map met verdicts.jsonl (default: SHADOWLAB_REVIEW_DIR)")
    p.add_argument("--agreement", action="store_true",
                   help="meet fp_reason tegen de menselijke oordelen; alleen tellingen, geen tekst")
    p.add_argument("--batch", default=None, help="beperk tot batch-id's die dit fragment bevatten")
    p.add_argument("--type", dest="only_type", default=None,
                   help="beperk tot één entiteitstype, bijv. PERSON")
    p.add_argument("--all-residuals", action="store_true",
                   help="geen ruis-/scopefilter; toon álle productie-residuals")
    p.add_argument("--json", action="store_true", help="machineleesbare uitvoer")
    p.add_argument("--no-colour", action="store_true", help="geen ANSI-kleuren")
    args = p.parse_args(argv)

    if not args.findings.is_dir():
        print(f"Findings-map niet gevonden: {args.findings}", file=sys.stderr)
        return 1

    rows = collect(args.findings, all_residuals=args.all_residuals or args.agreement,
                   batch=args.batch, only_type=args.only_type)

    if args.agreement:
        print_agreement(rows, args.review_dir)
        return 0

    if args.json:
        json.dump(rows, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
        return 0

    if not rows:
        print("Geen vondsten die aan de selectie voldoen.")
        return 0

    colour = not args.no_colour and sys.stdout.isatty()
    batches = sorted({r["batch_id"] for r in rows})
    counted = sum(1 for r in rows if r["counted"])

    print()
    print(f"{BOLD if colour else ''}Kandidaat-missers in productietekst{RESET if colour else ''}")
    print(f"{len(rows)} vondsten over {len(batches)} batches"
          + (f", waarvan {counted} meegeteld in het rapport" if args.all_residuals else "")
          + f" · bron: {args.findings}")
    print()

    current = None
    for i, r in enumerate(rows, 1):
        if r["batch_id"] != current:
            current = r["batch_id"]
            date = current[13:21] if len(current) > 21 else current
            head = f"── {date}  ({r['stream']})  {current}"
            print(f"{BOLD if colour else ''}{head}{RESET if colour else ''}")
        flag = "" if r["counted"] else "  [niet meegeteld]"
        print(f"  {i:>3}. {r['type']:<14} score {r.get('score')}"
              f"  lagen: {', '.join(r['layers']) or '—'}{flag}")
        print(f"       {mark(r, colour)}")
        detail = []
        if r.get("noise_reason"):
            detail.append(f"ruis: {r['noise_reason']}")
        if not r["in_scope"]:
            detail.append("buiten redactiescope")
        if r.get("record_timestamp"):
            detail.append(f"verwerkt {r['record_timestamp']}")
        if detail:
            print(f"       {DIM if colour else ''}{' · '.join(detail)}{RESET if colour else ''}")
        print(f"       {DIM if colour else ''}request {r['request_id']}"
              f"  offset {r['start']}-{r['end']}{RESET if colour else ''}")
        print()

    by_type: dict[str, int] = {}
    for r in rows:
        if r["counted"] or args.all_residuals:
            by_type[r["type"]] = by_type.get(r["type"], 0) + 1
    print(f"{BOLD if colour else ''}Samenvatting{RESET if colour else ''}")
    for t, n in sorted(by_type.items(), key=lambda kv: -kv[1]):
        print(f"  {t:<16} {n}")
    print()
    print("Dit is een ondergrens: alleen wat een vangnetlaag ná redactie nog vond.")
    print("Wat de redactor én alle lagen misten, staat hier niet in.")
    if not args.all_residuals:
        print("Draai met --all-residuals om ook de weggefilterde ruis te zien.")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
