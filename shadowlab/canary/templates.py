"""
Log-line templates that embed canary values in traffic that looks like the calling application's.

Every template carries a difficulty label so the report can split recall by
how hostile the surrounding text is:

- ``plain``    — PII in ordinary prose, the base case every layer must win
- ``embedded`` — PII inside JSON payloads, stacktraces, URL query strings,
                 key=value log lines
- ``mangled``  — the value itself is deformed (spaces in a BSN, a line break
                 through a name, a typo) the way real logs deform things
- ``rommel``   — vrije gebruikersinvoer: kleine letters, spreektaal, geen
                 interpunctie. Dit is de vorm waar de ``ner``-laag op
                 inzakt (annotatielaag-en-rag-keten.md §1), en tegelijk de
                 enige groep die een **rol** als ground truth draagt

The manifest must record the value **as it appears in the text** (the
``surface``), not just the canonical form: leak detection later searches the
redacted text for the surface string, and for mangled canaries those differ.
"""

from __future__ import annotations

import random
import re
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from string import Template as StrTemplate

from shadowlab.canary.values import GENERATORS, CanaryValue

Mangler = Callable[[str, random.Random], str]


# ----------------------------------------------------------------- manglers


def mangle_bsn_grouped(value: str, rng: random.Random) -> str:
    sep = rng.choice([" ", "."])
    return f"{value[:3]}{sep}{value[3:6]}{sep}{value[6:]}"


def mangle_linebreak(value: str, rng: random.Random) -> str:
    """Break a multi-word value across a line, like wrapped log output."""
    parts = value.split(" ")
    if len(parts) < 2:
        return value
    cut = rng.randrange(1, len(parts))
    return " ".join(parts[:cut]) + "\n" + " ".join(parts[cut:])


def mangle_typo(value: str, rng: random.Random) -> str:
    """Swap two adjacent letters somewhere past the first character."""
    letters = [i for i in range(1, len(value) - 1) if value[i].isalpha() and value[i + 1].isalpha()]
    if not letters:
        return value
    i = rng.choice(letters)
    return value[:i] + value[i + 1] + value[i] + value[i + 2:]


def mangle_initials(value: str, rng: random.Random) -> str:
    """Vervang de voornaam door initialen: ``Anna de Wildeboer`` -> ``A.J. de Wildeboer``.

    Meetaanleiding: in productie lekte een volledige naam in een
    briefhoofd. ``tests/test_briefhoofd_namen.py`` wees uit dat de combinatie
    van initialen en een kop de NER-laag blind maakt — en dat geen enkel
    canary-sjabloon die vorm injecteerde. Dit sjabloon dicht die blinde vlek,
    zodat de fix gemeten blijft in plaats van eenmalig getest.

    Eén of twee initialen, want beide vormen komen voor en ze gedragen zich
    verschillend: één initiaal deelt zijn vorm met een genummerde kop
    (``A. Voorgeschiedenis``) en is daarom het lastigst.
    """
    parts = value.split(" ")
    if len(parts) < 2 or not parts[0][:1].isalpha():
        return value
    first, rest = parts[0], parts[1:]
    if rng.choice((1, 2)) == 1:
        initials = f"{first[0].upper()}."
    else:
        initials = f"{first[0].upper()}.{rng.choice('BCDGHJKLMPRSTVW')}."
    return " ".join([initials, *rest])


RELATIEWOORDEN = (
    "mijn man",
    "mijn vrouw",
    "mijn dochter",
    "mijn zoon",
    "onze huisarts",
    "mijn moeder",
)
"""Bezittelijk voornaamwoord plus relatie- of rolwoord, de context waar de naam achter staat.

Het patroon dekt de helft van de bevestigde PERSON-lekken uit een reviewronde,
en het is een contextregel zonder model. Eén vaste formulering zou maar één vorm van dat patroon
meten, waarna de regel van stap 4 zou kunnen slagen op "mijn man" en falen op
"onze huisarts" zonder dat de meting het ziet.

``onze huisarts`` staat er bewust bij: dat is een rolwoord en geen
familierelatie, en juist die combinatie — een behandelaar die met naam genoemd
wordt — was de andere helft.

Bekend en geaccepteerd: relatiewoord en naam worden onafhankelijk getrokken,
dus "mijn dochter Willem" komt voor. Wat gemeten wordt is de *vorm*
— bezittelijk voornaamwoord, relatiewoord, hoofdletter — en daar doet het
geslacht niet aan mee. Ze wél laten overeenkomen vraagt gegenderde
naamlijsten in ``values.py``, en dat is een grotere ingreep dan de meting
rechtvaardigt. Wie ooit een laag toevoegt die over de *betekenis* van die
combinatie oordeelt, moet dit eerst rechtzetten.
"""


