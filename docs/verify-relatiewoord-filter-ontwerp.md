# Relatiewoorden in `/v1/verify`: een smal filter op de GLiNER-poort

> **Gebouwd op 18-12-2026, schakelaar standaard uit.** Code in `app/relation_filter.py`,
> aangeroepen vanuit `/v1/verify` (`app/main.py`) en `shadowlab/analyze/layer_gliner.py`
> (alleen markeren). Guardtests in `tests/test_verify_relatiewoord_filter.py` en
> `tests/shadowlab/test_layer_gliner.py`. Nog niet gedaan: openstaand punt 1 (gate-meting).
> Dat is de voorwaarde om de schakelaar in productie aan te zetten. De metingen in §3 gaan
> over één bewaartermijn (dertig dagen).

## 1. Het probleem

GLiNER is de onafhankelijke poort vóór LLM-triage (`/v1/verify`). Een vermoeden (`suspicion`) maakt
de tekst `suspect`; die gaat dan niet naar het LLM maar naar de menselijke route. Een vals alarm
maskeert dus niets extra, maar kost doorvoer: elke onterecht verdachte tekst is handwerk.

GLiNER slaat in échte cliënttekst aan op een bezittelijk voornaamwoord plus relatiewoord:
"mijn man", "Mijn moeder", "onze zoon". Dat wijst
zonder naam niemand aan, dus voor de redactor is het een vals alarm. Dat iemand een man of zoon heeft
blijft wel een gegeven over de cliënt; dat haalt geen enkele laag hier weg.

`GLINER_DENYLIST` in `app/recognizers/nl_gliner.py` bevat `man`, `moeder`, `zoon` al,
maar `filter_denylist_results` vergelijkt de **hele** span exact. Een kale `man` valt
weg, `mijn man` niet. Daar zit het gat.

## 2. Waarom dit een eigen ontwerp vraagt

Het filter laat vermoedens vallen in de poort zelf. Dat is onderdrukking, en `CLAUDE.md`
noemt de voorwaarden voor een uitzondering op "lagen zijn additief": een eigen meting,
een begrenzing en een test dat er niets extra lekt. §3 is de meting, §4 de begrenzing,
§5 de tests.

Er is een precedent dat laat zien waar het misgaat. Het ruisfilter `fp_reason`
(`scripts/shadowlab_inspect_misses.py`) heeft de categorie "familie-/relatiewoord", en
`UNSAFE_FILTER_CATEGORIES` in `shadowlab/review.py` houdt die bewust buiten
`review --filter`: in de eerste reviewronde verborg hij een echt lek.
`RX_RELATIE` gebruikt `search` op de hele gedetecteerde tekst, dus een span
"mijn moeder <naam>" verdwijnt zodra het relatiewoord erin voorkomt. Dit ontwerp keert
die vraag om: niet "staat er een relatiewoord in?", maar "bestaat de span uit níets
anders dan een relatiewoord met lidwoord of voornaamwoord?".

## 3. Meting

Bron: `findings-*.jsonl`, laag `gliner`, vondsten zonder `kind`. De span-tekst is uit de
snippet gehaald met dezelfde rekensom als `_detected_hit` in `review.py`. Kandidaatregel:
§4, regels R2 en R3.

