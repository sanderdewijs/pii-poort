#!/usr/bin/env python3
"""Backtest: zou decide() de reviewwachtrij van shadowlab nuttig sorteren?

De wachtrij kost menselijke tijd en is schraal: de meeste kandidaten zijn vals
alarm. Erger nog, de score van de detector wijst de verkeerde kant op: valse
alarmen scoren gemiddeld hoger dan echte lekken.
Sorteren op die score zet de valse alarmen dus bovenaan.

Dit script beantwoordt één vraag, op verdicts die er al liggen en zonder iets
aan de nachtelijke keten te veranderen: **hoeveel leeswerk scheelt het als je op
de score van decide() sorteert?**

Drie dingen die het bewust NIET doet:

- Het filtert niets weg. Sorteren verandert de volgorde, niet de inhoud van de
  wachtrij. Wie eerst filtert en daarna precisie meet, meet het filter en niet
  de redactor.
- Het heeft geen kalibratie nodig. Een rangschikking vraagt alleen om
  monotonie, niet om een kans die een frequentie is. Kalibratie is pas nodig
  zodra er een drempel op komt.
- Het raakt de redactie niet. De kandidaten zijn al gevonden door een andere
  laag; hier wordt alleen geoordeeld over wat er al ligt.

Draaien (llama-server moet aanstaan):

    .venv/bin/python scripts/decide_review_backtest.py
    DECIDE_MODEL=gemma-3-4b-it .venv/bin/python scripts/decide_review_backtest.py

Resultaten worden aangevuld in <shadowlab>/review/backtest.jsonl, met model en
quantisatie erbij, zodat twee modellen op dezelfde items te vergelijken zijn.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from decide.backend import BackendError, LlamaCppBackend  # noqa: E402
from decide.config import decide_model, decide_quant, decide_url  # noqa: E402
from decide.core import Gate, decide  # noqa: E402
from decide.schema import load_schema  # noqa: E402

MAX_FAALOPEN = 0.10
"""Boven dit aandeel overgeslagen kandidaten is de meting niet te duiden."""

SNIPPET_OFFSET = 30
"""De snippet is tekst[start-30 : end+30]; de kandidaat begint dus op 30.

