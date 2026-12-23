"""``python -m shadowlab <subcommand>`` — dispatch for the shadowlab CLI."""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from shadowlab.sample import Coverage


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="shadowlab", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    canary = sub.add_parser("canary", help="Injecteer synthetische PII en schrijf het manifest.")
    canary.add_argument("--count", type=int, default=10, help="aantal canary-requests")
    canary.add_argument("--seed", type=int, default=None, help="seed voor reproduceerbare waarden")
    canary.add_argument(
        "--dry-run",
        action="store_true",
        help="render en schrijf manifest, maar stuur niets naar de service",
    )

    export = sub.add_parser(
        "export",
        help=(
            "Exporteer nieuwe shadow-entries naar een JSONL-batch (draait op de VPS). "
            "Standaard gefilterd: geef --vault-id/--source, of --all voor alles."
        ),
    )
    export.add_argument("--page-size", type=int, default=500, help="rijen per DB-pagina")
    export.add_argument(
        "--vault-id",
        default=None,
        metavar="ID",
        help="exporteer alleen rijen met dit vault_id (eigen subdir + cursor)",
    )
    export.add_argument(
        "--source",
        default=None,
        metavar="NAAM",
        help="exporteer alleen rijen met deze source (eigen subdir + cursor)",
    )
    export.add_argument(
        "--all",
        action="store_true",
        help=(
            "exporteer alle shadow-entries (inclusief echte casustekst); "
            "verplicht als je geen --vault-id/--source geeft"
        ),
    )

    sample = sub.add_parser(
        "sample",
        help=(
            "Trek een per dag gestratificeerde steekproef uit het shadow-log (draait op "
            "de VPS). Anders dan export: geen cursor maar een grootboek, zodat "
            "nachtelijke runs door de voorraad roteren in plaats van alleen nieuwe "
            "rijen te pakken."
        ),
    )
    sample.add_argument(
        "--per-day",
        type=int,
        default=3,
        help=(
            "maximaal aantal records per kalenderdag (default 3). Het venster telt "
            "zoveel dagbuckets als er bewaardagen zijn, dus de nachtelijke capaciteit "
            "is per-day × SHADOW_RETENTION_DAYS; houd die boven de dagelijkse instroom"
        ),
    )
    sample.add_argument(
        "--retention-days",
        type=int,
        default=None,
        metavar="N",
        help=(
            "bewaartermijn van het shadow-log, voor de dekkingsmelding "
            "(default: SHADOW_RETENTION_DAYS)"
        ),
    )
    sample.add_argument(
        "--since",
        default=None,
        metavar="YYYY-MM-DD",
        help="ondergrens op timestamp (inclusief)",
    )
    sample.add_argument(
        "--until",
        default=None,
        metavar="YYYY-MM-DD",
        help="bovengrens op timestamp (exclusief)",
    )
    sample.add_argument(
        "--vault-id", default=None, metavar="ID", help="beperk tot dit vault_id"
    )
    sample.add_argument(
        "--source", default=None, metavar="NAAM", help="beperk tot deze source"
    )
    sample.add_argument(
        "--seed",
        type=int,
        default=None,
        help="seed voor een reproduceerbare trekking",
    )
    sample.add_argument(
        "--all",
        action="store_true",
        help=(
            "bevestig een steekproef zonder filter (inclusief echte casustekst); "
            "verplicht als je geen --vault-id/--source geeft"
        ),
    )
    sample.add_argument(
        "--dry-run",
        action="store_true",
        help="toon de trekking per dag zonder te ontsleutelen of te schrijven",
    )

    analyze = sub.add_parser(
        "analyze",
        help=(
            "Analyseer batch-JSONL's (default: alleen laag A / Presidio); "
            "schrijf findings + samenvatting. Laag B (GLiNER) expliciet aanzetten."
        ),
    )
    analyze.add_argument(
        "--batch",
        action="append",
        type=Path,
        default=None,
        metavar="FILE",
        help="batch-JSONL (herhaalbaar); default: alle shadow-batch-*.jsonl in de inbox",
    )
    analyze.add_argument(
        "--manifest",
        type=Path,
        default=None,
        metavar="FILE-or-DIR",
        help="canary-manifest (bestand of map); default: SHADOWLAB_MANIFEST_DIR",
    )
    analyze.add_argument(
        "--layers",
        nargs="+",
        default=["presidio"],
        metavar="LAAG",
        help=(
            "analysecelagen (default: alleen presidio — dependency-light; "
            "gliner/ollama expliciet via --layers presidio,gliner,ollama). "
            "Komma- of spatiegescheiden. Onbekende namen geven een fout."
        ),
    )
    analyze.add_argument(
        "--inbox",
        type=Path,
        default=None,
        help="inbox-map met batches (default: SHADOWLAB_INBOX_DIR)",
    )
    analyze.add_argument(
        "--findings-dir",
        type=Path,
        default=None,
        help="uitvoermap voor findings (default: SHADOWLAB_FINDINGS_DIR)",
    )

    prune = sub.add_parser(
        "prune",
        help=(
            "Wis findings/summaries/rapporten ouder dan de bewaartermijn, op basis "
            "van de batchdatum in de bestandsnaam (niet de wijzigingstijd)."
        ),
    )
    prune.add_argument(
        "--retention-days",
        type=int,
        default=30,
        help="bewaartermijn in dagen; 0 of lager = nooit opruimen (default 30)",
    )
    prune.add_argument(
        "--findings",
        type=Path,
        default=None,
        metavar="DIR",
        help="map met findings/summaries (default: SHADOWLAB_FINDINGS_DIR)",
    )
    prune.add_argument(
        "--report-dir",
        type=Path,
        default=None,
        help="map met rapporten (default: SHADOWLAB_REPORT_DIR)",
    )
    prune.add_argument(
        "--dry-run",
        action="store_true",
        help="toon wat er zou verdwijnen zonder te wissen",
    )

    gate_build = sub.add_parser(
        "gate-build",
        help=(
            "Vul de ijkset uit geanalyseerde canary-batches: records mét bekend "
            "residual (hard) en records waarvan vaststaat dat ze schoon zijn."
        ),
    )
    gate_build.add_argument(
        "--batch",
        action="append",
        type=Path,
        default=None,
        metavar="FILE",
        help="batch-JSONL (herhaalbaar); default: alle shadow-batch-*.jsonl in de inbox",
    )
    gate_build.add_argument(
        "--manifest",
        type=Path,
        default=None,
        metavar="FILE-or-DIR",
        help="canary-manifest (bestand of map); default: SHADOWLAB_MANIFEST_DIR",
    )
    gate_build.add_argument(
        "--inbox",
        type=Path,
        default=None,
        help="inbox-map met batches (default: SHADOWLAB_INBOX_DIR)",
    )
    gate_build.add_argument(
        "--fixtures",
        type=Path,
        default=None,
        metavar="DIR",
        help="map met de ijkset (default: SHADOWLAB_FIXTURES_DIR)",
    )
    gate_build.add_argument(
        "--dry-run",
        action="store_true",
        help="toon wat er bij zou komen zonder de ijkset te schrijven",
    )

    gate_bench = sub.add_parser(
        "gate-bench",
        help=(
            "Draai de ijkset: gate-recall en vals-positieven per record, per "
            "laag en voor de stapel. Schrijft het ijkpunt dat sectie 4 van het "
            "batchrapport toont."
        ),
    )
    gate_bench.add_argument(
        "--layers",
        nargs="+",
        default=["presidio", "gliner", "ollama"],
        metavar="LAAG",
        help=(
            "lagen die als gate gemeten worden (default: alle drie — een "
            "ijkpunt op één laag zegt niets over de stapel die 's nachts draait)"
        ),
    )
    gate_bench.add_argument(
        "--fixtures",
        type=Path,
        default=None,
        metavar="DIR",
        help="map met de ijkset (default: SHADOWLAB_FIXTURES_DIR)",
    )
    gate_bench.add_argument(
        "--report-dir",
        type=Path,
        default=None,
        help="uitvoermap voor het ijkpunt (default: SHADOWLAB_REPORT_DIR)",
    )
    gate_bench.add_argument(
        "--corpus",
        choices=["hard", "schoon", "beide"],
        default="beide",
        help="beperk de run tot één corpus (default: beide)",
    )
    gate_bench.add_argument(
        "--target-miss-rate",
        type=float,
        default=0.001,
        metavar="P",
        help=(
            "miskans die de draagkrachtregel moet onderbouwen (default 0.001); "
            "bepaalt hoeveel hard-records er nog nodig zijn"
        ),
    )

    report = sub.add_parser(
        "report",
        help="Genereer Markdown-batchrapporten en een trendregel uit findings.",
    )
    report.add_argument(
        "--findings",
        type=Path,
        default=None,
        metavar="DIR",
        help="map met summary-*.json en findings-*.jsonl (default: SHADOWLAB_FINDINGS_DIR)",
    )
    report.add_argument(
        "--report-dir",
        type=Path,
        default=None,
        help="uitvoermap voor rapporten (default: SHADOWLAB_REPORT_DIR)",
    )
    report.add_argument(
        "--force",
        action="store_true",
        help="overschrijf bestaande trendregels voor dezelfde batch-id",
    )
    report.add_argument(
        "--deploys",
        type=Path,
        default=None,
        metavar="PAD",
        help=(
            "uitrolregister met omslagpunten "
            "(default: SHADOWLAB_DEPLOYS_PATH, anders shadowlab/deploys.jsonl als dat bestaat)"
        ),
    )

    periode = sub.add_parser(
        "report-periode",
        help="Bouw de perioderapportage (vraag A + B) uit trend.jsonl en het grootboek.",
    )
    periode.add_argument("--van", required=True, metavar="JJJJ-MM-DD",
                         help="begin van de periode (verwerkingsdatum van de records)")
    periode.add_argument("--tot", required=True, metavar="JJJJ-MM-DD",
                         help="einde van de periode, inclusief")
    periode.add_argument("--report-dir", type=Path, default=None,
                         help="map met trend.jsonl (default: SHADOWLAB_REPORT_DIR)")
    periode.add_argument("--review-dir", type=Path, default=None,
                         help="map met verdicts.jsonl (default: SHADOWLAB_REVIEW_DIR)")
    periode.add_argument("--out", type=Path, default=None, metavar="PAD",
                         help="schrijf het rapport hierheen; zonder --out naar stdout")

    reid = sub.add_parser(
        "reid",
        help="Meet herleidbaarheid op een synthetische populatie en bewaar alleen aggregaten.",
    )
    reid.add_argument("--n", type=int, default=500, help="omvang synthetische populatie")
    reid.add_argument("--seed", type=int, default=1, help="seed voor reproduceerbare data")
    reid.add_argument(
        "--drempel",
        type=int,
        default=None,
        help="k-drempel voor herleidbaar (default: DEFAULT_DREMPEL)",
    )
    reid.add_argument(
        "--achtergrondkennis",
        required=True,
        help="expliciete achtergrondkennis-set uit het aanvallersmodel",
    )
    reid.add_argument(
        "--redact-date-time",
        required=True,
        choices=("aan", "uit"),
        help=(
            "datumregime van de redactor; verplicht, want het wint van .env. "
            "Neem de waarde waarmee de productieservice draait"
        ),
    )
    reid.add_argument(
        "--meetlat",
        default="grok,codex",
        metavar="NAMEN",
        help="kommalijst van grok en/of codex (default: grok,codex)",
    )
    reid.add_argument(
        "--report-dir",
        type=Path,
        default=None,
        help="map voor reid.jsonl (default: SHADOWLAB_REPORT_DIR)",
    )
    reid.add_argument(
        "--droog",
        action="store_true",
        help="redigeer en toon k-verdeling/aantal aanroepen, maar roep geen model aan en schrijf niets",
    )

    review = sub.add_parser(
        "review",
        help=(
            "Beoordeel openstaande vondsten en leg het oordeel vast in het "
            "grootboek (geen dossiertekst, alleen beslissingen)."
        ),
    )
    review.add_argument(
        "--filter",
        action="store_true",
        help=(
            "verberg vondsten die het ruisfilter als vals alarm voorspelt "
            "(alleen de categorieën die aantoonbaar nooit een lek verborgen) "
            "en vondsten die op de maskering zelf slaan; het aantal verborgen "
            "items wordt altijd gemeld"
        ),
    )
    review.add_argument(
        "--json",
        action="store_true",
        help="niet-interactief: openstaande items als JSON naar stdout",
    )
    review.add_argument(
        "--herzie",
        action="store_true",
        help=(
            "beoordeel opnieuw wat al een oordeel heeft maar waarvan de "
            "herleidbaarheid niet bij het oordeel past (vals alarm met "
            "direct/zwak, lek op een naam/ID met quasi/geen, echte datum met geen)"
        ),
    )
    review.add_argument(
        "--summary",
        action="store_true",
        help="toon precisie en heuristiek-overeenkomst, geen interactieve lus",
    )
    review.add_argument(
        "--reviewer",
        default=None,
        metavar="NAAM",
        help="wie oordeelt (default: $USER)",
    )
    review.add_argument(
        "--batch",
        default=None,
        metavar="ID",
        help="beperk tot batch-id's die dit fragment bevatten",
    )
    review.add_argument(
        "--findings",
        type=Path,
        default=None,
        metavar="DIR",
        help="map met findings/summaries (default: SHADOWLAB_FINDINGS_DIR)",
    )
    review.add_argument(
        "--review-dir",
        type=Path,
        default=None,
        metavar="DIR",
        help="map voor het grootboek (default: SHADOWLAB_REVIEW_DIR)",
    )

    decide_score = sub.add_parser(
        "decide-score",
        help=(
            "Scoor residual-kandidaten met decide() en bewaar alleen de verdeling, "
            "zodat de kalibratieset de retentie op findings overleeft."
        ),
    )
    decide_score.add_argument(
        "--schema",
        default=None,
        metavar="ID",
        help="beslisschema (default: pii.restlek.v1)",
    )
    decide_score.add_argument(
        "--url",
        default=None,
        metavar="URL",
        help="llama-server (default: DECIDE_URL)",
    )
    decide_score.add_argument(
        "--batch",
        default=None,
        metavar="ID",
        help="beperk tot batch-id's die dit fragment bevatten",
    )
    decide_score.add_argument(
        "--limit",
        type=int,
        default=0,
        metavar="N",
        help="scoor hoogstens N nieuwe kandidaten (voor een proefrun)",
    )
    decide_score.add_argument(
        "--findings",
        type=Path,
        default=None,
        metavar="DIR",
        help="map met findings/summaries (default: SHADOWLAB_FINDINGS_DIR)",
    )
    decide_score.add_argument(
        "--review-dir",
        type=Path,
        default=None,
        metavar="DIR",
        help="map voor decide_scores.jsonl, naast het grootboek (default: SHADOWLAB_REVIEW_DIR)",
    )

    args = parser.parse_args(argv)

    if args.command == "canary":
        return _run_canary(args)
    if args.command == "sample":
        return _run_sample(args)
    if args.command == "export":
        return _run_export(args)
    if args.command == "analyze":
        return _run_analyze(args)
    if args.command == "prune":
        return _run_prune(args)
    if args.command == "report":
        return _run_report(args)
    if args.command == "report-periode":
        return _run_periode_report(args)
    if args.command == "reid":
        return _run_reid(args)
    if args.command == "gate-build":
        return _run_gate_build(args)
    if args.command == "gate-bench":
        return _run_gate_bench(args)
    if args.command == "review":
        return _run_review(args)
    if args.command == "decide-score":
        return _run_decide_score(args)
    print(f"Onbekend commando: {args.command}", file=sys.stderr)
    return 2