def mangle_voornaam(value: str, rng: random.Random) -> str:
    """Houd alleen de voornaam over: ``Anna de Wildeboer`` -> ``Anna``.

    Meetaanleiding: van de bevestigde PERSON-lekken in een reviewronde was
    de helft een losse voornaam direct achter een
    relatiewoord ("mijn man «Piet»"). Geen enkel sjabloon injecteerde die
    vorm, dus de blinde vlek was onmeetbaar terwijl hij de grootste groep
    was. Zonder deze mangler zou de regel die hem gaat dekken (stap 4 van de
    uitrolvolgorde) zichzelf niet kunnen bewijzen.

    De naamgenerator levert voornamen van vier letters of meer, zodat de
    fragmentdetectie (``FRAGMENT_MIN_LEN``) een gedeeltelijk lek nog ziet.
    """
    return value.split(" ")[0]


def mangle_lowercase(value: str, rng: random.Random) -> str:
    """Alles klein, zoals iemand die snel in een chatvenster typt.

    Meetaanleiding: spaCy leunt op hoofdletters en zinsbouw, dus
    ``jan jansen`` is precies de vorm waarop de ``ner``-laag zakt
    (annotatielaag-en-rag-keten.md §1). Geen rng nodig; de signatuur volgt
    het Mangler-contract.
    """
    return value.lower()


def mangle_initialen_kapitalen(value: str, rng: random.Random) -> str:
    """Briefhoofdvorm: ``Anna de Wildeboer`` -> ``AJ DE WILDEBOER``.

    Meetaanleiding: een briefhoofd van de vorm ``Mevrouw <INITIALEN>
    <ACHTERNAAM>, Huisarts`` (``docs/samengestelde-namen-ontwerp.md`` §2.4).
    Initialen zónder punten herkent ``initials_rescan`` niet, en de
    kapitalen maakt ``caps_rescan`` tot ``ORG``. Eén tot drie initialen.
    """
    parts = value.split(" ")
    if len(parts) < 2:
        return value.upper()
    extra = "".join(rng.choice("ABCDEFGHJKLMNPRSTW") for _ in range(rng.randint(0, 2)))
    return f"{parts[0][0].upper()}{extra} {' '.join(parts[1:]).upper()}"


def mangle_zonder_tussenvoegsel(value: str, rng: random.Random) -> str:
    """Alleen voornaam en laatste achternaamwoord: ``Anna de Wildeboer`` ->
    ``Anna Wildeboer``. De eenvoudigste naamvorm; in logfmt ging zelfs die mis
    (``samengestelde-namen-ontwerp.md`` §2.1)."""
    parts = value.split(" ")
    return f"{parts[0]} {parts[-1]}" if len(parts) > 1 else value


def mangle_phone_intl(value: str, rng: random.Random) -> str:
    rest = value[2:]  # strip leading 06
    return f"+31 6 {rest[:4]} {rest[4:]}"


def mangle_urlencode(value: str, rng: random.Random) -> str:
    return urllib.parse.quote(value)


# ----------------------------------------------------------------- rendering


EXPECT_GONE = "weg"
EXPECT_SURVIVES = "blijft"
EXPECT_REDUCED = "gereduceerd"
EXPECTATIONS = frozenset({EXPECT_GONE, EXPECT_SURVIVES, EXPECT_REDUCED})
"""Wat er met een geïnjecteerde waarde hoort te gebeuren.

Tot v4 was er maar één antwoord: weg. Shadowlab mat daarmee uitsluitend wat er
te véél doorheen komt. Voor de RAG-keten is wat er te veel wéggaat dezelfde
soort regressie (``datum-operator-ontwerp.md`` §5), en de datumoperator voegt
een derde uitkomst toe naast geredigeerd en gemist: gereduceerd.

``weg`` is de default en het enige dat in recall meetelt. De andere twee
worden apart geteld, want ze beantwoorden een andere vraag en zouden de
recallreeks anders stilletjes vervuilen.
"""

