#!/usr/bin/env python3
"""Kenmerken van de reviewwachtrij, zonder de tekst.

Twee backtests lieten zien dat decide() op de
vraag "is «X» een lek?" niet van toeval te onderscheiden is. De duiding:
dat is de vraag die de detector al gesteld heeft, en de wachtrij is per
constructie de rest waar die vraag faalde. Voordat er een nieuwe vraag aan een
model gesteld wordt, moet eerst duidelijk zijn wat de lekken van de valse
alarmen onderscheidt — en dat moet kunnen zonder dat iemand buiten de reviewer de
snippets leest.

Dit script leest dezelfde items als de backtest (``laad_items``, geïmporteerd
en niet gekopieerd) en houdt per item alleen kenmerken over: het type, de
voorspelde en de menselijke ruisreden, de detectorscore, het aantal woorden,
een vorm-signatuur, cijfers ja/nee, of de kandidaat vaker in zijn snippet
voorkomt, zijn positie, en of hij al een pseudoniemtoken is. Snippet en
kandidaat zelf komen er niet uit. ``tests/test_decide_review_kenmerken.py``
bewijst dat met een canary; die test is de reden dat dit script bestaat.

De tabellen gaan standaard alleen over typen die de redactor hoort weg te
nemen (``REDACTED_TYPES``). Een "lek" op DATE_TIME of LOCATION is geen
beleidsschending maar "ja, dit is echt een datum"; op de eerste
uitdraai was ruwweg de helft van de lekken van dat soort, en die trokken elk kenmerk
met cijfers erin scheef. ``--scope alle`` zet de splitsing uit.

Onderaan staat een sectie "leesvolgorde": hoeveel items je van boven af moet
lezen om de lekken te vinden, voor een paar tekstvrije ordeningen, in dezelfde
maat als de backtest (90% bij / alles bij, tegen toeval en het orakel). Binnen
een groep met gelijke sleutel is de volgorde toeval; daarom is elke ordening
de mediaan over 2000 schudbeurten, met de band waar 90% van de beurten in
valt. Met ``--scores`` komt de decide()-ordening er op dezelfde items bij.

Draaien:

    .venv/bin/python scripts/decide_review_kenmerken.py
    .venv/bin/python scripts/decide_review_kenmerken.py --scores /pad/naar/backtest-dump.jsonl
    .venv/bin/python scripts/decide_review_kenmerken.py --scores ~/shadowlab/review/decide_scores.jsonl

Uitvoer: per kenmerk een tabel lek / vals_alarm op stdout, en
``<shadowlab>/review/kenmerken.csv`` zonder tekstkolommen.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from decide_review_backtest import (  # noqa: E402
    SNIPPET_OFFSET,
    Item,
    laad_items,
    leeswerk_voor,
    opbrengstcurve,
    plaats_in_toeval,
)

from shadowlab.review import REDACTED_TYPES  # noqa: E402

TOKEN_RE = re.compile(r"<([A-Z][A-Z0-9_]*_[0-9a-f]{4,16})>")
"""Kopie van ``TOKEN_PATTERN`` in ``app/pseudonymizer.py``.