def _run_export(args: argparse.Namespace) -> int:
    from app.vault import Vault, VaultConfig
    from shadowlab.config import ShadowlabConfig
    from shadowlab.export import ShadowExporter

    vault_id = args.vault_id
    source = args.source
    has_filter = vault_id is not None or source is not None

    if has_filter and args.all:
        print(
            "Gebruik --all of een filter (--vault-id/--source), niet beide.",
            file=sys.stderr,
        )
        return 2
    if not has_filter and not args.all:
        print(
            "ongefilterde export bevat echte casustekst; gebruik --all als dat "
            "de bedoeling is, of filter met --vault-id/--source",
            file=sys.stderr,
        )
        return 2

    config = ShadowlabConfig.from_env(require_token=False)
    vault = Vault(VaultConfig.from_env())
    result = ShadowExporter(
        vault,
        config.export_dir,
        page_size=args.page_size,
        vault_id=vault_id,
        source=source,
    ).run()

    if result.exported == 0:
        print("Geen nieuwe shadow-entries.")
    else:
        print(f"{result.exported} entries geëxporteerd naar {result.path}")
    if result.undecryptable:
        print(
            f"LET OP: {result.undecryptable} entries niet te ontsleutelen — "
            "controleer PII_MASTER_KEY.",
            file=sys.stderr,
        )
        return 1
    return 0