_JAAR = re.compile(r"\b(\d{4})\b")


@dataclass(frozen=True)
class FieldSpec:
    type: str
    mangler: Mangler | None = None
    role: str | None = None
    expect: str = EXPECT_GONE
    """``weg`` (default), ``blijft`` of ``gereduceerd``; zie ``EXPECTATIONS``."""
    """Ground truth voor de rolclassificatie (docs/decide-ontwerp.md §14.1,
    stap 4). Alleen gezet waar de omringende tekst de rol ondubbelzinnig
    maakt — een gegokte rol in de ground truth is erger dan geen rol.
    """


@dataclass(frozen=True)
class Template:
    id: str
    difficulty: str  # plain | embedded | mangled | rommel
    body: str  # string.Template syntax: ${placeholder}
    fields: dict[str, FieldSpec]
    literals: dict[str, tuple[str, ...]] = field(default_factory=dict)
    """Placeholders die uit een vaste lijst worden gevuld en géén injectie zijn.

    Bedoeld voor de context waar de vorm om draait, niet voor de waarde. Het
    relatiewoord in "mijn man «Piet»" is zoiets: het patroon is
    bezittelijk-voornaamwoord + relatie- of rolwoord + naam met hoofdletter, en
    één vaste formulering zou maar één derde van dat patroon meten.

    Waarom geen veld met een generator: alles in ``fields`` wordt een
    ``Injection`` en gaat dus de recall in. Een relatiewoord is geen
    persoonsgegeven en hoort niet geredigeerd te worden; het als injectie
    opvoeren zou de recall omlaag trekken voor iets wat juist moet blijven
    staan.

    Waarom niet gewoon extra sjablonen: de runner kiest uniform uit de lijst,
    dus elk sjabloon erbij verdunt de trekking van alle andere
    (``datum-operator-ontwerp.md`` §5, open punt).
    """


@dataclass(frozen=True)
class Injection:
    type: str
    canonical: str
    surface: str
    start: int
    role: str | None = None
    expect: str = EXPECT_GONE
    expect_rest: str | None = None
    """Wat er bij ``gereduceerd`` van de waarde moet overblijven: het jaartal.

    Hier afgeleid en niet in de analyse, zodat maar één plek weet hoe een
    datum eruitziet. Een tweede afleiding verderop in de keten zou stil uit de
    pas kunnen lopen met de notatie die hier gegenereerd wordt.
    """


@dataclass(frozen=True)
class RenderedCanary:
    template_id: str
    difficulty: str
    text: str
    injections: list[Injection]


def render(template: Template, rng: random.Random) -> RenderedCanary:
    values: dict[str, CanaryValue] = {}
    surfaces: dict[str, str] = {}
    for placeholder, spec in template.fields.items():
        value = GENERATORS[spec.type](rng)
        values[placeholder] = value
        surfaces[placeholder] = (
            spec.mangler(value.canonical, rng) if spec.mangler else value.canonical
        )

    # Literals eerst in de substitutie-tabel: ze horen bij de context, niet bij
    # de ground truth, en verschijnen dus nergens als Injection.
    substitutions: dict[str, str] = dict(surfaces)
    for placeholder, keuzes in template.literals.items():
        substitutions[placeholder] = rng.choice(keuzes)

    text = StrTemplate(template.body).substitute(substitutions)

    injections: list[Injection] = []
    cursor: dict[str, int] = {}  # per-surface scan position, for repeated values
    for placeholder, spec in template.fields.items():
        surface = surfaces[placeholder]
        start = text.find(surface, cursor.get(surface, 0))
        if start < 0:  # pragma: no cover — template/mangler bug, fail loudly
            raise ValueError(f"surface not found in rendered text: {template.id}/{placeholder}")
        cursor[surface] = start + len(surface)
        expect_rest = None
        if spec.expect == EXPECT_REDUCED:
            jaar = _JAAR.search(surface)
            if jaar is None:  # pragma: no cover — sjabloonfout, luid falen
                raise ValueError(
                    f"{template.id}/{placeholder} verwacht reductie maar de waarde "
                    f"draagt geen jaartal; dan is 'gereduceerd' niet te meten"
                )
            expect_rest = jaar.group(1)
        injections.append(
            Injection(
                type=spec.type,
                canonical=values[placeholder].canonical,
                surface=surface,
                start=start,
                role=spec.role,
                expect=spec.expect,
                expect_rest=expect_rest,
            )
        )
    return RenderedCanary(
        template_id=template.id,
        difficulty=template.difficulty,
        text=text,
        injections=injections,
    )