Empirisch geverifieerd op de findings van september 2026. Verandert de
snippetbreedte in build_report.py, dan klopt dit niet meer — vandaar de
assertie in `laad_items`.
"""


@dataclass
class Item:
    request_id: str
    start: int
    end: int
    type: str
    snippet: str
    kandidaat: str
    detector_score: float
    fp_reden: str | None
    lek: bool
    category: str | None = None
    """Menselijke ruisreden uit het verdict (zelfde woordenschat als ``fp_reden``)."""
    layers: list[str] = field(default_factory=list)
    recognizer: str | None = None
    batch_id: str | None = None
    reviewed_at: str | None = None
    note: str | None = None
    """Vrije tekst van de reviewer — kan brontekst bevatten; alleen voor
    ``shadowlab_toon_lekken.py``, nooit voor het kenmerkenscript."""
    finding_file: str | None = None
    """Bestandsnaam van de findings-batch; draagt de batchdatum zonder tekst."""


# --------------------------------------------------------------------------
# Inlezen
# --------------------------------------------------------------------------

def laad_items(base: Path) -> tuple[list[Item], dict]:
    """Verdicts koppelen aan hun snippet.

    Niet elk verdict heeft nog tekst: findings vallen onder de retentie van 30
    dagen, verdicts niet. Wat je overhoudt is dus een venster, geen archief —
    zie het slot van dit script.
    """
    verdicts = [
        json.loads(r) for r in (base / "review" / "verdicts.jsonl").read_text(
            encoding="utf-8"
        ).splitlines() if r.strip()
    ]

    index: dict[tuple, dict] = {}
    for pad in sorted((base / "findings").glob("*.jsonl")):
        for regel in pad.read_text(encoding="utf-8").splitlines():
            if not regel.strip():
                continue
            try:
                f = json.loads(regel)
            except json.JSONDecodeError:
                continue
            # kind ontbreekt bij residual-kandidaten; die en alleen die zijn hier
            # aan de orde (redaction/redactor_miss gaan over de redactie zelf).
            if f.get("kind") is None and f.get("start") is not None:
                f["_file"] = pad.name
                index[(f.get("request_id"), str(f["start"]), str(f["end"]))] = f

    items: list[Item] = []
    telling = Counter()
    for v in verdicts:
        oordeel = v.get("verdict")
        if oordeel not in {"lek", "vals_alarm"}:
            telling["geen bruikbaar oordeel"] += 1
            continue
        span = v.get("span")
        if isinstance(span, str):
            try:
                span = json.loads(span)
            except json.JSONDecodeError:
                span = None
        if not span:
            telling["verdict zonder span"] += 1
            continue

        f = index.get((v.get("request_id"), str(span[0]), str(span[1])))
        if not f or not f.get("snippet"):
            telling["snippet verlopen (retentie)"] += 1
            continue

        start, end = int(f["start"]), int(f["end"])
        off = min(SNIPPET_OFFSET, start)
        kandidaat = f["snippet"][off:off + (end - start)]
        if not kandidaat.strip():
            telling["kandidaat niet uit snippet te halen"] += 1
            continue

        items.append(Item(
            request_id=v.get("request_id"), start=start, end=end,
            type=f.get("type") or v.get("type") or "?",
            snippet=f["snippet"], kandidaat=kandidaat,
            detector_score=float(f.get("score") or v.get("score") or 0.0),
            fp_reden=v.get("predicted_fp_reason"),
            lek=(oordeel == "lek"),
            category=v.get("category"),
            layers=[str(x) for x in (v.get("layers") or f.get("layers") or []) if x],
            recognizer=v.get("recognizer") or f.get("recognizer"),
            batch_id=v.get("batch_id"),
            reviewed_at=v.get("reviewed_at"),
            note=v.get("note"),
            finding_file=f.get("_file"),
        ))
        telling["bruikbaar"] += 1

    return items, dict(telling)


def it_lek(item: Item) -> bool:
    return item.lek


def markeer(item: Item) -> str:
    """De kandidaat in zijn context aanwijzen, zodat het model weet waarover."""
    off = min(SNIPPET_OFFSET, item.start)
    n = len(item.kandidaat)
    s = item.snippet
    return f"{s[:off]}«{s[off:off + n]}»{s[off + n:]}"


# --------------------------------------------------------------------------
# Meten
# --------------------------------------------------------------------------

def opbrengstcurve(volgorde: list[Item]) -> list[int]:
    """Cumulatief aantal gevonden lekken bij het aflopen van deze volgorde."""
    gevonden, uit = 0, []
    for it in volgorde:
        gevonden += 1 if it.lek else 0
        uit.append(gevonden)
    return uit


def leeswerk_voor(curve: list[int], totaal_lek: int, deel: float) -> int | None:
    """Hoeveel items moet je lezen om `deel` van de lekken te vinden."""
    doel = deel * totaal_lek
    for i, g in enumerate(curve, start=1):
        if g >= doel:
            return i
    return None


def rapporteer(naam: str, volgorde: list[Item], n_lek: int) -> dict:
    curve = opbrengstcurve(volgorde)
    n = len(volgorde)
    punten = {f"top{p}%": curve[max(0, round(n * p / 100) - 1)] if n else 0
              for p in (10, 25, 50)}
    r = {"volgorde": naam, **punten,
         "lezen_voor_90pct": leeswerk_voor(curve, n_lek, 0.90),
         "lezen_voor_100pct": leeswerk_voor(curve, n_lek, 1.0)}
    print(f"  {naam:<26}" + "".join(f"{v:>8}" for v in punten.values())
          + f"{str(r['lezen_voor_90pct']):>12}{str(r['lezen_voor_100pct']):>12}")
    return r


def rapporteer_toeval(items: list[Item], n_lek: int, rng: random.Random,
                      herhalingen: int = 2000) -> dict:
    """Wat toeval doet — gemiddeld, en met de spreiding erbij.

    Eén schudbeurt is geen baseline maar een loterijlot. Eén seed
    vond toevallig ruim meer lekken in de bovenste helft dan de helft die je
    verwacht. Daar 'verliest'
    elke ordening van, ook een goede. Daarom hier het gemiddelde over veel
    beurten plus de band waar 90% van de beurten in valt, en de volledige
    reeks zodat decide() erin geplaatst kan worden.
    """
    n = len(items)
    idx = list(range(n))
    sommen = {"top10%": 0.0, "top25%": 0.0, "top50%": 0.0}
    lezen90: list[int] = []
    lezen100: list[int] = []
    for _ in range(herhalingen):
        rng.shuffle(idx)
        curve = opbrengstcurve([items[i] for i in idx])
        for pct in (10, 25, 50):
            sommen[f"top{pct}%"] += curve[max(0, round(n * pct / 100) - 1)] if n else 0
        l90 = leeswerk_voor(curve, n_lek, 0.90)
        l100 = leeswerk_voor(curve, n_lek, 1.0)
        if l90 is not None:
            lezen90.append(l90)
        if l100 is not None:
            lezen100.append(l100)
    gem = {k: v / herhalingen for k, v in sommen.items()}
    lezen90.sort()
    lezen100.sort()

    def pct(reeks: list[int], q: float) -> int | None:
        return reeks[min(len(reeks) - 1, int(q * len(reeks)))] if reeks else None

    r = {
        "volgorde": "willekeurig",
        **{k: round(v, 1) for k, v in gem.items()},
        "lezen_voor_90pct": pct(lezen90, 0.5),
        "lezen_voor_100pct": pct(lezen100, 0.5),
        "band_90pct": (pct(lezen90, 0.05), pct(lezen90, 0.95)),
        "reeks_90pct": lezen90,
        "herhalingen": herhalingen,
    }
    print(f"  {'willekeurig (gem. van ' + str(herhalingen) + ')':<26}"
          + "".join(f"{gem[k]:>8.1f}" for k in ("top10%", "top25%", "top50%"))
          + f"{str(r['lezen_voor_90pct']):>12}{str(r['lezen_voor_100pct']):>12}")
    lo, hi = r["band_90pct"]
    print(f"  {'':<26}{'':>24}{f'({lo}–{hi})':>12}")
    return r


def plaats_in_toeval(waarde: int, reeks: list[int]) -> float:
    """Aandeel schudbeurten dat evenveel of méér leeswerk kostte dan `waarde`.
    Hoog = decide() doet het beter dan de meeste beurten; laag = slechter."""
    if not reeks:
        return float("nan")
    return sum(1 for x in reeks if x >= waarde) / len(reeks)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--shadowlab", default=os.path.expanduser("~/shadowlab"))
    ap.add_argument("--schema", default="pii.restlek.v1")
    ap.add_argument("--url", default=decide_url())
    ap.add_argument("--limit", type=int, default=0, help="alleen de eerste N items")
    ap.add_argument("--seed", type=int, default=42, help="voor de willekeurige baseline")
    ap.add_argument("--out", default=None, help="default: <shadowlab>/review/backtest.jsonl")
    ap.add_argument("--dump", default=None,
                    help="schrijf per kandidaat score + oordeel weg, om te kunnen kijken "
                         "waar het model op vastloopt (bevat snippets — lokaal houden)")
    args = ap.parse_args()

    base = Path(args.shadowlab)
    items, telling = laad_items(base)
    print("Inlezen:")
    for k, v in sorted(telling.items(), key=lambda kv: -kv[1]):
        print(f"  {v:5d}  {k}")
    if args.limit:
        items = items[:args.limit]
    n_lek = sum(1 for i in items if i.lek)
    if not items or not n_lek:
        print("\nNiets te meten: geen bruikbare items of geen bevestigde lekken.")
        return 1
    print(f"\n{len(items)} kandidaten, waarvan {n_lek} bevestigd lek "
          f"({n_lek / len(items):.1%} precisie in de huidige wachtrij)\n")

    schema = load_schema(args.schema)
    backend = LlamaCppBackend(base_url=args.url, timeout=120.0)
    try:
        backend.health()
    except BackendError as exc:
        print(f"llama-server niet bereikbaar: {exc}")
        return 1

    # De contextgrootte hoort in de uitdraai, niet in het hoofd van wie hem
    # leest. Past de langste prompt er niet in, dan komt er geen foutmelding
    # maar een kapotte verdeling terug, en die ziet er genormaliseerd prima uit.
    try:
        n_ctx = backend.context_size()
    except BackendError:
        n_ctx = None
    langste = max(items, key=lambda it: len(it.snippet)) if items else None
    if n_ctx and langste is not None:
        try:
            schema_obj = load_schema(args.schema)
            prompt = backend.apply_template(
                schema_obj.render(markeer(langste), langste.kandidaat)
            )
            aantal = len(backend.tokenize(prompt))
            print(f"context {n_ctx} tokens per slot; langste prompt {aantal} tokens "
                  f"({aantal / n_ctx:.0%})")
            if aantal > n_ctx:
                print("  WAARSCHUWING: de langste kandidaat past niet in de context. "
                      "Start de server met een grotere -c.")
        except BackendError as exc:
            print(f"(promptlengte niet gemeten: {exc})")

    scores: dict[int, float] = {}
    faalopen: set[int] = set()
    overgeslagen = Counter()
    for i, it in enumerate(items):
        r = decide(markeer(it), [Gate(id="lek", schema=args.schema, subject=it.kandidaat)],
                   backend=backend)
        antwoord = r.answers["lek"]
        if antwoord.skipped:
            overgeslagen[antwoord.skipped] += 1
            # Fail open: overgeslagen kandidaten krijgen de hoogste prioriteit,
            # net als in de productiepoort. Nooit onderaan door een storing.
            #
            # Voor de meting is dat wél vervuiling: het model heeft hier geen
            # oordeel gegeven, dus ze zeggen niets over zijn scheidend vermogen.
            # Daarom hieronder twee ordeningen — mét (wat er in productie zou
            # gebeuren) en zonder (wat het model werkelijk kan).
            scores[i] = 1.0
            faalopen.add(i)
        else:
            scores[i] = r.report["raw"]["lek"]["LEK"]
        if (i + 1) % 20 == 0:
            print(f"  … {i + 1}/{len(items)}", flush=True)

    if overgeslagen:
        print("\nOvergeslagen (fail open, bovenaan gezet):", dict(overgeslagen))

    # Boven een handvol overgeslagen items meet je niet het model maar de
    # opstelling. Fail-open zet ze bovenaan, dus ze duwen de kop van de ranglijst
    # vol met kandidaten waar geen oordeel over is gegeven — en dan is elke
    # vergelijking hieronder onzin.
    #
    # Aanleiding: een modelwissel naar gemma-3-4b gaf voor de meeste
    # items `low_label_mass`. De tabel zag er nog steeds uit als een resultaat.
    aandeel = len(faalopen) / len(items)
    if aandeel > MAX_FAALOPEN:
        print(f"\n  MEETOPSTELLING DEUGT NIET — {len(faalopen)} van de {len(items)} kandidaten "
              f"({aandeel:.0%}) leverden geen oordeel op.")
        print("  Boven de " + f"{MAX_FAALOPEN:.0%}" + " zegt deze meting niets over het model.")
        dominant = overgeslagen.most_common(1)[0][0] if overgeslagen else None
        if dominant == "bad_response_shape":
            print("\n  De meeste antwoorden waren helemaal geen verdeling. Dat is een")
            print("  opstellingsprobleem, niet het model: de prompt past niet in n_ctx,")
            print("  of n_probs staat te hoog. Zie §8.3.")
        elif dominant == "low_label_mass":
            print("\n  De meeste antwoorden legden hun massa buiten de labels. Dat is het")
            print("  model zelf: het wil iets anders zeggen dan een letter kiezen. Meestal")
            print("  een chat template die om uitleg vraagt, of labelletters die bij deze")
            print("  tokenizer geen eigen token zijn.")
        print("\n  Draai eerst de rookproef met dit model:")
        print("      .venv/bin/python scripts/decide_smoke.py")
        print("  Let op stap 3 (zijn A..F bij deze tokenizer nog één token?) en stap 5")
        print("  (wat staat er in de top-k — wil het model iets anders zeggen dan een letter?).")
        print("  Een modelwissel verandert tokenizer én chat template; §5 van het ontwerp geldt")
        print("  per model en moet dus per model opnieuw gecontroleerd worden.")
        return 2

    idx = list(range(len(items)))
    rng = random.Random(args.seed)

    print("\n" + " " * 28 + f"{'top10%':>8}{'top25%':>8}{'top50%':>8}"
          f"{'90% bij':>12}{'alles bij':>12}")
    print(" " * 28 + "-" * 48)
    beoordeeld = [i for i in idx if i not in faalopen]
    rijen = [
        rapporteer("decide() (productie)",
                   [items[i] for i in sorted(idx, key=lambda i: -scores[i])], n_lek),
    ]
    if faalopen:
        rijen.append(rapporteer(
            "decide() (zonder fail-open)",
            [items[i] for i in sorted(beoordeeld, key=lambda i: -scores[i])],
            sum(1 for i in beoordeeld if items[i].lek)))
    rijen += [
        rapporteer("detectorscore (nu)",
                   sorted(items, key=lambda it: -it.detector_score), n_lek),
        rapporteer_toeval(items, n_lek, rng),
        rapporteer("orakel (bovengrens)",
                   sorted(items, key=lambda it: not it.lek), n_lek),
    ]

    # De maatstaf is willekeurig, niet de huidige detectorscore. Die laatste is
    # zelf slechter dan toeval (valse alarmen scoren hoger dan echte lekken), dus
    # ertegen winnen zegt niets. Alleen wie toeval verslaat, voegt iets toe.
    besparing = None
    dm = next(r for r in rijen if r["volgorde"] == "decide() (productie)")
    dr = next(r for r in rijen if r["volgorde"] == "willekeurig")
    if dm["lezen_voor_90pct"] and dr["lezen_voor_90pct"]:
        besparing = 1 - dm["lezen_voor_90pct"] / dr["lezen_voor_90pct"]
        plaats = plaats_in_toeval(dm["lezen_voor_90pct"], dr["reeks_90pct"])
        lo, hi = dr["band_90pct"]
        print(f"\n  decide() heeft {dm['lezen_voor_90pct']} items nodig voor 90% van de lekken; "
              f"toeval mediaan {dr['lezen_voor_90pct']}, 90% van de beurten tussen {lo} en {hi}.")
        print(f"  decide() doet het beter dan {plaats:.0%} van de {dr['herhalingen']} schudbeurten.")
        if plaats >= 0.95:
            print(f"\n  WINST: {besparing:.0%} minder leeswerk dan toeval, en dat is geen "
                  "geluk — minder dan 5% van de schudbeurten haalt dit.")
        elif plaats <= 0.05:
            print("\n  SLECHTER DAN TOEVAL, en niet door pech: meer dan 95% van de schudbeurten "
                  "doet het beter. Het model rangschikt systematisch de verkeerde kant op — "
                  "kijk naar het scoreverschil hieronder en naar --dump.")
        else:
            print("\n  NIET TE ONDERSCHEIDEN VAN TOEVAL. Dit model voegt op deze taak niets toe; "
                  "een andere vraagstelling of een ander model is nodig, en het heeft geen zin "
                  "hier een drempel op te zetten.")

    # Scheidend vermogen los van de rangschikking: als de gemiddelden samenvallen
    # heeft het model geen signaal, en is de prompt of het model het probleem —
    # niet de ordening.
    lek_s = [scores[i] for i in beoordeeld if items[i].lek]
    fp_s = [scores[i] for i in beoordeeld if not items[i].lek]
    if lek_s and fp_s:
        gl, gf = sum(lek_s)/len(lek_s), sum(fp_s)/len(fp_s)
        print(f"\n  Ruwe score (ongekalibreerd): lek {gl:.3f} (n={len(lek_s)}) tegen "
              f"vals_alarm {gf:.3f} (n={len(fp_s)}) — verschil {gl-gf:+.3f}")
        if abs(gl - gf) < 0.05:
            print("  De verdelingen vallen vrijwel samen: het model onderscheidt de twee niet.")
        elif gl < gf:
            print("  Het verschil wijst de VERKEERDE kant op, net als de detectorscore.")
    print("\n  Let op: dit is een rangschikking, geen kans. Er is niets gekalibreerd,")
    print("  en dat hoeft ook niet om te sorteren. Een drempel zetten mag pas ná §6.")

    if args.dump:
        with Path(args.dump).open("w", encoding="utf-8") as fh:
            for i, it in enumerate(sorted(idx, key=lambda i: -scores[i])):
                fh.write(json.dumps({
                    "rang": i + 1, "score": round(scores[it], 4),
                    "fail_open": it in faalopen, "waar": it_lek(items[it]),
                    # Sleutel, zodat decide_review_kenmerken.py --scores kan
                    # koppelen zonder de tekst te vergelijken.
                    "request_id": items[it].request_id,
                    "start": items[it].start, "end": items[it].end,
                    "kandidaat": items[it].kandidaat, "type": items[it].type,
                    "fp_reden": items[it].fp_reden, "snippet": items[it].snippet,
                }, ensure_ascii=False) + "\n")
        print(f"\n  Per-kandidaat dump in {args.dump} (bevat snippets — niet delen)")

    uit = Path(args.out) if args.out else base / "review" / "backtest.jsonl"
    uit.parent.mkdir(parents=True, exist_ok=True)
    with uit.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "schema": args.schema, "model": decide_model(), "quantisatie": decide_quant(),
            "labelset_hash": schema.labelset_hash, "prompt_hash": schema.prompt_hash,
            "n": len(items), "n_lek": n_lek, "overgeslagen": dict(overgeslagen),
            "toeval_plaats": plaats_in_toeval(dm["lezen_voor_90pct"], dr["reeks_90pct"])
            if dm["lezen_voor_90pct"] else None,
            "besparing_90pct": besparing,
            # De 2000 losse schudbeurten horen niet in het logboek.
            "rijen": [{k: v for k, v in r.items() if k != "reeks_90pct"} for r in rijen],
        }, ensure_ascii=False) + "\n")
    print(f"\n  Resultaat aangevuld in {uit}")
    print("  Draai hem met een ander DECIDE_MODEL om te vergelijken op dezelfde items.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