def _run_sample(args: argparse.Namespace) -> int:
    from app.audit import shadow_retention_days
    from app.vault import Vault, VaultConfig
    from shadowlab.config import ShadowlabConfig
    from shadowlab.sample import ShadowSampler

    has_filter = args.vault_id is not None or args.source is not None
    if has_filter and args.all:
        print(
            "Gebruik --all of een filter (--vault-id/--source), niet beide.",
            file=sys.stderr,
        )
        return 2
    if not has_filter and not args.all:
        print(
            "een ongefilterde steekproef bevat echte casustekst; gebruik --all als "
            "dat de bedoeling is, of filter met --vault-id/--source",
            file=sys.stderr,
        )
        return 2
    if args.per_day < 1:
        print("--per-day moet minstens 1 zijn.", file=sys.stderr)
        return 2

    retention_days = (
        args.retention_days if args.retention_days is not None else shadow_retention_days()
    )

    config = ShadowlabConfig.from_env(require_token=False)
    sampler = ShadowSampler(
        Vault(VaultConfig.from_env()),
        config.export_dir,
        per_day=args.per_day,
        since=args.since,
        until=args.until,
        vault_id=args.vault_id,
        source=args.source,
        seed=args.seed,
        retention_days=retention_days,
    )

    if args.dry_run:
        draw = sampler.select()
        if not draw.total:
            print("Niets meer te trekken — het grootboek dekt alle kandidaten.")
            _print_coverage(draw.coverage, args.per_day, retention_days)
            return 0
        for day in sorted(draw.per_day):
            print(f"  {day}: {len(draw.per_day[day])}")
        print(f"{draw.total} records zouden getrokken worden naar {sampler.export_dir}")
        _print_coverage(draw.coverage, args.per_day, retention_days)
        return 0

    result = sampler.run()

    if result.exhausted:
        print("Niets meer te trekken — het grootboek dekt alle kandidaten.")
        _print_coverage(result.coverage, args.per_day, retention_days)
        return 0
    spread = ", ".join(f"{day}: {n}" for day, n in sorted(result.per_day.items()))
    print(f"{result.exported} records getrokken naar {result.path}")
    print(f"Spreiding — {spread}")
    _print_coverage(result.coverage, args.per_day, retention_days)
    if result.undecryptable:
        print(
            f"LET OP: {result.undecryptable} entries niet te ontsleutelen — "
            "controleer PII_MASTER_KEY.",
            file=sys.stderr,
        )
        return 1
    return 0


def _print_coverage(coverage: Coverage, per_day: int, retention_days: int) -> None:
    """Meld wat het venster bevat en wat de trekking niet haalt.

    De oude uitvoer noemde alleen het aantal getrokken records. Daardoor bleef
    maandenlang onzichtbaar dat de greep kleiner was dan de instroom en dat het
    verschil op de bewaartermijn verdween.
    """
    print(
        f"Dekking — {coverage.candidates} in venster, "
        f"{coverage.already_drawn} eerder getrokken, "
        f"{coverage.drawn_now} nu, {coverage.backlog} nog onaangeroerd"
    )
    if coverage.expiring_unseen:
        print(
            f"LET OP: {coverage.expiring_unseen} records verlopen ongezien bij "
            f"{per_day}/dag en {retention_days} dagen retentie — verhoog --per-day "
            f"(capaciteit is nu {per_day * retention_days} records per venster).",
            file=sys.stderr,
        )


