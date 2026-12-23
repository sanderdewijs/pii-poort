"""De redactiestap van de herleidbaarheidsmeting.

Ontwerp: ``docs/herleidbaarheidsmeting-ontwerp.md`` §3, stap 3. Draai elk
synthetisch dossier door de redactor onder het productieregime en bepaal welke
quasi-surfaces overleefden — dat overgebleven profiel is waarop de echte ``k``
telt (kleiner profiel na strengere redactie = hogere ``k`` = minder herleidbaar).

De kern is puur en testbaar met een geïnjecteerde ``redact_fn``: er komt geen
redactor, geen presidio en geen echte data aan te pas. De echte adapter die de
service-redactor aanroept (``standaard_redactor``) is een dun, apart laagje met
luie imports, zodat deze module licht importeert en de kern zonder de
service-omgeving te toetsen is.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from shadowlab.reid.dossier import Dossier
from shadowlab.reid.populatie import QUASI_VELDEN, Persoon

RedactFn = Callable[[str], str]

# Wat het regime van een redactor beschrijft. ``datumoperator`` is "geen" zolang
# de operator uit datum-operator-ontwerp.md niet gebouwd is: datums worden dan
# getokeniseerd (``redact_date_time``) of blijven volledig staan, nooit tot een
# jaartal teruggebracht.
REGIME_SLEUTELS = (
    "redact_date_time",
    "datumoperator",
    "gliner",
    "score_threshold",
    "caps_rescan",
    "initials_rescan",
    "name_extend",
    "urldecode_rescan",
)


class Redactor:
    """Een ``redact_fn`` die zegt onder welk regime hij draait.

    Het regime wordt afgeleid uit wat de redactor werkelijk gebruikt, niet
    beweerd: een meting die "regime X" noteert terwijl regime Y draaide, is
    dezelfde stille fout als een reeks die over een ``token_epoch`` heen loopt.
    """

    def __init__(self, fn: RedactFn, regime: dict[str, object]) -> None:
        self._fn = fn
        self.regime = {k: regime[k] for k in REGIME_SLEUTELS if k in regime}

    def __call__(self, tekst: str) -> str:
        return self._fn(tekst)


def regime_van(redact_fn: RedactFn) -> dict[str, object] | None:
    """Het regime van een redactor, of ``None`` als hij het niet meldt.

    ``None`` is eerlijk: het record zegt dan "onbekend" in plaats van het
    productieregime aan te nemen voor een redactor die misschien iets anders doet.
    """
    regime = getattr(redact_fn, "regime", None)
    return dict(regime) if isinstance(regime, dict) else None


@dataclass(frozen=True)
class GeredigeerdDossier:
    """Uitkomst van de redactie voor één dossier, met de grondwaarheid ernaast.

    ``overgebleven_velden`` zijn de quasi-velden waarvan de surface nog in de
    geredigeerde tekst staat — het residuele profiel. ``directe_verwijderd``
    zegt per directe identifier of de redactor hem daadwerkelijk weghaalde;
    blijft er een ``False`` staan, dan is dat een echte-lek-signaal (vraag A),
    geen herleidbaarheidsvraag.
    """

    persoon_id: int
    tekst: str
    overgebleven_velden: tuple[str, ...]
    verwijderde_velden: tuple[str, ...]
    directe_verwijderd: dict[str, bool]


def _aanwezig(surface: str, tekst: str) -> bool:
    return bool(surface) and surface in tekst


def beoordeel_redactie(
    dossier: Dossier, geredigeerde_tekst: str, velden: Sequence[str] = QUASI_VELDEN
) -> GeredigeerdDossier:
    """Bepaal per quasi-veld of het overleefde, en of de directe identifiers weg zijn.

    Overleving is een substring-check op de surface — dezelfde geest als de
    residual-scanner: staat de waarde nog letterlijk in de uitvoer, dan telt hij
    mee in het mozaïekoppervlak.
    """
    overgebleven = tuple(
        veld for veld in velden if _aanwezig(dossier.quasi.get(veld, ""), geredigeerde_tekst)
    )
    verwijderd = tuple(veld for veld in velden if veld not in overgebleven)
    directe_verwijderd = {
        typ: not _aanwezig(surface, geredigeerde_tekst)
        for typ, surface in dossier.directe.items()
    }
    return GeredigeerdDossier(
        persoon_id=dossier.persoon_id,
        tekst=geredigeerde_tekst,
        overgebleven_velden=overgebleven,
        verwijderde_velden=verwijderd,
        directe_verwijderd=directe_verwijderd,
    )


def redigeer_dossiers(
    dossiers: Sequence[Dossier],
    redact_fn: RedactFn,
    velden: Sequence[str] = QUASI_VELDEN,
) -> list[GeredigeerdDossier]:
    """Redigeer elk dossier met ``redact_fn`` en beoordeel de overleving.

    ``redact_fn`` neemt de tekst en geeft de geredigeerde tekst terug; in
    productie is dat ``standaard_redactor()``, in een test een eenvoudige stand-in.
    """
    return [beoordeel_redactie(d, redact_fn(d.tekst), velden) for d in dossiers]


def residuele_k(
    populatie: Sequence[Persoon], geredigeerde: Sequence[GeredigeerdDossier]
) -> dict[int, int]:
    """De echte ``k`` per dossier, ná redactie, over de overgebleven velden.

    Per dossier telt ``k`` hoeveel personen in de populatie hetzelfde profiel
    dragen op precies de velden die dit dossier overhield. Zijn er geen velden
    over (alles geredigeerd), dan deelt iedereen het lege profiel en is
    ``k = len(populatie)`` — volledig niet-herleidbaar.
    """
    persoon_op_id = {p.id: p for p in populatie}
    tellers: dict[tuple[str, ...], Counter] = {}
    uitkomst: dict[int, int] = {}
    for gd in geredigeerde:
        velden = gd.overgebleven_velden
        if velden not in tellers:
            tellers[velden] = Counter(p.profiel(velden) for p in populatie)
        persoon = persoon_op_id[gd.persoon_id]
        uitkomst[gd.persoon_id] = tellers[velden][persoon.profiel(velden)]
    return uitkomst


def standaard_redactor(
    vault_id: str = "reid-synthetiek",
    *,
    redact_date_time: bool | None = None,
    vault_db: Path | None = None,
) -> Redactor:
    """Een ``redact_fn`` die de echte service-redactor draait, en zegt onder welk regime.

    ``redact_date_time`` kiest het datumregime expliciet en wint van de
    omgeving en van ``.env``. Neem de waarde waarmee de productieservice
    draait. ``None`` volgt de
    omgeving; het gemelde regime zegt dan wat dat opleverde. Een eerdere
    ``setdefault("false")`` deed niets zodra ``ShadowlabConfig`` de ``.env``
    met ``REDACT_DATE_TIME=true`` had geladen (gevonden 30-09).

    De vault is een wegwerpvault: een eigen SQLite-bestand in een tempmap met
    een willekeurige sleutel, bewust níét ``VaultConfig.from_env()``. Op de VPS
    wijst ``VAULT_DB_PATH`` naar de productievault met echte persoonsgegevens,
    en daar horen geen synthetische tokens in. Een eerdere versie beloofde dit
    in de docstring maar las wel de omgeving (gevonden 30-09 bij ``reid --droog``).
    ``vault_db`` is er voor de tests; zonder wordt de map opgeruimd bij afsluiten.
    """
    import atexit
    import os
    import secrets
    import shutil
    import tempfile

    from app.analyzer import (
        analyze_text,
        caps_rescan_enabled,
        filter_entities,
        get_analyzer,
        gliner_enabled,
        initials_rescan_enabled,
        name_extend_enabled,
        score_threshold,
        urldecode_rescan_enabled,
    )
    from app.pseudonymizer import pseudonymize_text
    from app.vault import Vault, VaultConfig

    analyzer = get_analyzer()
    if vault_db is None:
        wegwerp = tempfile.mkdtemp(prefix="reid-vault-")
        atexit.register(shutil.rmtree, wegwerp, ignore_errors=True)
        vault_db = Path(wegwerp) / "vault.db"
    vault = Vault(VaultConfig(db_path=vault_db, master_key=secrets.token_bytes(32)))
    # filter_entities is de enige lezer van REDACT_DATE_TIME; de expliciete
    # keuze geldt alleen voor deze aanroep, de omgeving blijft daarna zoals hij was.
    oud = os.environ.get("REDACT_DATE_TIME")
    if redact_date_time is not None:
        os.environ["REDACT_DATE_TIME"] = "true" if redact_date_time else "false"
    try:
        entities = filter_entities(analyzer, None, None)
    finally:
        if oud is None:
            os.environ.pop("REDACT_DATE_TIME", None)
        else:
            os.environ["REDACT_DATE_TIME"] = oud

    # analyze_text leest de drempel en de rescan-schakelaars bij élke aanroep
    # uit de omgeving. Een regime dat eenmalig wordt vastgelegd, kan dus tijdens
    # een run onwaar worden. De drempel gaat daarom expliciet mee; de schakelaars
    # worden per aanroep vergeleken, en een afwijking is een harde fout.
    drempel = score_threshold()

    def schakelaars() -> dict[str, bool]:
        return {
            "caps_rescan": caps_rescan_enabled(),
            "initials_rescan": initials_rescan_enabled(),
            "name_extend": name_extend_enabled(),
            "urldecode_rescan": urldecode_rescan_enabled(),
        }

    vast = schakelaars()

    def redact(tekst: str) -> str:
        nu = schakelaars()
        if nu != vast:
            raise RuntimeError(
                f"rescan-schakelaars veranderden tijdens de meting: {vast} -> {nu}; "
                "het regime in het record zou dan niet meer kloppen"
            )
        results = analyze_text(analyzer, tekst, entities, threshold=drempel)
        redacted, _ = pseudonymize_text(tekst, vault_id, results, vault)
        return redacted

    # Afgeleid uit wat hij gebruikt: de entiteitenlijst (``None`` betekent
    # "alles", dus ook DATE_TIME), de vastgezette drempel en de schakelaars.
    regime = {
        "redact_date_time": entities is None or "DATE_TIME" in entities,
        "datumoperator": "geen",
        "gliner": gliner_enabled(),
        "score_threshold": drempel,
        **vast,
    }
    return Redactor(redact, regime)