**Productiestroom.** De losse combinatie van voornaamwoord en relatiewoord ("mijn man", "mijn
moeder", "onze zoon") was de grootste groep valse PERSON-vermoedens. Onder R3 vallen ze in die
steekproef allemaal weg. De oude regel (`RX_RELATIE`) en de kandidaatregel raken precies dezelfde
spans; het verschil zit alleen in wat ze doen met een naam in dezelfde span (§5). Het aantal was te
klein voor een schatting, dus deze meting geeft alleen een richting.

**Canarystroom**, ter controle op wat er níet mag gebeuren:

- 0 canary-vondsten (`canary: true`, alle lagen) bevatten een relatiewoord. Als GLiNER de
  naam ziet, spant hij de naam en niet "mijn man <naam>".
- 12 relatiewoord-spans in sjabloontekst; geen enkele staat direct (≤ 3 tekens) vóór een
  canary-span. In het venster liep `rommel_relatiewoord_voornaam` 62 keer zonder dat het
  geval "GLiNER spant het relatiewoord en mist de naam erachter" voorkwam.

**Beperking van deze meting.** De lagen beoordelen *geredigeerde* tekst. Een canary-naam
is dus normaal al gemaskeerd, en het gevaarlijke geval (relatiewoord geflagd, naam erachter
gemist, de tekst wordt `clean`) kan hier alleen bij een redactor-misser optreden. Dat
geval is nog niet waargenomen. Openstaand punt 1 meet het rechtstreeks.

## 4. Contract en begrenzing

Een vermoeden uit `scan_text` vervalt alleen als **alle** regels gelden:

- **R1 — type.** `type == "PERSON"`. Andere typen gaan nooit door dit filter.
- **R2 — de span is alleen relatiewoord.** De woorden in de span (letters, apostrof
  toegestaan; casefold) zijn precies een van deze twee vormen:
  - `[voornaamwoord of lidwoord] <relatiewoord>`, met hooguit één woord vooraf uit
    `{mijn, m'n, onze, zijn, z'n, haar, de, een, uw, jouw, hun}`;
  - `<relatiewoord> van {mij, ons, hem, haar}`.

  Geen bijvoeglijk naamwoord ertussen ("mijn lieve vrouw" blijft), geen cijfers en geen
  `#` (een span die een masker raakt blijft staan).
- **R3 — buurtoets.** Het vermoeden vervalt alleen als ná de span (spaties en een komma
  overgeslagen) een van deze dingen staat: het einde van de tekst of de regel, een leesteken
  of haakje, een cijfer, of een woord dat (a) geen voornaam is volgens
  `app.voornamen.is_voornaam`, (b) geen hoofdletter heeft (behalve aan het begin van een
  zin) en (c) in kleine letters gangbaar is volgens `is_gangbaar_woord`, met de
  `STOP_FACTOR` van `app/lower_rescan.py` ("heeft", "is", "die"). In alle andere gevallen
  blijft het vermoeden staan. Dit dekt het geval waarin GLiNER het relatiewoord flagt en de
  naam ernaast mist: dan is het toevallige vermoeden het enige dat de tekst tegenhoudt.
  De rommelvorm "mijn man piet" moet dus blijven, ook als "piet" niet in de voornamenlijst
  staat. Daarom is de toets "is het volgende woord aantoonbaar gewoon?", en niet "is het
  aantoonbaar een naam?".
  Is de voornamenlijst leeg of is de spaCy-vocab niet beschikbaar, dan vervalt er niets.
  Zonder die twee kan de buurtoets niet gedaan worden, en de poort moet dan terugvallen op
  méér vermoedens, niet minder.
- **R4 — lexicon.** De relatiewoorden zijn de familietermen die al in `GLINER_DENYLIST`
  staan (`man, vrouw, partner, moeder, vader, zoon, dochter, zus, broer, kind, kinderen`).
  Een nieuw woord komt eerst in de denylist, met reden, en pas daarna hier. Het lexicon
  wordt dus niet stilletjes breder dan de bestaande afspraak.
- **R5 — schakelaar.** `PII_VERIFY_RELATION_FILTER_ENABLED`, met resolver
  `verify_relation_filter_enabled()` en `DEFAULT_VERIFY_RELATION_FILTER_ENABLED = False`.
  Uit betekent: exact het huidige gedrag.
- **R6 — niet stil.** `VerifyResponse` krijgt het veld `filtered: int` (additief, default
  0), en de logregel `verify request_id=… filtered=n`. Een poort die vermoedens laat
  vallen zonder dat te tellen, is de stille fout uit `CLAUDE.md`.
- **R7 — het meetinstrument filtert niet.** De shadowlab-laag `layer_gliner` laat niets
  vallen. Hij markeert zo'n vondst met `relation_only: true`, net als `masked`. Zo blijft
  zichtbaar wat het filter in productie zou weggooien, en blijft het telbaar in het dashboard.

De logica staat als pure functies in `app/relation_filter.py` (`is_relation_only`,
`neighbour_is_plain`, `is_relation_suspicion`, `filter_relation_suspicions`). Het is een eigen
module, zodat `nl_gliner` geen spaCy-vocab hoeft te kennen. `/v1/verify` en `layer_gliner`
gebruiken dezelfde functie; de ene laat vallen, de andere markeert. Zonder vocab laat
`/v1/verify` niets vallen en logt een waarschuwing; `layer_gliner` markeert dan niets.
Bekende grens van R3: een kleingeschreven naam die ook een gangbaar woord is ("wil",
"roos") telt als gewoon woord.

## 5. Tests, vóór de code

`tests/test_verify_relatiewoord_filter.py`, zonder model (pure functie, zoals de
bestaande denylist-tests):

- **valt weg:** "mijn man", "Mijn moeder", "onze zoon", "m'n vader", "de partner",
  "moeder van mij".
- **blijft staan, in de span:** "mijn moeder Annie", "mijn man piet" (kleine letter,
  `rommel`-vorm), "mijn lieve vrouw", "mijn man ###############", "zoon Jansen".
- **blijft staan, door de buurtoets:** "mijn man" gevolgd door " Piet", ", Piet",
  " annie" (staat in de voornamenlijst) en " piet" (staat er níet in; wordt gehouden omdat
  het geen aantoonbaar gangbaar woord is). Deze tests hebben de spaCy-vocab nodig. Die is
  een kernafhankelijkheid, dus ze zijn niet gated.
- **valt weg na een gewoon woord:** "mijn man heeft", "mijn vader is", "onze zoon." en
  "mijn moeder(64".
- **valt niet weg zonder hulpmiddelen:** een lege voornamenlijst of `vocab=None` laat
  elk vermoeden staan.
- **valt weg ondanks de buurtoets:** "Mijn man. Hij …" (hoofdletter aan zinsbegin).
- **type:** een `NL_BSN`- of `ADDRESS`-vermoeden met tekst "mijn man" blijft staan.
- **schakelaar uit:** de uitvoer is gelijk aan die van `filter_denylist_results` alleen.
- **telling:** `filtered` in de response is gelijk aan het aantal weggevallen vermoedens.
- **lexicon-guard:** de relatiewoorden zijn een deelverzameling van `GLINER_DENYLIST`.
- **regressie tegen het precedent:** elke span waarop `RX_RELATIE` matcht én die een woord
  buiten R2 bevat, blijft staan. Dat is precies het lek dat `UNSAFE_FILTER_CATEGORIES`
  ving.

Gated (`PII_GLINER_TESTS=1 -m gliner`): de recall op `gate-fixtures.jsonl` is met de
schakelaar aan gelijk aan die met de schakelaar uit. Dat is de toets "er lekt niets extra".

## 6. Wat dit niet oplost

- **Beroepen.** "arts" staat in de denylist, maar een samenstelling met spatie
  ("oog arts") of een beroep dat er niet in staat komt erdoor. Het hoort bij een denylist-uitbreiding, niet
  bij dit filter. Ook daar gaat de les van het precedent op: rol + naam moet blijven.
- **Voornaamwoorden buiten de denylist**, zoals "jullie". Dat is een denylist-regel, één
  woord, en kan los hiervan.
- **LOCATION-ruis** (lichaamsdelen, afdelingen, medicijnen) zit alleen in de
  shadowlab-laag en raakt de poort niet.
- **Wat GLiNER mist.** Dit filter maakt de poort strenger noch slimmer; het haalt alleen
  één soort vals alarm weg.

## 7. Openstaande punten

1. **Directe meting van het gevaarlijke geval.** Voeg gate-fixtures toe met een
   ongeredigeerde naam achter een relatiewoord (rommel- en nette vorm), en draai
   `shadowlab gate` met de schakelaar uit en aan. Pas als die recall gelijk blijft, gaat
   de schakelaar in productie aan.
2. **n is klein.** Na de uitrol met `R7` aan
   telt het dashboard hoeveel `relation_only`-vondsten er per week zijn, en hoeveel
   daarvan een mens alsnog als lek beoordeelt. Eén zo'n lek betekent terug naar dit document.
3. **Eén lexicon.** `_RELATIE` in `scripts/shadowlab_inspect_misses.py` is breder dan R4 (opa, oma,
   neef, schoon-…). Kies na de meting of die naar `app/` verhuizen of dat R4 de bron wordt.
4. **`UNSAFE_FILTER_CATEGORIES`.** Als R2 + R3 standhouden, kan het reviewfilter dezelfde
   functie gebruiken in plaats van `RX_RELATIE`, en mag "familie-/relatiewoord" terug in
   `review --filter`. Dat is een apart besluit, met eigen bewijs.