def _run_canary(args: argparse.Namespace) -> int:
    from shadowlab.canary.runner import CanaryRunner
    from shadowlab.config import ShadowlabConfig

    config = ShadowlabConfig.from_env(require_token=not args.dry_run)
    rng = random.Random(args.seed) if args.seed is not None else random.Random()
    runner = CanaryRunner(config, rng=rng)
    entries = runner.run(args.count, dry_run=args.dry_run)

    injected = sum(len(e["injections"]) for e in entries)
    mode = "dry-run, niets verstuurd" if args.dry_run else f"verstuurd naar {config.endpoint}"
    print(f"{len(entries)} canary-requests, {injected} waarden geïnjecteerd ({mode}).")
    print(f"Manifest: {config.manifest_dir}")
    return 0


def _run_analyze(args: argparse.Namespace) -> int:
    from shadowlab.analyze.pipeline import (
        analyze_batches,
        discover_batch_paths,
        discover_manifest_paths,
        load_manifest_index,
        resolve_layers,
    )
    from shadowlab.config import ShadowlabConfig

    config = ShadowlabConfig.from_env(require_token=False)
    inbox = args.inbox if args.inbox is not None else config.inbox_dir
    findings_dir = (
        args.findings_dir if args.findings_dir is not None else config.findings_dir
    )

    try:
        layers = resolve_layers(_expand_layer_names(args.layers))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except RuntimeError as exc:
        # e.g. gliner package missing when layer B is requested
        print(str(exc), file=sys.stderr)
        return 2

    try:
        batch_paths = discover_batch_paths(args.batch, inbox)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if not batch_paths:
        print(
            f"Geen batches gevonden (inbox: {inbox}). "
            "Gebruik --batch FILE of vul de inbox."
        )
        return 0

    manifest_paths = discover_manifest_paths(args.manifest, config.manifest_dir)
    manifest_index = load_manifest_index(manifest_paths)
    if not manifest_paths:
        print(
            "Geen canary-manifest geladen — alleen residuals (geen recall-cijfers)."
        )
    else:
        print(f"Manifest: {len(manifest_paths)} bestand(en), {sum(len(v) for v in manifest_index.values())} injecties geïndexeerd.")

    summaries = analyze_batches(batch_paths, findings_dir, manifest_index, layers)
    total_entries = sum(s["entries"] for s in summaries)
    total_residuals = sum(s["residual_count"] for s in summaries)
    total_misses = sum(s["redactor_misses"]["total"] for s in summaries)
    print(
        f"{len(summaries)} batch(es), {total_entries} entries geanalyseerd "
        f"({total_misses} redactor-misses, {total_residuals} residuals)."
    )
    print(f"Findings: {findings_dir}")
    return 0


def _run_prune(args: argparse.Namespace) -> int:
    from shadowlab.config import ShadowlabConfig
    from shadowlab.retention import prune

    config = ShadowlabConfig.from_env(require_token=False)
    findings_dir = args.findings or config.findings_dir
    report_dir = args.report_dir or config.report_dir

    result = prune(
        [findings_dir, report_dir],
        args.retention_days,
        dry_run=args.dry_run,
    )

    if args.retention_days <= 0:
        print("Bewaartermijn staat op nooit opruimen.")
        return 0

    verb = "zou verdwijnen" if args.dry_run else "opgeruimd"
    if result.total == 0:
        print(f"Retentie ({args.retention_days} dagen): niets {verb}.")
    else:
        spread = ", ".join(f"{n} {kind}" for kind, n in sorted(result.deleted.items()))
        print(f"Retentie ({args.retention_days} dagen): {spread} {verb}.")
    if result.unparsed:
        print(
            f"{len(result.unparsed)} bestand(en) zonder leesbare batchdatum "
            "overgeslagen (niet gewist).",
            file=sys.stderr,
        )
    return 0


def _run_report(args: argparse.Namespace) -> int:
    from shadowlab.config import ShadowlabConfig
    from shadowlab.report import generate_reports

    config = ShadowlabConfig.from_env(require_token=False)
    findings_dir = args.findings if args.findings is not None else config.findings_dir
    report_dir = args.report_dir if args.report_dir is not None else config.report_dir

    result = generate_reports(
        findings_dir,
        report_dir,
        force=args.force,
        review_dir=config.review_dir,
        deploys_path=args.deploys,
    )
    if result["batches"] == 0:
        print(f"Geen samenvattingen gevonden in {findings_dir}.")
        return 0
    print(
        f"{result['batches']} batchrapport(en) geschreven naar {report_dir} "
        f"(trend +{result['trend_appended']}, overgeslagen {result['trend_skipped']})."
    )
    # Luid melden, ook als er niets bijzonders is: een omslagpunt dat niemand
    # opmerkt is precies de stille fout waar dit register tegen bedoeld is.
    if result.get("omslag"):
        print(f"Jongste uitgerolde omslagpunt: {result['omslag']}.")
    else:
        print("Geen uitgerold omslagpunt in het register; geen epoch-markering.")
    return 0


