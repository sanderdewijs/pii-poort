"""Ververs de voornamenlijst voor de kleineletterherscan en de linkse uitbreiding.

Ontwerp: ``docs/samengestelde-namen-ontwerp.md`` §9. Bron is Wikidata (CC0): voornaam-items met het
aantal dragers met de Nederlandse of Belgische nationaliteit als frequentieproxy. Woorden die ook
een gangbaar Nederlands woord zijn gaan eruit: ze staan in kleine letters in de OpenTaal-woordenlijst
(BSD en/of CC BY 3.0, vastgezette commit) én ze zijn in kleine letters gangbaar volgens de
frequentierangen van ``nl_core_news_lg`` (``app.voornamen.is_gangbaar_woord``).

Draai dit handmatig en commit het resultaat na review; geen cron (§9.3). De lijst bepaalt waar de
kleineletterherscan kijkt, dus een verversing is een gedragswijziging en hoort een regel in
het uitrolregister (``shadowlab/deploys.py``).

    .venv/bin/python scripts/voornamen_verversen.py            # ververs en toon de diff
    .venv/bin/python scripts/voornamen_verversen.py --dry-run  # alleen de diff

Faalt luid in plaats van een onvolledige lijst te schrijven: een afgekapt antwoord van de
query-service (HTTP 200 met een stacktrace, gezien op 05-12-2026) parseert niet als JSON, en een
lijst die meer dan ``MAX_KRIMP`` kleiner wordt dan de vorige wordt geweigerd zonder ``--force``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.voornamen import WOORD_FACTOR, is_gangbaar_woord  # noqa: E402

RESOURCES = ROOT / "app" / "resources"
LIJST = RESOURCES / "voornamen.txt"
META = RESOURCES / "voornamen.meta.json"
BOTSINGEN = RESOURCES / "voornamen_woordbotsingen.txt"
CACHE = ROOT / ".cache"

QLEVER_URL = "https://qlever.dev/api/wikidata"
WDQS_URL = "https://query.wikidata.org/sparql"
SPARQL_URL = QLEVER_URL
"""QLever (Universiteit Freiburg) is een spiegel van Wikidata, dus dezelfde CC0-gegevens. Op
05-12-2026 gaf hij voor ``Q29999`` dezelfde dragersaantallen als de Wikidata-service zelf (8.352 van
8.353 items identiek), in minder dan een seconde. De Wikidata-service gaf die dag na een storing
1000 s wachttijd per verzoek. Terugschakelen kan met ``--endpoint wdqs``."""

PREFIXES = (
    "PREFIX wd: <http://www.wikidata.org/entity/> "
    "PREFIX wdt: <http://www.wikidata.org/prop/direct/> "
    "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#> "
)
ITEM_PREFIX = "http://www.wikidata.org/entity/Q"
USER_AGENT = "pii-poort-voornamen/1.0 (name-list refresh script)"
"""Wikidata vraagt een herkenbare User-Agent. Bewust zonder contactgegevens."""

NL_LANDEN = ("Q29999", "Q55")
"""Koninkrijk der Nederlanden en Nederland. De meeste personen staan onder ``Q29999``
(111.717 tegen 2.692 op 05-12-2026). Per land apart opgevraagd en opgeteld: samen duurt de query
47 s en de service kapt af op 60 s. Wie beide waarden heeft telt dubbel; voor een drempel op het
aantal dragers is dat verwaarloosbaar."""

BE_LANDEN = ("Q31",)

DREMPEL_NL = 3
"""Minstens zoveel Nederlandse dragers (besluit 05-12-2026)."""

DREMPEL_BE = 20
"""Belgische namen alleen als ze veel voorkomen (besluit 05-12-2026). Op 05-12-2026 haalden
573 van de 4.993 Belgische voornaam-items deze drempel."""

MIN_LENGTE = 3
"""Kortere namen (``bo``, ``jo``, ``ad``) botsen in kleine letters te makkelijk met afkortingen en
chattaal, en de woordenlijst vangt die niet allemaal."""

OPENTAAL_COMMIT = "b250510dda431785f962019167d1415198ff3905"
"""OpenTaal-woordenlijst, master op 09-02-2025. Vastgezet: een andere woordenlijst is een andere
voornamenlijst."""

OPENTAAL_URL = (
    f"https://raw.githubusercontent.com/OpenTaal/opentaal-wordlist/{OPENTAAL_COMMIT}/wordlist.txt"
)

SPACY_MODEL = "nl_core_news_lg"

MAX_KRIMP = 0.2

NAAM_RE = re.compile(r"^[a-zà-öø-ÿ]+(?:-[a-zà-öø-ÿ]+)?$")
"""Eén woord in letters, hooguit één koppelteken (``jan-willem``). Geen spaties: een meerwoordige
voornaam-item (``Maria Magdalena``) is voor deze lijst geen voornaam."""

BATCH = 1000
MAX_POGINGEN = 8


def _get(
    url: str, params: dict[str, str] | None = None, accept: str = "*/*", post: bool = False
) -> bytes:
    """GET met herhaling. Een 429 wacht op ``Retry-After``: tijdens een storing op 05-12-2026
    gaf de query-service 1 verzoek per minuut."""
    data = None
    if params and post:  # een labelbatch van 1000 items past niet in een URL
        data = urllib.parse.urlencode(params).encode()
    elif params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(
        url, data=data, headers={"User-Agent": USER_AGENT, "Accept": accept}
    )
    for poging in range(MAX_POGINGEN):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or poging == MAX_POGINGEN - 1:
                raise
            wacht = int(exc.headers.get("Retry-After") or 65) if exc.code == 429 else 15
        except urllib.error.URLError:
            if poging == MAX_POGINGEN - 1:
                raise
            wacht = 15
        print(f"  poging {poging + 1} mislukt; opnieuw over {wacht} s", file=sys.stderr)
        time.sleep(wacht)
    raise AssertionError("onbereikbaar")


def sparql(query: str) -> list[dict[str, str]]:
    raw = _get(
        SPARQL_URL,
        {"query": PREFIXES + query},
        accept="application/sparql-results+json",
        post=True,
    )
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SystemExit(
            "Wikidata gaf geen geldige JSON (afgekapt antwoord, waarschijnlijk een time-out). "
            "Er is niets geschreven."
        ) from exc
    return [{k: v["value"] for k, v in row.items()} for row in data["results"]["bindings"]]


def dragers(landen: tuple[str, ...]) -> Counter[str]:
    """Aantal personen per voornaam-item, opgeteld over ``landen``."""
    totaal: Counter[str] = Counter()
    for land in landen:
        rows = sparql(
            "SELECT ?g (COUNT(DISTINCT ?p) AS ?n) WHERE { "
            f"?p wdt:P27 wd:{land} ; wdt:P735 ?g . }} GROUP BY ?g"
        )
        if not rows:
            raise SystemExit(f"Geen enkele voornaam voor {land}; er is niets geschreven.")
        for row in rows:
            if row["g"].startswith(ITEM_PREFIX):  # geen "onbekende waarde"-knopen
                totaal[row["g"].rsplit("/", 1)[-1]] += int(row["n"])
        print(f"  {land}: {len(rows)} voornaam-items", file=sys.stderr)
    return totaal


def labels(items: list[str]) -> dict[str, str]:
    """Het label per item: ``mul``, anders ``nl``, anders ``en``.

    ``Jan`` heeft alleen een ``mul``- en een ``en``-label; zonder ``mul`` valt hij weg.
    """
    gevonden: dict[str, str] = {}
    for i in range(0, len(items), BATCH):
        values = " ".join(f"wd:{q}" for q in items[i : i + BATCH])
        rows = sparql(
            f"SELECT ?g ?label WHERE {{ VALUES ?g {{ {values} }} "
            '  OPTIONAL { ?g rdfs:label ?mul . FILTER(LANG(?mul) = "mul") } '
            '  OPTIONAL { ?g rdfs:label ?nl . FILTER(LANG(?nl) = "nl") } '
            '  OPTIONAL { ?g rdfs:label ?en . FILTER(LANG(?en) = "en") } '
            "  BIND(COALESCE(?mul, ?nl, ?en) AS ?label) }"
        )
        for row in rows:
            if "label" in row:
                gevonden.setdefault(row["g"].rsplit("/", 1)[-1], row["label"])
    return gevonden


def woordenlijst() -> set[str]:
    """Woorden in kleine letters uit OpenTaal. Eigennamen staan daar met een hoofdletter."""
    CACHE.mkdir(exist_ok=True)
    pad = CACHE / f"opentaal-{OPENTAAL_COMMIT[:12]}.txt"
    if not pad.exists():
        pad.write_bytes(_get(OPENTAAL_URL))
    woorden = {w for w in pad.read_text(encoding="utf-8").split("\n") if w and w == w.lower()}
    if len(woorden) < 100_000:
        raise SystemExit(f"OpenTaal-lijst verdacht klein ({len(woorden)}); er is niets geschreven.")
    return woorden


def gangbaar_als_woord(kandidaten: set[str]) -> set[str]:
    """De ``kandidaten`` (in OpenTaal) die ook in kleine letters gangbaar zijn (``WOORD_FACTOR``)."""
    import spacy

    nlp = spacy.load(SPACY_MODEL, exclude=["parser", "ner", "tagger", "lemmatizer"])
    return {naam for naam in kandidaten if is_gangbaar_woord(naam, nlp.vocab)}


def bouw() -> tuple[list[str], list[str], dict]:
    print("Wikidata: dragers per voornaam", file=sys.stderr)
    nl = dragers(NL_LANDEN)
    be = dragers(BE_LANDEN)
    gekozen = sorted(
        {q for q, n in nl.items() if n >= DREMPEL_NL} | {q for q, n in be.items() if n >= DREMPEL_BE}
    )
    print(f"Wikidata: labels voor {len(gekozen)} items", file=sys.stderr)
    label = labels(gekozen)

    namen: set[str] = set()
    afgewezen_vorm = 0
    for q in gekozen:
        naam = label.get(q, "").strip().casefold()
        if len(naam) < MIN_LENGTE or not NAAM_RE.match(naam):
            afgewezen_vorm += 1
            continue
        namen.add(naam)

    print("OpenTaal: woordenrem", file=sys.stderr)
    woorden = woordenlijst()
    print(f"{SPACY_MODEL}: gangbaarheid van {len(namen & woorden)} OpenTaal-treffers",
          file=sys.stderr)
    botsingen = sorted(gangbaar_als_woord(namen & woorden))
    lijst = sorted(namen - set(botsingen))

    meta = {
        "gegenereerd": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "bron": "Wikidata (CC0), P735 voornaam x P27 nationaliteit",
        "endpoint": SPARQL_URL,
        "nl_landen": list(NL_LANDEN),
        "be_landen": list(BE_LANDEN),
        "drempel_nl": DREMPEL_NL,
        "drempel_be": DREMPEL_BE,
        "min_lengte": MIN_LENGTE,
        "opentaal_commit": OPENTAAL_COMMIT,
        "opentaal_licentie": "Revised BSD en/of CC BY 3.0, https://github.com/OpenTaal/opentaal-wordlist",
        "items_nl": len(nl),
        "items_be": len(be),
        "items_gekozen": len(gekozen),
        "zonder_label": len(gekozen) - len(label),
        "afgewezen_vorm": afgewezen_vorm,
        "opentaal_treffers": len(namen & woorden),
        "woord_factor": WOORD_FACTOR,
        "spacy_model": f"{SPACY_MODEL} {_model_versie()}",
        "woordbotsingen": len(botsingen),
        "namen": len(lijst),
    }
    return lijst, botsingen, meta


def _model_versie() -> str:
    from importlib.metadata import version

    return version(SPACY_MODEL)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="niets schrijven, alleen de diff")
    parser.add_argument("--endpoint", choices=("qlever", "wdqs"), default="qlever")
    parser.add_argument("--force", action="store_true", help=f"krimp > {MAX_KRIMP:.0%} toestaan")
    args = parser.parse_args(argv)
    global SPARQL_URL
    SPARQL_URL = QLEVER_URL if args.endpoint == "qlever" else WDQS_URL

    lijst, botsingen, meta = bouw()
    oud = set(LIJST.read_text(encoding="utf-8").split()) if LIJST.exists() else set()
    erbij, eraf = sorted(set(lijst) - oud), sorted(oud - set(lijst))

    print(json.dumps(meta, indent=2, ensure_ascii=False))
    print(f"\n{len(lijst)} namen; {len(erbij)} erbij, {len(eraf)} eraf")
    for kop, rij in (("erbij", erbij), ("eraf", eraf)):
        if rij:
            print(f"{kop}: {', '.join(rij[:40])}{' …' if len(rij) > 40 else ''}")
    print(f"woordbotsingen ({len(botsingen)}): {', '.join(botsingen[:60])} …")

    if oud and len(lijst) < (1 - MAX_KRIMP) * len(oud) and not args.force:
        print(f"\nGeweigerd: de lijst krimpt meer dan {MAX_KRIMP:.0%}. Controleer de bron, "
              "of draai met --force.", file=sys.stderr)
        return 1
    if args.dry_run:
        return 0

    RESOURCES.mkdir(exist_ok=True)
    LIJST.write_text("\n".join(lijst) + "\n", encoding="utf-8")
    BOTSINGEN.write_text("\n".join(botsingen) + "\n", encoding="utf-8")
    META.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\nGeschreven: {LIJST.relative_to(ROOT)}, {BOTSINGEN.name}, {META.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