Bewust niet geïmporteerd: ``app`` trekt Presidio en spaCy mee, en dit script
hoort in een seconde te draaien. De test controleert dat de kopie hetzelfde
herkent.
"""

SIGNATUUR_MAX = 40
"""Langer wordt afgekapt; ook de lengte van een signatuur is informatie."""

SCORE_GRENZEN = (0.5, 0.7, 0.85)
P_LEK_GRENZEN = (0.25, 0.5, 0.75)
TOP_WAARDEN = 15
"""Meer rijen per tabel dan dit gaan naar 'overige'; de vorm-signatuur heeft er veel."""

HERHALINGEN = 2000
"""Schudbeurten per ordening; dezelfde als de toevalsbaseline in de backtest."""

_SIGNATUUR_WOORD = re.compile(r"[Xx9]+")

CSV_KOLOMMEN = (
    "request_id", "start", "end", "type", "scope", "lek",
    "category", "predicted_fp_reason", "detector_score",
    "n_woorden", "vorm", "cijfers", "herhaald", "positie", "pseudoniemtoken",
    "p_lek", "fail_open",
)
"""Vaste kolomset. ``p_lek`` en ``fail_open`` blijven leeg zonder ``--scores``."""

TABELLEN = (
    ("type", "type"),
    ("predicted_fp_reason", "voorspelde ruisreden (fp_reason)"),
    ("score_klasse", "detectorscore"),
    ("woorden_klasse", "aantal woorden"),
    ("vorm", "vorm-signatuur"),
    ("cijfers", "bevat cijfers"),
    ("herhaald", "kandidaat komt vaker voor in de snippet"),
    ("positie", "positie in de snippet"),
    ("pseudoniemtoken", "is al een pseudoniemtoken"),
)


# --------------------------------------------------------------------------
# Kenmerken
# --------------------------------------------------------------------------

def vorm_signatuur(tekst: str) -> str:
    """Vorm zonder lengte of inhoud: ``Xx x Xx`` voor "Jan de Vries", ``9`` voor een nummer.

    Elk teken wordt een klasse (``X`` hoofdletter, ``x`` kleine letter, ``9``
    cijfer, witruimte één spatie, leestekens zichzelf) en aaneengesloten
    gelijke klassen worden één teken. Zo blijft "Zoë Müller" ``Xx Xx`` en
    "0612345678" ``9``; er is geen weg terug naar de tekst.
    """
    klassen: list[str] = []
    for ch in tekst.strip():
        if ch.isspace():
            k = " "
        elif ch.isdigit():
            k = "9"
        elif ch.isalpha():
            k = "X" if ch.isupper() else "x"
        else:
            k = ch
        if not klassen or klassen[-1] != k:
            klassen.append(k)
    s = "".join(klassen)
    if len(s) > SIGNATUUR_MAX:
        s = s[:SIGNATUUR_MAX] + "…"
    return s


def laatste_woord_hoofdletter(signatuur: str) -> bool:
    """Begint het laatste woord van de signatuur met een hoofdletter?

    Op de eerste uitdraai droeg dit alle PERSON-lekken (``Xx``,
    ``x Xx``, ``X``), en alles wat op een kleine letter eindigde was vals alarm.
    Woorden zijn hier runs van letter- en cijferklassen; ``X-x``
    eindigt dus op ``x`` en ``Xx/Xx Xx`` op ``Xx``.

    Sorteersleutel, geen filter: een naam in kleine letters komt onderaan,
    niet weg. Sjabloonset v4 bestaat juist omdat NER daar faalt.
    """
    woorden = _SIGNATUUR_WOORD.findall(signatuur)
    return bool(woorden) and woorden[-1].startswith("X")


def _ja_nee(b: bool) -> str:
    return "ja" if b else "nee"


def positie_in_snippet(item: Item) -> str:
    """De snippet is symmetrisch om de kandidaat (30 tekens weerszijden), dus
    'begin' en 'eind' betekenen in de praktijk: aan de rand van het document."""
    off = min(SNIPPET_OFFSET, item.start)
    na = len(item.snippet) - (off + len(item.kandidaat))
    if off < SNIPPET_OFFSET:
        return "begin"
    if na < SNIPPET_OFFSET:
        return "eind"
    return "midden"


def is_pseudoniemtoken(item: Item) -> bool:
    """Overlapt de kandidaat met een ``<TYPE_hex>``-token in zijn snippet?

    Niet alleen 'is de kandidaat precies een token': de detector knipt soms
    een deel van een token uit, en dat deel is ook geen lek.
    """
    off = min(SNIPPET_OFFSET, item.start)
    a, b = off, off + len(item.kandidaat)
    return any(m.start() < b and a < m.end() for m in TOKEN_RE.finditer(item.snippet))


def kenmerken_van(item: Item) -> dict:
    """Alles wat over een item gezegd mag worden. Geen snippet, geen kandidaat."""
    k = item.kandidaat
    return {
        "request_id": item.request_id,
        "start": item.start,
        "end": item.end,
        "type": item.type,
        "scope": "redactie" if item.type in REDACTED_TYPES else "buiten",
        "lek": _ja_nee(item.lek),
        "category": item.category or "",
        "predicted_fp_reason": item.fp_reden or "",
        "detector_score": round(item.detector_score, 3),
        "n_woorden": len(k.split()),
        "vorm": vorm_signatuur(k),
        "cijfers": _ja_nee(any(ch.isdigit() for ch in k)),
        "herhaald": _ja_nee(item.snippet.count(k) > 1),
        "positie": positie_in_snippet(item),
        "pseudoniemtoken": _ja_nee(is_pseudoniemtoken(item)),
        "p_lek": "",
        "fail_open": "",
    }


def _klasse(waarde: float, grenzen: tuple[float, ...]) -> str:
    onder = None
    for g in grenzen:
        if waarde < g:
            return f"<{g}" if onder is None else f"{onder}–{g}"
        onder = g
    return f"≥{grenzen[-1]}"


def afgeleide_klassen(rij: dict) -> dict:
    """Klassen voor de tabellen; de ruwe waarde blijft in het csv."""
    uit = dict(rij)
    uit["score_klasse"] = _klasse(float(rij["detector_score"]), SCORE_GRENZEN)
    n = int(rij["n_woorden"])
    uit["woorden_klasse"] = str(n) if n < 4 else "4+"
    if rij["p_lek"] != "":
        uit["p_lek_klasse"] = (
            "fail-open" if rij["fail_open"] == "ja"
            else _klasse(float(rij["p_lek"]), P_LEK_GRENZEN)
        )
    return uit


# --------------------------------------------------------------------------
# Scores uit een backtest-dump
# --------------------------------------------------------------------------

def laad_scores(pad: Path, items: list[Item]) -> tuple[dict[tuple, dict], Counter]:
    """``p(LEK)`` en fail-open per item uit een ``--dump`` van de backtest,
    of uit ``review/decide_scores.jsonl`` van de nachtstap.

    De dump bevat snippets; hier wordt alleen het getal overgenomen. Koppelen
    gaat op ``(request_id, start, end)``; oudere dumps zonder die sleutel
    vallen terug op de tekst zelf — in het geheugen, nooit in de uitvoer. Het
    nachtbestand heeft geen tekst en koppelt op ``span``; een kandidaat die
    meermaals gescoord is (herkansing, ander model) neemt de laatste regel.
    """
    op_sleutel: dict[tuple, dict] = {}
    op_tekst: dict[tuple, dict] = {}
    telling: Counter = Counter()
    for regel in pad.read_text(encoding="utf-8").splitlines():
        if not regel.strip():
            continue
        try:
            d = json.loads(regel)
        except json.JSONDecodeError:
            telling["dumpregel onleesbaar"] += 1
            continue
        if "probs" in d or "skipped" in d:
            # Regel uit review/decide_scores.jsonl (de nachtstap): de
            # verdeling zit in probs, een overgeslagen kandidaat is fail-open.
            probs = d.get("probs") or {}
            waarde = {"p_lek": round(float(probs.get("LEK", 1.0)), 4),
                      "fail_open": _ja_nee(bool(d.get("skipped")))}
            span = d.get("span") or [None, None]
            if d.get("request_id") is not None and span[0] is not None:
                op_sleutel[(d["request_id"], int(span[0]), int(span[1]))] = waarde
            else:
                telling["scoreregel zonder sleutel (overgeslagen)"] += 1
            continue
        waarde = {"p_lek": round(float(d.get("score", 0.0)), 4),
                  "fail_open": _ja_nee(bool(d.get("fail_open")))}
        if d.get("request_id") is not None and d.get("start") is not None:
            op_sleutel[(d["request_id"], int(d["start"]), int(d["end"]))] = waarde
        else:
            op_tekst[(d.get("snippet"), d.get("kandidaat"))] = waarde
            telling["dumpregel zonder sleutel (op tekst gekoppeld)"] += 1

    scores: dict[tuple, dict] = {}
    for it in items:
        sleutel = (it.request_id, it.start, it.end)
        w = op_sleutel.get(sleutel) or op_tekst.get((it.snippet, it.kandidaat))
        if w is None:
            telling["item zonder score in de dump"] += 1
            continue
        scores[sleutel] = w
    return scores, telling


# --------------------------------------------------------------------------
# Tabellen
# --------------------------------------------------------------------------

def tabel_voor(kenmerk: str, rijen: list[dict]) -> list[dict]:
    """Per waarde van het kenmerk: aantal lek, aantal vals alarm, aandeel, lift.

    Lift = aandeel lek binnen de waarde gedeeld door het aandeel lek over
    alles. 1,0 is 'zegt niets'; hoe verder van 1, hoe scherper het kenmerk
    scheidt. Met weinig lekken is een lift op een waarde met n=3 ruis — de
    aantallen staan ernaast, lees die eerst.
    """
    lek_tot = sum(1 for r in rijen if r["lek"] == "ja")
    basis = lek_tot / len(rijen) if rijen else 0.0
    per: dict[str, Counter] = defaultdict(Counter)
    for r in rijen:
        per[str(r.get(kenmerk, "") or "(geen)")][r["lek"]] += 1
    uit = []
    for waarde, c in per.items():
        n = c["ja"] + c["nee"]
        aandeel = c["ja"] / n if n else 0.0
        uit.append({
            "waarde": waarde, "lek": c["ja"], "vals_alarm": c["nee"],
            "aandeel_lek": aandeel, "lift": (aandeel / basis) if basis else 0.0,
        })
    uit.sort(key=lambda r: (-(r["lek"] + r["vals_alarm"]), r["waarde"]))
    return uit


def categorie_tabel(rijen: list[dict]) -> list[dict]:
    """De menselijke categorie, alleen over de valse alarmen.

    Een lek/vals-tabel is hier een tautologie: alleen een vals alarm krijgt
    een categorie. De vraag die er wél toe doet is hoe de valse alarmen
    verdeeld zijn en hoeveel daarvan ``fp_reason()`` al zag aankomen — dat
    is de maat voor hoeveel er te halen valt door dat filter uit te breiden
    in plaats van decide() een nieuwe vraag te stellen (§5).
    """
    vals = [r for r in rijen if r["lek"] == "nee"]
    per: dict[str, Counter] = defaultdict(Counter)
    for r in vals:
        cat = r["category"] or "(geen)"
        voorspeld = r["predicted_fp_reason"]
        if not voorspeld:
            per[cat]["niet voorspeld"] += 1
        elif voorspeld == r["category"]:
            per[cat]["voorspeld gelijk"] += 1
        else:
            per[cat]["voorspeld anders"] += 1
    uit = []
    for cat, c in per.items():
        n = sum(c.values())
        uit.append({
            "waarde": cat, "n": n, "aandeel": n / len(vals) if vals else 0.0,
            "voorspeld_gelijk": c["voorspeld gelijk"],
            "voorspeld_anders": c["voorspeld anders"],
            "niet_voorspeld": c["niet voorspeld"],
        })
    uit.sort(key=lambda r: (-r["n"], r["waarde"]))
    return uit


def print_categorie_tabel(tabel: list[dict]) -> None:
    print("\nmenselijke categorie, alleen over de valse alarmen")
    print(f"  {'waarde':<30}{'n':>5}{'%vals':>8}{'fp_reason gelijk':>18}"
          f"{'anders':>8}{'gemist':>8}")
    print("  " + "-" * 77)
    for r in tabel:
        print(f"  {r['waarde'][:30]:<30}{r['n']:>5}{r['aandeel']:>8.1%}"
              f"{r['voorspeld_gelijk']:>18}{r['voorspeld_anders']:>8}{r['niet_voorspeld']:>8}")
    gemist = sum(r["niet_voorspeld"] for r in tabel)
    n = sum(r["n"] for r in tabel)
    if n:
        print(f"  {'totaal':<30}{n:>5}{'':>8}{sum(r['voorspeld_gelijk'] for r in tabel):>18}"
              f"{sum(r['voorspeld_anders'] for r in tabel):>8}{gemist:>8}")
        print(f"  'gemist' = wat fp_reason() nog niet ziet: {gemist} van {n} "
              f"({gemist / n:.0%}). Dat is de ruimte voor een regel erbij.")


def print_tabel(titel: str, tabel: list[dict]) -> None:
    print(f"\n{titel}")
    print(f"  {'waarde':<34}{'lek':>6}{'vals':>6}{'%lek':>8}{'lift':>7}")
    print("  " + "-" * 61)
    rest = Counter()
    for i, r in enumerate(tabel):
        if i >= TOP_WAARDEN:
            rest["lek"] += r["lek"]
            rest["vals_alarm"] += r["vals_alarm"]
            continue
        print(f"  {r['waarde'][:34]:<34}{r['lek']:>6}{r['vals_alarm']:>6}"
              f"{r['aandeel_lek']:>8.1%}{r['lift']:>7.2f}")
    if rest:
        n = rest["lek"] + rest["vals_alarm"]
        print(f"  {'(overige ' + str(len(tabel) - TOP_WAARDEN) + ' waarden)':<34}"
              f"{rest['lek']:>6}{rest['vals_alarm']:>6}{rest['lek'] / n:>8.1%}{'':>7}")


# --------------------------------------------------------------------------
# Leesvolgorde
# --------------------------------------------------------------------------

def _mediaan(reeks: list) -> float | None:
    if not reeks:
        return None
    r = sorted(reeks)
    return r[len(r) // 2]


def _band(reeks: list) -> tuple | None:
    if not reeks:
        return None
    r = sorted(reeks)
    return r[int(0.05 * len(r))], r[min(len(r) - 1, int(0.95 * len(r)))]


def leesvolgorde(items: list[Item], sleutels: list, rng: random.Random,
                 herhalingen: int = HERHALINGEN) -> dict:
    """Leeswerk voor één ordening: stabiel sorteren op sleutel, ties door toeval.

    Sleutel laag = bovenaan. Voor elke schudbeurt wordt eerst geschud en dan
    stabiel gesorteerd, zodat alleen de volgorde binnen een groep verandert.
    Een constante sleutel is dus de toevalsbaseline; ``not lek`` het orakel.
    """
    n = len(items)
    n_lek = sum(1 for it in items if it.lek)
    idx = list(range(n))
    top = {p: [] for p in (10, 25, 50)}
    l90: list[int] = []
    l100: list[int] = []
    for _ in range(herhalingen):
        rng.shuffle(idx)
        volgorde = sorted(idx, key=lambda i: sleutels[i])
        curve = opbrengstcurve([items[i] for i in volgorde])
        for p in top:
            top[p].append(curve[max(0, round(n * p / 100) - 1)] if n else 0)
        a = leeswerk_voor(curve, n_lek, 0.90)
        b = leeswerk_voor(curve, n_lek, 1.0)
        if a is not None:
            l90.append(a)
        if b is not None:
            l100.append(b)
    return {
        **{f"top{p}%": _mediaan(v) for p, v in top.items()},
        "lezen_voor_90pct": _mediaan(l90), "band_90pct": _band(l90),
        "lezen_voor_100pct": _mediaan(l100), "band_100pct": _band(l100),
        "reeks_100pct": l100,
    }


def groepen(items: list[Item], sleutels: list) -> list[tuple]:
    """Per sleutelwaarde: aantal items en aantal lekken, van boven naar beneden."""
    per: dict = defaultdict(Counter)
    for it, k in zip(items, sleutels, strict=True):
        per[k]["n"] += 1
        per[k]["lek"] += 1 if it.lek else 0
    return [(k, per[k]["n"], per[k]["lek"]) for k in sorted(per)]


ORDENINGEN = (
    ("willekeurig", lambda it, r: 0),
    ("detectorscore (nu)", lambda it, r: -it.detector_score),
    ("regel 1: geen fp_reason eerst", lambda it, r: 0 if not r["predicted_fp_reason"] else 1),
    ("regel 2: hoofdletter-einde eerst",
     lambda it, r: 0 if laatste_woord_hoofdletter(r["vorm"]) else 1),
    ("regel 1 + 2",
     lambda it, r: (0 if not r["predicted_fp_reason"] else 1)
     + (0 if laatste_woord_hoofdletter(r["vorm"]) else 1)),
)
"""Tekstvrije ordeningen; sleutel laag = bovenaan. Regel 1 en 2: zie
``sort_review_queue`` in ``shadowlab/review.py``. De som in 'regel 1 + 2' zet wat aan beide voldoet
bovenaan, wat aan één voldoet in het midden, de rest onderaan."""


def _p_lek_sleutel(it: Item, r: dict) -> float:
    # Fail-open bovenaan, net als in de productiepoort en de backtest.
    return -2.0 if r["fail_open"] == "ja" else -float(r["p_lek"])


def print_leesvolgorde(items: list[Item], rijen: list[dict], seed: int,
                       met_scores: bool) -> None:
    n_lek = sum(1 for it in items if it.lek)
    print(f"\nleesvolgorde: hoeveel items van boven af lezen om de {n_lek} lekken te vinden")
    print("  mediaan over " + str(HERHALINGEN) + " schudbeurten; binnen een groep met gelijke "
          "sleutel is de volgorde toeval")
    print("  " + " " * 34 + f"{'top10%':>7}{'top25%':>7}{'top50%':>7}"
          f"{'90% bij':>10}{'alles bij':>11}{'band':>12}")
    print("  " + " " * 34 + "-" * 54)

    ordeningen = list(ORDENINGEN)
    if met_scores:
        ordeningen.append(("decide() p(LEK)", _p_lek_sleutel))
    ordeningen.append(("orakel (bovengrens)", lambda it, r: 0 if it.lek else 1))

    toeval_reeks: list[int] = []
    for naam, sleutel in ordeningen:
        rng = random.Random(seed)
        sleutels = [sleutel(it, r) for it, r in zip(items, rijen, strict=True)]
        u = leesvolgorde(items, sleutels, rng)
        band = u["band_100pct"]
        band_s = f"({band[0]}–{band[1]})" if band else ""
        print(f"  {naam:<36}{u['top10%']:>7}{u['top25%']:>7}{u['top50%']:>7}"
              f"{str(u['lezen_voor_90pct']):>10}{str(u['lezen_voor_100pct']):>11}"
              f"{band_s:>12}")
        if naam == "willekeurig":
            toeval_reeks = u["reeks_100pct"]
        elif naam.startswith("regel"):
            g = "; ".join(f"sleutel {k}: {n} items, {lek} lek" for k, n, lek in
                          groepen(items, sleutels))
            plaats = plaats_in_toeval(u["lezen_voor_100pct"], toeval_reeks)
            print(f"  {'':<36}{g}")
            print(f"  {'':<36}beter dan {plaats:.0%} van de schudbeurten")
    if not met_scores:
        print("  decide() ontbreekt: geef --scores <backtest-dump> mee om hem op dezelfde "
              "items te zetten.")
    print("  Sleutels zijn sorteersleutels, geen filters: wat onderaan staat blijft in de "
          "wachtrij.")


# --------------------------------------------------------------------------
# Hoofdprogramma
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--shadowlab", default=os.path.expanduser("~/shadowlab"))
    ap.add_argument("--out", default=None, help="default: <shadowlab>/review/kenmerken.csv")
    ap.add_argument("--scores", default=None,
                    help="p(LEK) en fail-open per item bijvoegen, uit een backtest --dump of "
                         "uit <shadowlab>/review/decide_scores.jsonl van de nachtstap")
    ap.add_argument("--scope", choices=("redactie", "alle"), default="redactie",
                    help="'redactie' (default): tabellen alleen over REDACTED_TYPES; "
                         "'alle': geen splitsing")
    ap.add_argument("--seed", type=int, default=42, help="voor de schudbeurten")
    args = ap.parse_args(argv)

    base = Path(args.shadowlab)
    items, telling = laad_items(base)
    print("Inlezen:")
    for k, v in sorted(telling.items(), key=lambda kv: -kv[1]):
        print(f"  {v:5d}  {k}")
    if not items:
        print("\nNiets te meten: geen bruikbare items.")
        return 1

    rijen = [kenmerken_van(it) for it in items]

    tabellen = list(TABELLEN)
    if args.scores:
        scores, s_telling = laad_scores(Path(args.scores), items)
        for it, rij in zip(items, rijen, strict=True):
            w = scores.get((it.request_id, it.start, it.end))
            if w:
                rij.update(w)
        print(f"\nScores uit {args.scores}: {len(scores)} van {len(items)} items gekoppeld")
        for k, v in sorted(s_telling.items(), key=lambda kv: -kv[1]):
            print(f"  {v:5d}  {k}")
        tabellen.append(("p_lek_klasse", "p_lek uit de backtest"))

    buiten = [r for r in rijen if r["scope"] == "buiten"]
    if args.scope == "redactie" and buiten:
        b_lek = sum(1 for r in buiten if r["lek"] == "ja")
        typen = ", ".join(f"{t} {n}" for t, n in Counter(r["type"] for r in buiten).most_common())
        print(f"\nBuiten de redactiescope: {len(buiten)} kandidaten ({typen}), "
              f"waarvan {b_lek} als lek beoordeeld.")
        print("  Die typen worden bewust niet geredigeerd; 'lek' betekent daar 'echt een datum "
              "of plaats', geen beleidsschending. Ze staan wel in het csv (kolom scope).")
        print("  De tabellen hieronder gaan over de rest. --scope alle zet dit uit.")
        paren = [(it, r) for it, r in zip(items, rijen, strict=True)
                 if r["scope"] == "redactie"]
    else:
        paren = list(zip(items, rijen, strict=True))
    tabel_items = [it for it, _ in paren]
    tabel_rijen = [r for _, r in paren]

    n_lek = sum(1 for r in tabel_rijen if r["lek"] == "ja")
    if not tabel_rijen:
        print("\nGeen kandidaten binnen de redactiescope; niets te tabelleren.")
    else:
        print(f"\n{len(tabel_rijen)} kandidaten in de tabellen, waarvan {n_lek} bevestigd lek "
              f"({n_lek / len(tabel_rijen):.1%}); lift 1,00 = dit aandeel")
        if n_lek < 30:
            print(f"  Let op: met {n_lek} lekken is elke lift op een kleine groep ruis. "
                  "Kijk naar de aantallen, niet naar de lift alleen.")

        met_klassen = [afgeleide_klassen(r) for r in tabel_rijen]
        for kenmerk, titel in tabellen:
            print_tabel(titel, tabel_voor(kenmerk, met_klassen))
        print_categorie_tabel(categorie_tabel(tabel_rijen))
        if n_lek:
            print_leesvolgorde(tabel_items, tabel_rijen, args.seed,
                               met_scores=bool(args.scores))
        else:
            print("\nleesvolgorde: geen bevestigde lekken binnen scope, niets te ordenen.")

    uit = Path(args.out) if args.out else base / "review" / "kenmerken.csv"
    uit.parent.mkdir(parents=True, exist_ok=True)
    with uit.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_KOLOMMEN)
        w.writeheader()
        for r in rijen:
            w.writerow({k: r[k] for k in CSV_KOLOMMEN})
    print(f"\n  Kenmerken in {uit} ({len(rijen)} rijen, geen tekstkolommen)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