def _run_gate_build(args: argparse.Namespace) -> int:
    """Voeg canary-records uit de inbox toe aan de ijkset.

    Draait vóór de analyse-stap zijn batches wist: daarna is de geredigeerde
    tekst weg en valt er niets meer te bevriezen. Productierecords worden
    overgeslagen — de ijkset overleeft de bewaartermijn en mag geen
    cliënttekst bevatten.
    """
    import json

    from shadowlab.analyze.pipeline import (
        discover_batch_paths,
        discover_manifest_paths,
        load_manifest_index,
    )
    from shadowlab.config import ShadowlabConfig
    from shadowlab.gate import (
        CORPUS_HARD,
        FIXTURES_FILENAME,
        build_fixtures,
        load_fixtures,
        merge_fixtures,
        write_fixtures,
    )

    config = ShadowlabConfig.from_env(require_token=False)
    inbox = args.inbox if args.inbox is not None else config.inbox_dir
    fixtures_dir = args.fixtures if args.fixtures is not None else config.fixtures_dir
    fixtures_path = fixtures_dir / FIXTURES_FILENAME

    try:
        batch_paths = discover_batch_paths(args.batch, inbox)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not batch_paths:
        print(f"Geen batches gevonden (inbox: {inbox}).")
        return 0

    manifest_paths = discover_manifest_paths(args.manifest, config.manifest_dir)
    if not manifest_paths:
        print(
            "Geen canary-manifest gevonden — zonder ground truth valt niet vast "
            "te stellen welk corpus een record hoort te vullen.",
            file=sys.stderr,
        )
        return 2
    manifest_index = load_manifest_index(manifest_paths)

    incoming: list[dict] = []
    for batch_path in batch_paths:
        records = [
            json.loads(line)
            for line in batch_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        incoming.extend(
            build_fixtures(records, manifest_index, batch_id=batch_path.stem)
        )

    existing = load_fixtures(fixtures_path)
    merged, added = merge_fixtures(existing, incoming)
    hard_new = sum(
        1 for f in merged[len(existing):] if f.get("corpus") == CORPUS_HARD
    )
    duplicates = len(incoming) - added

    if args.dry_run:
        print(
            f"{added} nieuwe fixture(s) ({hard_new} hard), {duplicates} al bekend. "
            "Niets geschreven (--dry-run)."
        )
        return 0

    write_fixtures(fixtures_path, merged)
    total_hard = sum(1 for f in merged if f.get("corpus") == CORPUS_HARD)
    print(
        f"{added} nieuwe fixture(s) toegevoegd ({hard_new} hard), "
        f"{duplicates} al bekend (zelfde tekst)."
    )
    print(
        f"IJkset: {len(merged)} fixtures ({total_hard} hard, "
        f"{len(merged) - total_hard} schoon) — {fixtures_path}"
    )
    return 0


def _run_gate_bench(args: argparse.Namespace) -> int:
    from shadowlab.analyze.pipeline import resolve_layers
    from shadowlab.config import ShadowlabConfig
    from shadowlab.gate import (
        CORPUS_CLEAN,
        CORPUS_HARD,
        FIXTURES_FILENAME,
        append_gate_trend,
        load_fixtures,
        run_benchmark,
        write_benchmark,
    )

    config = ShadowlabConfig.from_env(require_token=False)
    fixtures_dir = args.fixtures if args.fixtures is not None else config.fixtures_dir
    report_dir = args.report_dir if args.report_dir is not None else config.report_dir
    fixtures_path = fixtures_dir / FIXTURES_FILENAME

    fixtures = load_fixtures(fixtures_path)
    if not fixtures:
        print(
            f"IJkset is leeg ({fixtures_path}). Vul hem eerst met "
            "`shadowlab gate-build`.",
            file=sys.stderr,
        )
        return 2
    if args.corpus != "beide":
        wanted = CORPUS_HARD if args.corpus == "hard" else CORPUS_CLEAN
        fixtures = [f for f in fixtures if f.get("corpus") == wanted]
        if not fixtures:
            print(f"Geen fixtures in corpus '{args.corpus}'.", file=sys.stderr)
            return 2

    try:
        layers = resolve_layers(_expand_layer_names(args.layers))
    except (ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    hard = sum(1 for f in fixtures if f.get("corpus") == CORPUS_HARD)
    print(
        f"IJkrun over {len(fixtures)} fixtures ({hard} hard, "
        f"{len(fixtures) - hard} schoon) met lagen: "
        f"{', '.join(n for n, _ in layers)}."
    )

    def _progress(done: int, total: int) -> None:
        # Een drielaagse run over honderden fixtures duurt lang; zonder teken
        # van leven is niet te zien of hij hangt of werkt.
        if done % 25 == 0 or done == total:
            print(f"  {done}/{total}", flush=True)

    result = run_benchmark(
        fixtures,
        layers,
        target_miss_rate=args.target_miss_rate,
        progress=_progress,
    )
    path = write_benchmark(result, report_dir)
    append_gate_trend(result, report_dir)

    stack = result["stack"]
    evidence = result["evidence"]
    print()
    print(f"Gate-recall (stapel): {_pct(stack['gate_recall'])}", end="")
    ci = stack.get("gate_recall_ci")
    if ci:
        print(f"  [95%: {ci[0] * 100:.1f}–{ci[1] * 100:.1f}%]")
    else:
        print()
    for name, bucket in result["per_layer"].items():
        print(f"  {name} alleen: {_pct(bucket['gate_recall'])}")
    print(f"Vals-positief (stapel): {_pct(stack['false_positive_rate'])}")
    if evidence["trials_short"]:
        print(
            f"Draagkracht: {evidence['trials_have']} hard-record"
            f"{'' if evidence['trials_have'] == 1 else 's'}; voor een "
            f"miskans ≤{evidence['target_miss_rate'] * 100:.2f}% zijn er "
            f"{evidence['trials_needed']} nodig "
            f"({evidence['trials_short']} te weinig)."
        )
    print(f"IJkpunt: {path}")
    return 0


def _run_review(args: argparse.Namespace) -> int:
    """Interactieve of scriptbare beoordeling van openstaande vondsten.

    Het oordeel gaat naar het grootboek, de snippet blijft in het
    findings-bestand (en vervalt met de bewaartermijn). Daardoor kan dit
    bestand de bewaartermijn overleven en met een DPO gedeeld worden.
    """
    import json
    import os
    from datetime import UTC, datetime

    from shadowlab.config import ShadowlabConfig
    from shadowlab.review import (
        append_verdict,
        herleidbaarheid_suggestie,
        herleidbaarheid_toegestaan,
        heuristic_agreement,
        load_verdicts,
        precision_summary,
        sort_review_queue,
        verdicts_path,
    )

    if args.json and args.summary:
        print("Gebruik --json of --summary, niet beide.", file=sys.stderr)
        return 2

    config = ShadowlabConfig.from_env(require_token=False)
    findings_dir = args.findings if args.findings is not None else config.findings_dir
    review_dir = args.review_dir if args.review_dir is not None else config.review_dir
    reviewer = (
        args.reviewer
        or os.environ.get("USER")
        or os.environ.get("LOGNAME")
        or "onbekend"
    )
    ledger = verdicts_path(review_dir)
    verdicts = load_verdicts(ledger)

    if args.summary:
        _print_review_summary(precision_summary(verdicts), heuristic_agreement(verdicts))
        return 0

    if not findings_dir.is_dir():
        print(f"Findings-map niet gevonden: {findings_dir}", file=sys.stderr)
        return 1

    queue = _collect_review_queue(
        findings_dir, verdicts, batch=args.batch, herzie=args.herzie
    )
    # Vóór de splitsing json/interactief: anders draagt alleen de lus de
    # voorspelling en liegt `--json` er met louter null-waarden overheen.
    predict = _fp_reason_fn()
    for item in queue:
        item["predicted_fp_reason"] = _predict_fp(item, predict)

    hidden = 0
    if args.filter:
        from shadowlab.review import safe_filter_categories

        safe = safe_filter_categories()
        kept = [i for i in queue if i.get("predicted_fp_reason") not in safe]
        hidden = len(queue) - len(kept)
        queue = kept
    # Ná predicted_fp_reason: regel 1 leest dat veld, en vóór de toekenning
    # staat het er nog niet. Ná --filter: het filter haalt items weg, de
    # sleutel herschikt alleen wat blijft. Zelfde lijst voor --json en de lus.
    queue = sort_review_queue(queue)
    if args.json:
        json.dump(queue, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
        return 0

    if hidden:
        # Nooit stilzwijgend: een filter dat bepaalt wat een reviewer te zien
        # krijgt, is onderdeel van het meetinstrument. Wie niet weet hoeveel
        # er wegviel, kan niet beoordelen of dat terecht was.
        print(
            f"{hidden} item(s) verborgen door het ruisfilter "
            "(voorspeld vals alarm). Draai zonder --filter om ze te zien."
        )

    if not queue:
        print("Niets te herzien." if args.herzie else "Geen openstaande items.")
        return 0

    written = 0
    skipped: set[tuple[str, str]] = set()
    total = len(queue)

    print()
    if args.herzie:
        print(
            f"{total} item(s) om te herzien — de herleidbaarheid schuurt met het "
            "oordeel; het nieuwe oordeel komt als nieuwe regel, het oude blijft staan"
        )
    else:
        print(
            f"{total} openstaande item(s) — eerst zonder voorspelde ruisreden, "
            "dan een hoofdletter-einde; gelijke sleutel houdt de volgorde "
            "(nieuwste batch eerst)"
        )
    print(
        "l lek · v vals alarm · o onduidelijk · s record schoon · "
        "c categorie · q stop"
    )
    print(
        "na l/v loopt de tool door: bij v een categorie, bij l/v de "
        "herleidbaarheid (Enter = suggestie)"
    )
    print()

    for index, item in enumerate(queue, start=1):
        record_key = (item["batch_id"], item["request_id"])
        if record_key in skipped:
            continue
        # Bij herzien staat de oude categorie klaar; `c` vervangt haar.
        category: str | None = (item.get("vorig_oordeel") or {}).get("category")

        while True:
            _print_review_item(item, index, total, category)
            try:
                choice = input("> ").strip().lower()
            except EOFError:
                print()
                choice = "q"
            if choice == "q":
                print(f"{written} oordeel(en) vastgelegd in {ledger}")
                return 0
            if choice == "c":
                picked = _pick_category()
                if picked is not None:
                    category = picked
                    # Zonder deze regel is het verschil met het vorige scherm
                    # één regel bovenin, vlak nadat een menu van veertien
                    # regels langsschoof. Dat leest als "er is niets gebeurd",
                    # terwijl `c` alleen een label hangt aan het oordeel dat
                    # nog moet komen.
                    print(f"  ✓ categorie: {category} — geef nu je oordeel (l/v/o)")
                continue
            if choice == "s":
                append_verdict(
                    ledger,
                    {
                        "batch_id": item["batch_id"],
                        "request_id": item["request_id"],
                        "target": "record",
                        "span": None,
                        "verdict": "record_schoon",
                        "reviewer": reviewer,
                        "reviewed_at": datetime.now(UTC).isoformat(),
                    },
                )
                skipped.add(record_key)
                written += 1
                print("  record schoon — overige items van dit record afgesloten")
                print()
                break
            # `v 12` in één invoer: bij een lijst waar dezelfde reden
            # tientallen keren terugkomt scheelt dat de helft van de
            # aanslagen, en het verhoogt de categoriedekking — na de eerste
            # ronde droegen de meeste oordelen geen reden, en juist die
            # reden is het finetune-signaal.
            key, _, argument = choice.partition(" ")
            argument = argument.strip()
            verdict = {"l": "lek", "v": "vals_alarm", "o": "onduidelijk"}.get(key)
            if verdict is None:
                print("  onbekende toets — l/v/o/s/c/q (of bv. `v 12`)")
                continue
            if argument:
                picked = _category_by_number(argument)
                if picked is None:
                    print(f"  geen geldig categorienummer: {argument}")
                    continue
                category = picked
            # Geleide vervolgvragen. De categorie (waaróm vals alarm) hoort bij
            # een vals alarm, niet bij een echt lek; de herleidbaarheid hoort bij
            # alles wat blijft staan (HERLEIDBAARHEID in shadowlab/review.py).
            item_type = item.get("type")
            herleidbaarheid: str | None = None
            if verdict == "vals_alarm":
                if category is None:
                    category = _pick_category()
            if verdict in {"vals_alarm", "lek"}:
                herleidbaarheid = _pick_herleidbaarheid(
                    herleidbaarheid_suggestie(verdict, item_type, category),
                    herleidbaarheid_toegestaan(verdict, item_type),
                )
            rol: str | None = None
            if verdict == "lek" and item_type == "PERSON":
                rol = _pick_rol()
            append_verdict(
                ledger,
                {
                    "batch_id": item["batch_id"],
                    "request_id": item["request_id"],
                    "target": item["target"],
                    "span": item["span"],
                    "type": item_type,
                    "layers": item.get("layers") or [],
                    "recognizer": item.get("recognizer"),
                    "score": item.get("score"),
                    "verdict": verdict,
                    "category": category,
                    "herleidbaarheid": herleidbaarheid,
                    "rol": rol,
                    "predicted_fp_reason": item.get("predicted_fp_reason"),
                    "reviewer": reviewer,
                    "reviewed_at": datetime.now(UTC).isoformat(),
                },
            )
            written += 1
            beknopt = " · ".join(x for x in (verdict, herleidbaarheid, rol) if x)
            print(f"  vastgelegd: {beknopt}")
            print()
            break

    print(f"{written} oordeel(en) vastgelegd in {ledger}")
    return 0


def _run_periode_report(args: argparse.Namespace) -> int:
    """Perioderapportage. Leest trend.jsonl + het grootboek, geen dossierinhoud."""
    from datetime import date

    from shadowlab.config import ShadowlabConfig
    from shadowlab.report import generate_periode_report

    try:
        sinds = date.fromisoformat(args.van)
        tot = date.fromisoformat(args.tot)
    except ValueError:
        print("Gebruik --van/--tot als JJJJ-MM-DD.", file=sys.stderr)
        return 2
    if sinds > tot:
        print("--van ligt na --tot.", file=sys.stderr)
        return 2

    config = ShadowlabConfig.from_env(require_token=False)
    report_dir = args.report_dir if args.report_dir is not None else config.report_dir
    review_dir = args.review_dir if args.review_dir is not None else config.review_dir
    _, md = generate_periode_report(
        report_dir=report_dir, review_dir=review_dir,
        sinds=sinds, tot=tot, out_path=args.out,
    )
    if args.out is not None:
        print(f"Perioderapport geschreven naar {args.out}")
    else:
        print(md)
    return 0


def _run_reid(args: argparse.Namespace) -> int:
    """Synthetische re-id-meting; stdout bevat alleen aantallen en aggregaten."""
    import json

    from shadowlab.config import ShadowlabConfig
    from shadowlab.reid import (
        DEFAULT_DREMPEL,
        append_aggregaat,
        codex_meetlat,
        draai_meting,
        genereer_dossiers,
        genereer_populatie,
        grok_meetlat,
        k_verdeling,
        redigeer_dossiers,
        regime_van,
        residuele_k,
        standaard_redactor,
    )

    namen = [naam.strip() for naam in args.meetlat.split(",") if naam.strip()]
    if not namen or len(namen) != len(set(namen)) or set(namen) - {"grok", "codex"}:
        print("--meetlat verwacht grok, codex of grok,codex zonder dubbelen.", file=sys.stderr)
        return 2
    drempel = args.drempel if args.drempel is not None else DEFAULT_DREMPEL
    if args.n < 0:
        print("--n mag niet negatief zijn.", file=sys.stderr)
        return 2
    if drempel < 1:
        print("--drempel moet minstens 1 zijn.", file=sys.stderr)
        return 2

    config = ShadowlabConfig.from_env(require_token=False)
    report_dir = args.report_dir if args.report_dir is not None else config.report_dir
    aantal_aanroepen = args.n * len(namen)

    if args.droog:
        populatie = genereer_populatie(args.n, seed=args.seed)
        dossiers = genereer_dossiers(populatie, seed=args.seed)
        redactor = standaard_redactor(redact_date_time=args.redact_date_time == "aan")
        geredigeerde = redigeer_dossiers(dossiers, redactor)
        echte_k = residuele_k(populatie, geredigeerde)
        regime = regime_van(redactor)
        print(f"regime: {json.dumps(regime, sort_keys=True) if regime else 'onbekend'}")
        print(f"k-verdeling: {json.dumps(k_verdeling(list(echte_k.values())), sort_keys=True)}")
        print(f"modelaanroepen bij een echte run: {aantal_aanroepen}")
        return 0

    print(f"modelaanroepen: {aantal_aanroepen}")
    fabrieken = {"grok": grok_meetlat, "codex": codex_meetlat}
    meetlatten = {naam: fabrieken[naam]() for naam in namen}
    record = draai_meting(
        n=args.n,
        seed=args.seed,
        achtergrondkennis=args.achtergrondkennis,
        meetlatten=meetlatten,
        drempel=drempel,
        redact_fn=standaard_redactor(redact_date_time=args.redact_date_time == "aan"),
    )
    path = append_aggregaat(report_dir, record)
    print(f"aggregaat geschreven naar {path}")
    if not record["volledig"]:
        print("meting onvolledig; zie de uitvaltellingen in het aggregaat", file=sys.stderr)
        return 1
    return 0


def _run_decide_score(args: argparse.Namespace) -> int:
    """Nachtstap: scoor wat nog geen verdeling heeft; zie shadowlab/decide_scores.py."""
    from shadowlab.config import ShadowlabConfig
    from shadowlab.decide_scores import DEFAULT_SCHEMA, run

    config = ShadowlabConfig.from_env(require_token=False)
    findings_dir = args.findings if args.findings is not None else config.findings_dir
    review_dir = args.review_dir if args.review_dir is not None else config.review_dir
    return run(
        findings_dir,
        review_dir,
        url=args.url,
        schema_id=args.schema or DEFAULT_SCHEMA,
        batch=args.batch,
        limit=args.limit,
    )


def _collect_review_queue(
    findings_dir: Path,
    verdicts: list[dict],
    *,
    batch: str | None,
    herzie: bool = False,
) -> list[dict]:
    """Openstaande items, nieuwste batch eerst, alleen productiestromen.

    Met ``herzie`` juist de al beoordeelde items waarvan de herleidbaarheid
    schuurt (``herzie_items``), uit dezelfde findings — zo staat de snippet erbij.
    """
    import json

    from shadowlab.review import (
        REVIEWABLE_STREAMS,
        batch_stream,
        herzie_items,
        pending_items,
    )

    select = herzie_items if herzie else pending_items

    queue: list[dict] = []
    summaries = [
        path
        for path in findings_dir.glob("summary-*.json")
        if not path.name.endswith(".pre-stream-backfill")
    ]
    summaries.sort(key=lambda path: path.name, reverse=True)
    for summary_path in summaries:
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        batch_id = str(summary.get("batch_id") or "")
        if not batch_id or (batch and batch not in batch_id):
            continue
        if batch_stream(summary) not in REVIEWABLE_STREAMS:
            continue
        findings_path = findings_dir / f"findings-{batch_id}.jsonl"
        findings: list[dict] = []
        if findings_path.is_file():
            for line in findings_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        findings.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        queue.extend(select(findings, verdicts, batch_id=batch_id))
    return queue


def _print_review_item(
    item: dict, index: int, total: int, category: str | None
) -> None:
    layers = ", ".join(item.get("layers") or []) or "—"
    score = item.get("score")
    score_txt = "—" if score is None else str(score)
    print(
        f"{index}/{total}  {item['batch_id']}  {item['request_id']}  "
        f"{item.get('type') or '—'}  lagen: {layers}  score {score_txt}"
    )
    if item.get("target") == "redaction":
        recognizer = item.get("recognizer") or "—"
        print(
            f"  REDACTIE — dit is weggehaald, klopt dat?  recognizer: {recognizer}"
        )
        # De toetsen betekenen hier iets anders dan bij een residual, en dat
        # moet erbij staan. "l = lek" op een redactie dwingt de reviewer elke
        # keer tot een vertaalslag in zijn hoofd, en vertaalslagen leveren
        # verkeerd gelabelde data — precies wat dit grootboek niet moet doen.
        print("      l = terecht geredigeerd · v = onterecht (over-redactie)")
    predicted = item.get("predicted_fp_reason")
    if predicted:
        print(f"  heuristiek voorspelt vals alarm: {predicted}")
    vorig = item.get("vorig_oordeel")
    if vorig:
        print(
            f"  HERZIEN — eerder: {vorig.get('verdict')} · "
            f"{vorig.get('category') or '—'} · {vorig.get('herleidbaarheid')}"
        )
        print(f"      waarom: {item.get('twijfel')}")
    if category:
        print(f"  categorie: {category}")
    print(f"  {_mark_snippet(item)}")


def _mark_snippet(item: dict) -> str:
    """Snippet met de vondst gemarkeerd; zelfde offset als de analyselagen."""
    snippet = item.get("snippet") or ""
    span = item.get("span") or [0, 0]
    start, end = int(span[0] or 0), int(span[1] or 0)
    off = min(30, start)
    length = max(0, end - start)
    if off + length > len(snippet):
        return snippet
    before, hit, after = snippet[:off], snippet[off : off + length], snippet[off + length :]
    return f"{before}»»»{hit}«««{after}"


def _hit_of(item: dict) -> str:
    snippet = item.get("snippet") or ""
    span = item.get("span") or [0, 0]
    start, end = int(span[0] or 0), int(span[1] or 0)
    off = min(30, start)
    length = max(0, end - start)
    if off + length > len(snippet):
        return snippet
    return snippet[off : off + length]


def _fp_reason_fn():
    """Laad ``fp_reason`` uit het inspectiescript, of None als dat niet lukt.

    De heuristiek leeft daar bewust: review.py is puur het grootboek. Hier
    wordt alleen de voorspelling naast het oordeel gezet, zodat hij meetbaar
    wordt.
    """
    import importlib.util

    path = Path(__file__).resolve().parent.parent / "scripts" / "shadowlab_inspect_misses.py"
    spec = importlib.util.spec_from_file_location("_shadowlab_inspect_misses", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception:
        return None
    return getattr(module, "fp_reason", None)


def _predict_fp(item: dict, predict) -> str | None:
    """Voorspelling van ``fp_reason`` voor dit item, of None.

    Niet op redacties: die heuristiek classificeert de *gedetecteerde tekst*
    van een residual, en bij een redactie is dat onderwerp per definitie een
    gemaskeerd token. Ze zou dus op élke redactie "al-gemaskeerde ###-reeks"
    antwoorden. Dat is geen voorspelling maar een artefact van de vorm, en
    het went de reviewer eraan die regel te negeren — juist de regel die bij
    residuals wél iets zegt.
    """
    if predict is None or item.get("target") == "redaction":
        return None
    try:
        return predict(_hit_of(item), item.get("type"))
    except Exception:
        return None


def _category_by_number(raw: str) -> str | None:
    """Categorie op nummer uit de vaste taxonomie, of None bij onzin."""
    from shadowlab.review import FP_CATEGORIES

    try:
        index = int(raw)
    except ValueError:
        return None
    if 1 <= index <= len(FP_CATEGORIES):
        return FP_CATEGORIES[index - 1]
    return None


def _pick_category() -> str | None:
    from shadowlab.review import FP_CATEGORIES

    print("  categorie (leeg = geen):")
    for i, name in enumerate(FP_CATEGORIES, start=1):
        print(f"    {i:>2}. {name}")
    try:
        raw = input("  nummer> ").strip()
    except EOFError:
        print()
        return None
    if not raw:
        return None
    try:
        index = int(raw)
    except ValueError:
        print("  geen geldig nummer")
        return None
    if 1 <= index <= len(FP_CATEGORIES):
        return FP_CATEGORIES[index - 1]
    print("  nummer buiten bereik")
    return None


def _pick_rol() -> str:
    """Wiens naam bleef er staan; Enter = cliënt (besluit 15-10, ``ROLLEN``).

    De default is de conservatieve kant: een naam die niet expliciet als derde
    is aangemerkt telt in vraag A.
    """
    while True:
        print(
            "  rol — c cliënt (of naaste met dezelfde achternaam) · "
            "d derde (behandelaar, instelling) (Enter = cliënt):"
        )
        try:
            raw = input("  r> ").strip().lower()
        except EOFError:
            print()
            return "cliënt"
        if raw in {"", "c"}:
            return "cliënt"
        if raw == "d":
            return "derde"
        print("  onbekende toets — c of d")


def _pick_herleidbaarheid(
    default: str | None, toegestaan: frozenset[str] | None = None
) -> str | None:
    """Vraag de herleidbaarheid; Enter neemt de suggestie over.

    De vier waarden komen uit ``HERLEIDBAARHEID`` in shadowlab/review.py:
    ``direct``/``zwak`` zijn identifier-lekken (laag A/B–C, vraag A), ``quasi``
    is het bewust behouden mozaïek-oppervlak (vraag B), ``geen`` is ruis.
    ``toegestaan`` komt uit ``herleidbaarheid_toegestaan``: alleen die waarden
    staan in het menu, zodat ``append_verdict`` nooit midden in de lus weigert.
    """
    alle = {"d": "direct", "z": "zwak", "q": "quasi", "g": "geen"}
    keuze = {k: v for k, v in alle.items() if toegestaan is None or v in toegestaan}
    if default not in keuze.values():
        default = None
    hint = f" (Enter = {default})" if default else ""
    menu = " · ".join(f"{k} {v}" for k, v in keuze.items())
    while True:
        print(f"  herleidbaarheid — {menu}{hint}:")
        try:
            raw = input("  h> ").strip().lower()
        except EOFError:
            print()
            return default
        if not raw:
            return default
        if raw in keuze:
            return keuze[raw]
        if raw in alle:
            # Uitleggen, niet alleen weigeren: dit is precies de verwarring
            # die de guard bestaat om te voorkomen.
            print(
                f"  {alle[raw]} past niet bij dit oordeel — direct/zwak is een "
                "identificator (zwak = naamdeel), quasi/geen is dat niet"
            )
            continue
        print(f"  onbekend — {'/'.join(keuze)} of Enter voor de suggestie")


def _print_review_summary(summary: dict, agreement: dict) -> None:
    print("Oordelen")
    for name, count in summary["totals"].items():
        print(f"  {name:<16} {count}")
    print()
    in_scope = summary.get("in_scope") or {}
    out_scope = summary.get("out_of_scope") or {}
    print("Precisie binnen redactie-scope  (PERSON, ADDRESS, BSN, IBAN, tel, e-mail, polis)")
    print(
        f"  {_pct(in_scope.get('precision'))}  "
        f"({in_scope.get('lek', 0)} lek / "
        f"{in_scope.get('lek', 0) + in_scope.get('vals_alarm', 0)} beoordeeld)"
    )
    print("Buiten scope (LOCATION, DATE_TIME, OTHER — wel gedetecteerd, niet geredigeerd)")
    print(
        f"  {_pct(out_scope.get('precision'))}  "
        f"({out_scope.get('lek', 0)} lek / "
        f"{out_scope.get('lek', 0) + out_scope.get('vals_alarm', 0)} beoordeeld)"
    )
    print()
    print("Precisie per type  (lek / lek+vals_alarm)")
    _print_precision_bucket(summary["by_type"])
    print()
    print("Precisie per laag")
    _print_precision_bucket(summary["by_layer"])
    print()
    print("Precisie per recognizer")
    _print_precision_bucket(summary["by_recognizer"])
    print()
    over = summary["over_redaction"]
    # Dezelfde verdictwaarden, andere betekenis: bij een redactie is `lek`
    # "terecht weggehaald" en `vals_alarm` "over-redactie". Het grootboek mag
    # één woordenschat houden, maar dit scherm hoort de betekenis te tonen die
    # hier geldt — anders leest een lezer 'lek 1' als een gemist gegeven.
    print("Over-redactie  (was de redactie terecht?)")
    print(
        f"  terecht {over['lek']}  onterecht {over['vals_alarm']}  "
        f"onduidelijk {over['onduidelijk']}  "
        f"aandeel onterecht {_pct(over['rate'])}"
    )
    print()
    print("Heuristiek (predicted_fp_reason)")
    print(f"  voorspeld vals alarm   {agreement['predicted_fp']}")
    print(f"  terecht gefilterd      {agreement['confirmed_fp']}")
    print(f"  verborgen lek          {agreement['hidden_leak']}")
    print(f"  onduidelijk            {agreement['unresolved']}")
    print(f"  verborgen-lek-aandeel  {_pct(agreement['hidden_leak_rate'])}")


def _print_precision_bucket(bucket: dict) -> None:
    if not bucket:
        print("  —")
        return
    for name, stats in bucket.items():
        print(
            f"  {name:<22} {_pct(stats['precision'])}  "
            f"({stats['lek']} lek / {stats['lek'] + stats['vals_alarm']} beoordeeld)"
        )


def _pct(value: float | None) -> str:
    return "n.v.t." if value is None else f"{value * 100:.1f}%"


def _expand_layer_names(raw: list[str] | None) -> list[str]:
    """Accept ``presidio,gliner`` and ``presidio gliner`` alike."""
    if not raw:
        return ["presidio"]
    names: list[str] = []
    for item in raw:
        for part in str(item).split(","):
            name = part.strip()
            if name:
                names.append(name)
    return names or ["presidio"]


if __name__ == "__main__":
    raise SystemExit(main())