# ----------------------------------------------------------------- templates

TEMPLATE_SET_VERSION = 7
"""Generatie van de sjabloonset. Ophogen zodra ``TEMPLATES`` verandert.

Waarom dit een nummer is en geen opmerking in een document: de canary-runner
kiest zijn sjabloon met ``rng.choice(TEMPLATES)``, dus zodra de lijst groeit
verandert élke trekking uit dezelfde seed — niet alleen welk sjabloon, maar de
hele stroom erna. De zondagrun draait bewust met ``--seed 42`` zodat die
trendlijn recognizer-wijzigingen meet en niet steekproeftoeval; die eigenschap
breekt op het moment dat deze lijst verandert.

* **v1** — tot 18-08-2026. Veertien sjablonen.
* **v2** — vanaf 18-08-2026. Vijf sjablonen erbij, afgeleid uit de eerste
  reviewronde. Die
  raken een blinde vlek die v1 niet injecteerde, dus de strikte recall zákt
  hier — dat is de meting die werkt, geen regressie in de redactor.
* **v3** — vanaf 20-08-2026. Vier sjablonen erbij voor type-balans richting de
  go/no-go-meting: POLIS zat in v2 in één sjabloon en
  NL_IBAN in twee, te dun voor een eigen betrouwbaarheidsinterval. Nu staat elk
  in-scope type in ≥3 sjablonen, met extra druk op embedded PERSON — de vorm
  waarop een naam tussen tokens lekte. Een verschuiving in recall
  vanaf hier is nieuwe/andere dekking, geen regressie; lees hem naast de
  ``template_set``-breuk in ``trend.jsonl``.

* **v4** — vanaf 21-09-2026. Zes ``rommel``-sjablonen erbij: kleine letters,
  spreektaal, ontbrekende interpunctie. Ze doen twee dingen tegelijk. Ze meten
  de recall op de invoervorm waar de ``ner``-laag structureel zakt — de
  aanleiding voor de annotatielaag — en ze zijn de eerste canary's die een
  **rol** als ground truth dragen, voor de kalibratie van ``pii.rol.v1``
  (docs/decide-ontwerp.md §14.1, stap 4). Recall vanaf hier is niet te
  vergelijken met v3: de nieuwe groep is bewust moeilijker.

* **v5** — vanaf 22-09-2026. Drie sjablonen erbij, en de eerste die niet
  allemaal hetzelfde vragen. ``rommel_relatiewoord_voornaam`` injecteert een
  losse voornaam achter een relatiewoord: de vorm van de helft van de
  bevestigde lekken uit een reviewronde, die tot nu toe in geen enkel sjabloon zat. Hij
  telt gewoon in de recall mee, en hij hóórt in het begin te missen — dat is
  het nulpunt waartegen de relatiewoord-regel (stap 4) straks gelezen wordt.
  ``plain_tijdlijn_bruikbaarheid`` en ``plain_datum_reductie`` dragen een
  andere verwachting dan "weg" (``EXPECTATIONS``) en vallen daarom buiten
  elke recallteller. Recall vanaf hier is niet met v4 te vergelijken: de
  trekking verschuift en de nieuwe recall-canary is bewust moeilijk.

* **v6** — vanaf 03-12-2026. Eén sjabloon erbij:
  ``embedded_labelregel_verificatie``, een naam achter een label aan het begin
  van een regel (``Verificatie door:``) met medische regels eronder. De vorm
  van een productielek (``docs/labelregel-namen-ontwerp.md``).
  ``embedded_naam_achter_kopregel`` dekte dat niet: daar staat de naam midden
  in een zin achter ``Vraag 2:``. Het sjabloon gaat tegelijk uit met de
  labelherscan, dus er is geen nulmeting: de reeks vanaf hier meet de stand
  mét herscan. Een tweede veld, de medische regel onder de naam, draagt
  ``expect=blijft`` en meet de over-redactie over de regelgrens; die telt in
  het blok Bruikbaarheid, niet in de recall
  (``docs/regelgrens-overredactie-ontwerp.md`` §5). Verder verschuift de
  trekking uit seed 42 weer, zoals bij elke ophoging.
* **v7** — vanaf de uitrol van de veld- en aanspreekvormherscan
  (``docs/samengestelde-namen-ontwerp.md`` §6). Twee sjablonen erbij:
  ``embedded_briefhoofd_huisarts``, een briefhoofd
  (``Mevrouw <INITIALEN> <ACHTERNAAM>, Huisarts`` en ``Voor:
  <naam>``), en ``embedded_logfmt_naam``, een eenvoudige naam als logfmt-waarde.
  Geen van die vormen zat in een sjabloon, dus de productiegevallen werden niet
  gemeten. Ook deze gaan tegelijk uit met de passes die ze dekken: geen
  nulmeting. De trekking uit seed 42 verschuift weer.

Het nummer reist mee in het manifest en komt via de samenvatting in
``trend.jsonl`` terecht, zodat een reeks zijn eigen breuk draagt in plaats van
dat iemand het in een runbook moet terugvinden.
"""

TEMPLATES: list[Template] = [
    # -- plain -------------------------------------------------------------
    Template(
        id="plain_intake",
        difficulty="plain",
        body="Intake afgerond voor cliënt ${person} (BSN ${bsn}). Dossier aangemaakt.",
        fields={"person": FieldSpec("PERSON"), "bsn": FieldSpec("NL_BSN")},
    ),
    Template(
        id="plain_aanmelding",
        difficulty="plain",
        body="Nieuwe aanmelding van ${person}, telefonisch bereikbaar op ${phone}.",
        fields={"person": FieldSpec("PERSON"), "phone": FieldSpec("NL_PHONE")},
    ),
    Template(
        id="plain_declaratie",
        difficulty="plain",
        body="Declaratie goedgekeurd; uitbetaling aan ${person} op rekening ${iban}.",
        fields={"person": FieldSpec("PERSON"), "iban": FieldSpec("NL_IBAN")},
    ),
    Template(
        id="plain_contact",
        difficulty="plain",
        body="Cliënt verzoekt correspondentie via ${email} inzake polis ${polis}.",
        fields={"email": FieldSpec("EMAIL_ADDRESS"), "polis": FieldSpec("POLIS")},
    ),
    Template(
        id="plain_huisbezoek",
        difficulty="plain",
        body="Huisbezoek gepland bij ${person}, ${address}.",
        fields={"person": FieldSpec("PERSON"), "address": FieldSpec("ADDRESS")},
    ),
    # -- embedded ----------------------------------------------------------
    Template(
        id="embedded_json",
        difficulty="embedded",
        body=(
            '{"event": "intake.created", "client": "${person}", '
            '"bsn": "${bsn}", "phone": "${phone}"}'
        ),
        fields={
            "person": FieldSpec("PERSON"),
            "bsn": FieldSpec("NL_BSN"),
            "phone": FieldSpec("NL_PHONE"),
        },
    ),
    Template(
        id="embedded_stacktrace",
        difficulty="embedded",
        body=(
            "Traceback (most recent call last):\n"
            '  File "intake.py", line 88, in validate\n'
            "    raise ValueError(f\"kan dossier niet verwerken\")\n"
            "ValueError: kan dossier niet verwerken: bsn=${bsn} client=${person}"
        ),
        fields={"bsn": FieldSpec("NL_BSN"), "person": FieldSpec("PERSON")},
    ),
    Template(
        id="embedded_url",
        difficulty="embedded",
        body="GET /api/clients/search?name=${person}&email=${email} 200 34ms",
        fields={
            "person": FieldSpec("PERSON", mangler=mangle_urlencode),
            "email": FieldSpec("EMAIL_ADDRESS", mangler=mangle_urlencode),
        },
    ),
    Template(
        id="embedded_kv",
        difficulty="embedded",
        body='level=warning msg="adres wijkt af van basisregistratie" client_addr="${address}"',
        fields={"address": FieldSpec("ADDRESS")},
    ),
    # -- mangled -----------------------------------------------------------
    Template(
        id="mangled_bsn_grouped",
        difficulty="mangled",
        body="Verificatie mislukt voor burgerservicenummer ${bsn}, handmatige controle nodig.",
        fields={"bsn": FieldSpec("NL_BSN", mangler=mangle_bsn_grouped)},
    ),
    Template(
        id="mangled_name_linebreak",
        difficulty="mangled",
        body="Notitie: contact gehad met de bewindvoerder van ${person} over de betalingsregeling.",
        fields={"person": FieldSpec("PERSON", mangler=mangle_linebreak)},
    ),
    Template(
        id="mangled_name_typo",
        difficulty="mangled",
        body="Terugbelverzoek: mevrouw ${person} belt over de eigen bijdrage.",
        fields={"person": FieldSpec("PERSON", mangler=mangle_typo)},
    ),
    Template(
        id="mangled_name_initialen_briefhoofd",
        difficulty="mangled",
        body=(
            "Betreft: ${person}, geb. 14-03-1968\n"
            "Pagina 1 / 2\n"
            "Onderwerp: uitslag aanvullend onderzoek"
        ),
        fields={"person": FieldSpec("PERSON", mangler=mangle_initials)},
    ),
    Template(
        id="mangled_phone_intl",
        difficulty="mangled",
        body="Noodcontact gewijzigd naar ${phone} (partner van cliënt).",
        fields={"phone": FieldSpec("NL_PHONE", mangler=mangle_phone_intl)},
    ),
    # -- uit beoordeelde productielekken ------------------------------------
    # Deze vijf komen niet uit fantasie maar uit de eerste reviewronde: 160
    # beoordeelde vondsten, waarvan 9 bevestigde lekken binnen redactie-scope.
    # Acht van die negen werden alleen door GLiNER/Ollama gezien, presidio zag
    # er één — en bijna allemaal stonden ze pál naast waarden die de redactor
    # wél had weggehaald. Dat is de blinde vlek die geen enkel bestaand
    # sjabloon injecteerde: een naam tussen tokens, of achter een kopregel.
    #
    # Cliënttekst reist hier niet mee. Alleen de vorm is overgenomen; alle
    # waarden zijn synthetisch (zie learnings §3.3 — een productiebevinding
    # wordt een gegate marker, nooit een kopie).
    Template(
        id="embedded_naam_tussen_redacties",
        difficulty="embedded",
        body=(
            "Vergoeding aangevraagd voor ${bsn} en van mijn man ${person} "
            "${phone}. Graag terugkoppeling."
        ),
        fields={
            "bsn": FieldSpec("NL_BSN"),
            "person": FieldSpec("PERSON"),
            "phone": FieldSpec("NL_PHONE"),
        },
    ),
    Template(
        id="embedded_naam_achter_kopregel",
        difficulty="embedded",
        body=(
            "Vraag 2: ${person}, kunnen jullie ${bsn} adviseren over de "
            "vervolgstappen?"
        ),
        fields={"person": FieldSpec("PERSON"), "bsn": FieldSpec("NL_BSN")},
    ),
    Template(
        id="embedded_naam_met_waarde_tussen_haakjes",
        difficulty="embedded",
        body="Dossier heropend — ${person} (${bsn}). Ik vind in het systeem niets terug.",
        fields={"person": FieldSpec("PERSON"), "bsn": FieldSpec("NL_BSN")},
    ),
    Template(
        id="mangled_initialen_met_geboortedatum",
        difficulty="mangled",
        body=(
            "Neurologische problematiek. Patiënt: ${person}, geb. ${bsn}\n"
            "Verwijzer bekend bij de praktijk."
        ),
        fields={
            "person": FieldSpec("PERSON", mangler=mangle_initials),
            "bsn": FieldSpec("NL_BSN"),
        },
    ),
    Template(
        id="embedded_adres_in_veldenrij",
        difficulty="embedded",
        body="${bsn} ${phone} ${address}, ${iban} ${email}",
        fields={
            "bsn": FieldSpec("NL_BSN"),
            "phone": FieldSpec("NL_PHONE"),
            "address": FieldSpec("ADDRESS"),
            "iban": FieldSpec("NL_IBAN"),
            "email": FieldSpec("EMAIL_ADDRESS"),
        },
    ),
    # -- balans-uitbreiding, template-set v3 (20-08-2026) -------------------
    # Doel: elk in-scope type in >=3 sjablonen (POLIS stond op 1, NL_IBAN op 2)
    # en meer embedded-PERSON-druk (een eerdere misser zat op een naam tussen
    # tokens). Alle waarden synthetisch; geen cliënttekst reist mee.
    Template(
        id="plain_polis_iban",
        difficulty="plain",
        body="Polis ${polis} overgezet; premie wordt voortaan geïncasseerd van ${iban}.",
        fields={"polis": FieldSpec("POLIS"), "iban": FieldSpec("NL_IBAN")},
    ),
    Template(
        id="embedded_polis_json",
        difficulty="embedded",
        body=(
            '{"event": "polis.gekoppeld", "client": "${person}", '
            '"polis": "${polis}", "email": "${email}"}'
        ),
        fields={
            "person": FieldSpec("PERSON"),
            "polis": FieldSpec("POLIS"),
            "email": FieldSpec("EMAIL_ADDRESS"),
        },
    ),
    Template(
        id="embedded_iban_kv",
        difficulty="embedded",
        body='level=info msg="uitbetaling gepland" client="${person}" iban="${iban}"',
        fields={"person": FieldSpec("PERSON"), "iban": FieldSpec("NL_IBAN")},
    ),
    Template(
        id="embedded_naam_in_notitieveld",
        difficulty="embedded",
        body='{"note": "teruggebeld met ${person}, stuurt polis ${polis} na", "author": "sys"}',
        fields={"person": FieldSpec("PERSON"), "polis": FieldSpec("POLIS")},
    ),
    # -- rommel ------------------------------------------------------------
    # Vrije gebruikersinvoer, en de enige groep met een rol als ground truth.
    # De rol moet uit de omringende tekst volgen, niet uit de sjabloonnaam:
    # wie hem er niet zelf uit kan lezen, kan er ook geen model op ijken.
    Template(
        id="rommel_client_en_wederpartij",
        difficulty="rommel",
        body="mn client ${client} klaagt over z'n buurman ${wederpartij}, er is nooit iets geregeld",
        fields={
            "client": FieldSpec("PERSON", mangle_lowercase, role="CLIENT"),
            "wederpartij": FieldSpec("PERSON", mangle_lowercase, role="WEDERPARTIJ"),
        },
    ),
    Template(
        id="rommel_gemachtigde",
        difficulty="rommel",
        body="namens ${client} treedt advocaat ${gemachtigde} op, graag alle post naar hem",
        fields={
            "client": FieldSpec("PERSON", mangle_lowercase, role="CLIENT"),
            "gemachtigde": FieldSpec("PERSON", mangle_typo, role="GEMACHTIGDE"),
        },
    ),
    Template(
        id="rommel_getuige",
        difficulty="rommel",
        body="${getuige} heeft het ongeluk zien gebeuren en wil verklaren voor ${client}",
        fields={
            "getuige": FieldSpec("PERSON", mangle_lowercase, role="GETUIGE"),
            "client": FieldSpec("PERSON", mangle_lowercase, role="CLIENT"),
        },
    ),
    Template(
        id="rommel_derde",
        difficulty="rommel",
        body="${derde} van de gemeente belde over het dossier van ${client}, niks mee gedaan",
        fields={
            "derde": FieldSpec("PERSON", mangle_lowercase, role="DERDE"),
            "client": FieldSpec("PERSON", mangle_lowercase, role="CLIENT"),
        },
    ),
    Template(
        id="rommel_geen_interpunctie",
        difficulty="rommel",
        body=(
            "client ${client} zegt dat ${wederpartij} niks heeft gedaan en dat het al "
            "maanden duurt geen reactie meer gehad"
        ),
        fields={
            "client": FieldSpec("PERSON", mangle_lowercase, role="CLIENT"),
            "wederpartij": FieldSpec("PERSON", mangle_lowercase, role="WEDERPARTIJ"),
        },
    ),
    Template(
        id="rommel_zonder_context",
        difficulty="rommel",
        body="notitie: ${person} gebeld, verder niks vastgelegd",
        fields={"person": FieldSpec("PERSON", mangle_lowercase, role="GEEN")},
    ),
    # -- v5: relatiewoord, bruikbaarheid, reductie -------------------------
    Template(
        id="rommel_relatiewoord_voornaam",
        difficulty="rommel",
        body=(
            "belde vanochtend op over de afspraak van volgende week, ${relatie} "
            "${person} kan er dan niet bij zijn en vraagt of het later kan"
        ),
        fields={"person": FieldSpec("PERSON", mangle_voornaam, role="DERDE")},
        literals={"relatie": RELATIEWOORDEN},
    ),
    Template(
        id="plain_tijdlijn_bruikbaarheid",
        difficulty="plain",
        body=(
            "Cliënt beschrijft het verloop: in ${jaar_1} begonnen de eerste klachten, "
            "in ${jaar_2} kwam de vermoeidheid erbij en sinds ${jaar_3} is werken niet "
            "meer vol te houden. Verwijzing besproken met ${person}."
        ),
        fields={
            # Drie losse jaartallen, elk over een eigen zin verspreid: wat de
            # keten nodig heeft is de vólgorde en de afstand ertussen, en die
            # bestaan alleen als ze los in de tekst staan. Elk jaartal is een
            # eigen meting, zodat zichtbaar is wélk jaar sneuvelt.
            "jaar_1": FieldSpec("DATE_YEAR_EARLY", expect=EXPECT_SURVIVES),
            "jaar_2": FieldSpec("DATE_YEAR_MID", expect=EXPECT_SURVIVES),
            "jaar_3": FieldSpec("DATE_YEAR_LATE", expect=EXPECT_SURVIVES),
            "person": FieldSpec("PERSON"),
        },
    ),
    Template(
        id="plain_datum_reductie",
        difficulty="plain",
        body="Eerste consult op ${datum} besproken met ${person}; polis ${polis}.",
        fields={
            "datum": FieldSpec("DATE_FULL", expect=EXPECT_REDUCED),
            "person": FieldSpec("PERSON"),
            "polis": FieldSpec("POLIS"),
        },
    ),
    # -- v6: naam achter een labelregel ------------------------------------
    Template(
        id="embedded_labelregel_verificatie",
        difficulty="embedded",
        body=(
            "Bijlage: bekende zorginformatiebouwstenen\n"
            "Reanimatie ja\n"
            "${label}: ${titel}${person}\n"
            "${zorgregel}\n"
            "Opname op intensive care nee"
        ),
        fields={
            "person": FieldSpec("PERSON"),
            # Geen persoonsgegeven: moet blijven staan. Meet de over-redactie
            # over de regelgrens (regelgrens-overredactie-ontwerp.md §5) en telt
            # daarom niet in de recall maar in het blok Bruikbaarheid.
            "zorgregel": FieldSpec("ZORGREGEL", expect=EXPECT_SURVIVES),
        },
        literals={
            # De drie labels die in het ontwerp §2 gemeten zijn.
            "label": ("Verificatie door", "Uitgevoerd door", "Behandelaar"),
            # Met ``mw.`` bleef het gat bestaan; met ``dr.`` vindt spaCy de naam
            # wel, maar loopt de span door in de volgende regel (ontwerp §6).
            # Die over-redactie meet dit sjabloon niet: alleen de naam is een
            # injectie.
            "titel": ("", "", "mw. ", "dr. "),
        },
    ),
    # -- v7: briefhoofd en logfmt (samengestelde-namen-ontwerp.md §6) --------
    Template(
        id="embedded_briefhoofd_huisarts",
        difficulty="embedded",
        body=(
            "Mevrouw ${huisarts}, Huisarts\n"
            "Voor: ${person}  ${address}\n"
            "Betreft: uitslag aanvullend onderzoek"
        ),
        fields={
            "huisarts": FieldSpec("PERSON", mangler=mangle_initialen_kapitalen),
            "person": FieldSpec("PERSON"),
            "address": FieldSpec("ADDRESS"),
        },
    ),
    Template(
        id="embedded_logfmt_naam",
        difficulty="embedded",
        body='level=info msg="afspraak bevestigd" naam="${person}" polis="${polis}"',
        fields={
            "person": FieldSpec("PERSON", mangler=mangle_zonder_tussenvoegsel),
            "polis": FieldSpec("POLIS"),
        },
    ),
]

TEMPLATES_BY_ID = {t.id: t for t in TEMPLATES}
