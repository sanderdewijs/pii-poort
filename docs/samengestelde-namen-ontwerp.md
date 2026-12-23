# Samengestelde en kleingeschreven namen

Gebouwd op 05-12-2026 en daarna uitgerold: alle vier passes uit §4, de voornamenlijst uit §9
(`app/resources/voornamen.txt`, ververst met `scripts/voornamen_verversen.py`), guardtests in
`tests/test_samengestelde_namen.py` en sjabloonset v7 (§6). Waar de bouw afwijkt van het ontwerp
staat dat per paragraaf onder "Gebouwd". De diagnose in §2 is gemeten op 05-12-2026. Wie hieraan bouwt leest eerst [CLAUDE.md](../CLAUDE.md)
en [labelregel-namen-ontwerp.md](labelregel-namen-ontwerp.md), waarvan dit de voortzetting is.

## 1. Meetaanleiding

Shadowlab, canary-batch van 04-12-2026: 82 canaries, strikte recall 84,1%. Alle
13 ontsnappingen (8 gemist, 5 deels) zijn PERSON; elk ander type was 100% schoon. Van de 42
PERSON-canaries gingen er 29 schoon weg. De volledige keten liet niets door (`analysis_recall`
1,0): gliner en ollama vingen alle 13 achteraf. De eerste laag heeft dus een gat waar de
backstop het werk doet, en de backstop draait niet in het redactiepad.

Daarnaast, uit productie: in een briefhoofd bleven de achternaam van de geadresseerde huisarts en
losse initialen staan. `labelregel-namen-ontwerp.md` §6 liet dat als "aparte meting" open. Die
meting staat hier in §2.4.

## 2. Diagnose

Gereproduceerd met `analyze_text()` uit `app/` zoals die op 05-12-2026 staat, spaCy 3.7.5,
`nl_core_news_lg` 3.7.0, presidio-analyzer 2.2.357, gliner uit. De 13 canary-teksten zijn exact
herbouwd uit het canary-manifest en de sjablonen; alle 13 reproduceren
deterministisch. Er zijn drie mechanismen, niet één.

### 2.1 A — spaCy ziet de naam, maar niet als persoon (5)

| canary (sjabloon) | spaCy | gevolg |
|---|---|---|
| `R.T. in 't Molenkamp` (`mangled_initialen_met_geboortedatum`) | hele naam `WORK_OF_ART` | gemist |
| `Casper Kastermans-Slotemaker` (`embedded_polis_json`) | hele naam `WORK_OF_ART` | gemist |
| `Maarten op de Kraaijenbrink` (`plain_intake`) | alleen `Kraaijenbrink` `ORG` | gemist |
| `Esmee Zwiersen-Molenkamp` (`embedded_iban_kv`) | `Zwiersen-Molenkamp` `LANGUAGE` | gemist |
| `Anouk Zwiersen-Ravensbergen` (`embedded_iban_kv`) | `Zwiersen-Ravensbergen` `GPE` | achternaam als LOCATION weg, **voornaam lekt** |

Hetzelfde mechanisme als in de labelregel (`labelregel-namen-ontwerp.md` §2), nu buiten een
labelregel. Controleprobes, telkens één variabele veranderd:

- **Koppeltekenachternaam.** `cliënt Esmee Zwiersen (BSN …)` gaat heel weg;
  `cliënt Esmee Zwiersen-Molenkamp (BSN …)` geeft alleen `Zwiersen-Molenkamp` als PERSON en de
  **voornaam blijft staan**. Dit weerlegt de aanname in de docstring van `app/name_extend.py`
  ("Alleen naar rechts … geen enkel geval waar links iets ontbrak"): bij een koppelteken
  ontbreekt links de voornaam.
- **Voorzetsel-tussenvoegsel.** `cliënt Maarten de Kraaijenbrink` gaat heel weg;
  `cliënt Maarten op de Kraaijenbrink` wordt `ORG` op alleen de achternaam.
- **logfmt-waarde.** `client="Esmee de Vries"` levert níets op, ook met een eenvoudige naam. Dit is
  een gat in het formaat, los van de naamvorm. JSON (`"client": "Casper Kastermans"`) gaat met
  een eenvoudige naam wel goed, met een koppeltekennaam niet.

### 2.2 B — kleine letters, alleen de voornaam gevonden (4)

`marieke van den ottenhof` → `ottenhof` blijft; `sanne sterrenburg` → `sterrenburg`;
`koen op de ottenhof` → `op de ottenhof`; `thijs zwiersen` → `zwiersen`.

spaCy labelt de voornaam als PERSON. `name_extend` loopt daarna wel over de tussenvoegsels, maar
stopt op het eerste woord zonder hoofdletter (`NAME_WORD_RE`). Dat is precies zijn ontwerp: de
hoofdletter is het enige signaal dat hij zonder vocabulaire heeft.

### 2.3 C — kleine letters, niets gevonden (4)

`bastiaan op de molenkamp`, `femke ter sterrenburg`, `maarten ravensbergen`,
`rosanne kraaijenbrink-veenhuizen`. spaCy geeft geen enkele entiteit.

**Controle: met hoofdletters gaan alle acht (B en C) heel weg**, in dezelfde zinnen. Alleen de
voornaam kapitaliseren is niet genoeg: `Bastiaan op de molenkamp` laat `op de molenkamp` staan.
Hetzelfde patroon als `caps_rescan`, maar dan andersom: daar valt de herkenning weg zonder
kleine letters, hier zonder hoofdletters.

### 2.4 Productie: het briefhoofd

Op een synthetische nabouw van het briefhoofd, met verzonnen naam en initialen:

| regel | resultaat |
|---|---|
| `Mevrouw H.M.T. Veenhuizen, Huisarts` | weg (via `initials_rescan`) |
| `Mevrouw HMT Veenhuizen, Huisarts` | **lekt** |
| `Mevrouw HMT VEENHUIZEN, Huisarts` | **lekt** (`caps_rescan` maakt er `ORG` van) |
| `Mevrouw VEENHUIZEN, Huisarts` | **lekt** |
| `Voor: Veenhuizen  <adres>` | **lekt** |
| `Verificatie door: Ilse van Dam` | weg (via `label_rescan`) |

`label_rescan` dicht de naam achter `Verificatie door:`. De huisartsnaam achter `Voor:` en in de
aanhef lekt nog: initialen zonder punten worden door `initials_rescan` niet herkend, en `Voor:`
staat niet in `LABELS`. Losse initialen zijn sinds het besluit van 05-12 geen lek.

## 3. Waarom geen herlabeling van spaCy-labels

Hetzelfde argument als `labelregel-namen-ontwerp.md` §3: `WORK_OF_ART`, `ORG` en `LANGUAGE` naar
PERSON omzetten neemt ook de spans mee die doorlopen in wat er níet bij hoort, en het maakt elke
echte organisatie in een zin tot persoon. Alle passes hieronder zijn positioneel of draaien
dezelfde analyzer opnieuw over een kopie. Geen pass herlabelt.

## 4. Aanpak

Vier passes, elk additief, elk met een eigen `PII_…_ENABLED`-schakelaar (default aan, zoals
`name_extend`), elk met een recognizernaam in `_NER_RECOGNIZERS`. Een onbekende naam zou als
regexlaag van alle spaCy-spans winnen. Volgorde in `analyze_text()`: 4.4 en 4.2 vóór
`name_extend`, zodat hun vondsten nog verlengd worden; 4.3 binnen `label_rescan`;
`line_trim` blijft als laatste.

### 4.1 Linkse uitbreiding in `name_extend` (A: koppeltekenachternaam)

Een PERSON-span die met een koppeltekenwoord begint wordt naar links verlengd met hooguit één
woord, als dat woord:

1. direct links staat, alleen gescheiden door spaties (geen regeleinde, geen leesteken);
2. met een hoofdletter begint en niet in `NAME_STOPWORDS` of `CAPS_DENYLIST` staat;
3. in de voornamenlijst uit §4.4 staat.

Eis 3 is de rem: zonder die eis neemt de verlenging `Cliënt`, `Mevrouw` of een zinsopener mee.
Alleen bij een koppeltekenstart, want dat is het enige gemeten geval. De docstring van
`name_extend` wordt aangepast; de bewering "alleen naar rechts" klopt niet meer.

Dekt: `Esmee Zwiersen-Molenkamp` in lopende tekst. Niet: het `GPE`-geval (geen PERSON-span om
van uit te gaan); dat dekt 4.2.

Gebouwd zoals beschreven: `extend_left` in `app/name_extend.py`, schakelaar
`PII_NAME_EXTEND_LEFT_ENABLED`, recognizer `PersonSpanExtenderLeft`. Uitgehouden: 20 koppeltekennamen
in de intakezin, hooguit 1 gemist.

### 4.2 Veldherscan (`app/field_rescan.py`, A: gestructureerde context)

Positioneel, zoals `label_rescan`. Twee vormen, de waarde begrensd door de aanhalingstekens:

- JSON: `"<sleutel>": "<waarde>"`
- logfmt: `<sleutel>="<waarde>"`

met `<sleutel>` uit een gesloten lijst (`client`, `cliënt`, `klant`, `naam`, `name`, `patient`,
`patiënt`, `getuige`, `gemachtigde`, `wederpartij`, `contactpersoon`, `behandelaar`) en een
waarde die de naamvorm van `label_rescan.name_span` haalt. De waarde loopt nooit over het
afsluitende aanhalingsteken heen. Een gesloten lijst om dezelfde reden als in de labelregel: een
open patroon pakt ook `"author": "sys"`. Alle 51 json-artefact-voorstellen in de reviewwachtrij
komen uit het sjabloon `embedded_naam_in_notitieveld`, op een span van drie tekens aan het eind van
de JSON.

Dekt: `Casper Kastermans-Slotemaker`, `Esmee Zwiersen-Molenkamp`, `Anouk Zwiersen-Ravensbergen`,
en het formaatgat `client="Esmee de Vries"`.

Gebouwd: `PII_FIELD_RESCAN_ENABLED`, recognizer `FieldRescan`. Draait vóór `name_extend`; die stopt
op het afsluitende aanhalingsteken, dus de span blijft binnen de waarde.

### 4.3 Labelregel en aanspreekvorm (A, productie 2.4)

- `LABELS` krijgt `patiënt`, `cliënt` en `voor`. Bij `voor` geldt dezelfde naamvormeis als bij de
  andere labels. `Voor: 3 dagen` stopt op het cijfer, `Voor: Intensive care` op de
  specialismerem. Per `labelregel-namen-ontwerp.md` §8.1 is elk nieuw label een eigen meting
  (20 verzonnen namen per label, zoals in §2 daar).
- Aanspreekvorm + initialen zonder punten: `Mevrouw|Mw.|Dhr.|De heer` gevolgd door hooguit vier
  hoofdletters zonder punten en een naamwoord (ook in kapitalen) wordt positioneel PERSON over
  initialen en achternaam. De aanspreekvorm valt buiten de span. Positioneel en niet via een
  tweede spaCy-ronde, omdat `caps_rescan` op precies deze vorm `ORG` oplevert (2.4).

Dekt: `R.T. in 't Molenkamp` achter `Patiënt:`, en de vier open productieregels uit 2.4.

Gebouwd, met drie keuzes die hierboven niet stonden:

- **Label ook aan het begin van een zin.** In het sjabloon staat `… problematiek. Patiënt: <naam>`,
  niet aan het begin van een regel. `LABEL_LINE_RE` accepteert nu ook een label na `.`, `!` of `?`
  en witruimte. Midden in een zin blijft een label geen label (`bedankt voor: …`). De spelling
  zonder trema (`patient`, `client`) telt als hetzelfde label.
- **De regelgrensknip groeit niet mee.** `line_trim` gebruikte `LABEL_LINE_RE`, dus de nieuwe labels
  zouden de knip stil hebben verbreed. Dat is meer van de enige uitzondering op "lagen zijn
  additief", zonder meting. De knip gebruikt nu `TRIM_LABEL_LINE_RE` op de negen labels van
  03-12 (`TRIM_LABELS`, guardtest).
- **Tussenvoegsels in kapitalen.** `name_span` vergeleek tussenvoegsels alleen in kleine letters.
  In het briefhoofdsjabloon lekte daardoor `HMT IN 'T OTTENHOF` (5/300). Een woord in volledige
  kapitalen wordt nu als tussenvoegsel vergeleken; `De` met alleen een hoofdletter blijft een
  naamwoord. Daarna 0/300.

De aanspreekvorm heeft een eigen schakelaar (`PII_SALUTATION_RESCAN_ENABLED`, recognizer
`SalutationRescan`), los van `PII_LABEL_RESCAN_ENABLED`. Hij dekt ook `mevrouw Ruben in 't
Sterrenburg` uit `test_name_extend.py`; die schakelaartest zet hem daarom mee uit.

### 4.4 Kleineletterherscan (`app/lower_rescan.py`, B en C)

Het spiegelbeeld van `caps_rescan`. Kandidaatreeksen krijgen in een **kopie** van de tekst
hoofdletters, waarna dezelfde analyzer er nog een keer overheen gaat. `str.title()` op een reeks
verandert de lengte niet, dus offsets gelden 1-op-1. Alleen PERSON-vondsten die de reeks raken
tellen, bijgesneden tot de reeks.

Waar kijken: een kandidaatreeks begint met een kleingeschreven woord uit een **voornamenlijst**,
gevolgd door tussenvoegsels (met dezelfde lidwoordeis als `name_extend` voor `in`, `op` enz.) en
hooguit twee woorden, begrensd door leestekens en regeleinden. De lijst bepaalt alleen wáár de
herscan kijkt; spaCy bepaalt waar de naam eindigt. In `sanne sterrenburg klaagt` stopt de span
dus vóór `klaagt`, zonder dat de pass zelf weet wat een werkwoord is.

Remmen:

1. **Dubbelzinnige voornamen eruit.** Voornamen die ook gewone woorden zijn (`ben`, `wil`, `roos`,
   `hoop`, `mark`, `bas`, `rob`, …) staan niet in de lijst. De lijst is een bestand met een
   guardtest die elke regel controleert tegen een lijst gangbare Nederlandse woorden.
2. **Onafhankelijk van de canary.** De lijst komt uit een externe bron (Meertens Voornamenbank of
   CBS), niet uit `shadowlab/canary/values.py`. Anders meet de canary zijn eigen vocabulaire, een
   tautologie in de zin van `learnings` §1.4. Guardtest: `lower_rescan` importeert `values.py` niet,
   en de evaluatie in §5 draait op voornamen die niet in de canarypool zitten.
3. **Alleen PERSON uit de tweede ronde,** zoals `caps_rescan`.
4. **Geen latency zonder kandidaat:** zonder voornaam in kleine letters geen tweede ronde.

Dekt in de herbouwde batch alle 8 B- en C-gevallen (2.3, controle). Niet gedekt:
kleingeschreven namen met een voornaam buiten de lijst, en een losse achternaam zonder voornaam.

Gebouwd (`PII_LOWER_RESCAN_ENABLED`, recognizer `LowerRescan`), met twee afwijkingen die de meting
afdwong:

- **De naam-uitbreiding draait over de kopie.** spaCy vond in `Koen op de Ottenhof`, `Thijs
  Zwiersen` en `Bastiaan op de Molenkamp` alleen de voornaam. In de pijplijn met hoofdletters
  verlengt `name_extend` dat, maar die draait op het origineel en ziet in kleine letters geen
  naamwoord. De pas roept `extend_span` daarom zelf aan op de kopie, en snijdt daarna bij tot de
  reeks.
- **De reeks stopt bij een gangbaar woord.** "spaCy bepaalt waar de naam eindigt" bleek niet te
  houden: `sanne heeft koorts` werd in de kopie `Sanne Heeft Koorts`, en dat las spaCy als één naam.
  Een woord dat in kleine letters minstens vier keer zo vaak voorkomt als met hoofdletter, sluit de
  reeks nu af (`STOP_FACTOR` 0,25; frequentierangen uit de vectortabel van `nl_core_news_lg`).
  Werkwoorden en zorgwoorden liggen daaronder (`heeft` 0,04, `koorts` 0,13), achternamen die ook
  een woord zijn meestal erboven (`kamp` 0,48, `bakker` 1,5). Direct achter een
  lidwoord-tussenvoegsel geldt de rem niet, voor `de groot` (0,08) en `de hoek` (0,22). Achter `in
  de` of `op de` geldt hij wel, zodat `sanne in de tuin` geen naam wordt. De ruimere factor van de
  lijst (§9.2) stopte ook `pannekoek` en `kuipers`: 5 van 20 uitgehouden namen lekten.

Zonder spaCy-vocab op de analyzer (teststubs) slaat de pas over met een waarschuwing in de log,
want zonder de rem zou hij over-redigeren.

## 5. Tests (vóór code)

In `tests/test_samengestelde_namen.py`, Nederlandse docstrings, analyzerfixture zoals in
`test_name_extend.py`:

1. **Regressie op de gemeten lekken:** de 13 teksten uit §2, exact herbouwd, gaan zonder één
   gelekt teken weg. Plus de productieregels uit 2.4 met verzonnen namen.
2. **Uitgehouden namen:** per mechanisme 20 verzonnen namen die niet in de canarypool zitten, in
   dezelfde zinsvormen. Lat: hooguit 1/20 gemist per vorm. Anders is het overfit op de pool.
3. **Precisieremmen** (moeten schoon blijven): `Ilse in Zwolle`, `ben je er morgen`,
   `wil je bellen`, `roos in de tuin`, `"author": "sys"`, `Voor: 3 dagen`,
   `Voor: Intensive care`, `Mevrouw ABC` zonder naamwoord, een medische regel onder een naam
   (de `line_trim`-tests blijven groen).
4. **Schakelaars:** elke pass uit = het oude gedrag terug (zoals
   `test_disabling_the_pass_restores_the_blind_spot`).
5. **Laagprioriteit:** elke nieuwe recognizernaam staat in `_NER_RECOGNIZERS`.
6. **Golden corpus:** `tests/corpus/test_golden_corpus.py` mag in precisie niet zakken. Zakt het,
   dan is dat de meting die beslist, niet de canary.

## 6. Shadowlab

- **Uitrolregister:** één regel per pass, zodat de trend een
  omslagpunt per pass laat zien.
- **Sjablonen (set v7):** het briefhoofd uit 2.4 (`Mevrouw <initialen zonder punten>
  <ACHTERNAAM>, Huisarts` en `Voor: <naam>`) en een logfmt-regel met een eenvoudige naam. Die vormen
  zitten nu in geen enkel sjabloon. De productiegevallen uit 2.4 worden dus door de canary niet
  gemeten.
- **Bruikbaarheid:** de kleineletterherscan is de pass met het grootste risico op over-redactie.
  `usability.by_expect` moet op `blijft:ok` blijven. Daar hoort een `blijft`-sjabloon bij met een
  kleingeschreven voornaam naast een medisch woord.
- **Verwacht effect op de batch van 04-12:** van 13 naar 0 PERSON-ontsnappingen in de eerste laag.
  Dat is een verwachting en geen meting; de meting is de trend na het omslagpunt.
- **Lokaal gemeten (05-12-2026),** alle sjablonen van set v7, 40 trekkingen per sjabloon, de vier
  passes uit tegen aan: PERSON-lekken 287 → 9 van 1.400 injecties. De 9 resterende zijn namen met
  een tikfout uit de typo-mangler (`Ruebn Veenhuizen`), en één briefhoofd met initialen; geen
  kleine letters. In de `blijft`-velden veranderde niets (zorgregel 3/40 kapot, met en zonder; de
  tijdlijncanary staat op zijn bekende nulpunt). Van de 13 herbouwde lekken gaan er 12 dicht; de
  dertiende is §8, punt 5.
- **De golden corpus meet 4.4 niet.** Geen van de 51 teksten bevat een voornaam in kleine letters,
  dus het ongewijzigde `baseline_report.md` zegt niets over de precisie van deze pas. Die rust op
  de remmen in de tests (§5.3) en op de bruikbaarheidscanary.

## 7. Wat dit niet oplost

- Kleingeschreven namen met een voornaam buiten de lijst, en losse achternamen in kleine letters
  (`zwiersen belde`). Daarvoor blijven gliner en ollama de vangst. Die draaien niet in het
  redactiepad.
- Losse initialenreeksen zonder achternaam (`P.R.T.` op een eigen regel). Die tellen
  niet als lek (besluit 05-12-2026). Geen van de passes hier zoekt
  ze; een initiaal telt alleen mee als deel van een naam met achternaam (§4.3).
- Afgekapte naamfragmenten van een paar letters. Daar is geen patroon in gemeten.

## 8. Openstaande punten

1. ~~Bron en licentie van de voornamenlijst.~~ Besloten 05-12-2026: Wikidata, ≥ 3
   Nederlandse dragers, Belgische namen alleen de meest voorkomende (≥ 20 dragers). Zie §9.
2. **Volgorde van uitrol.** Voorstel: eerst 4.2 en 4.3. Die zijn positioneel en laag risico, en
   ze dichten het open productielek uit 2.4. Daarna 4.1. 4.4 pas na de precisiemeting uit §5.3
   en §5.6, want die pass raakt de meeste tekst.
3. **Score.** 0,85, gelijk aan de spaCy-recognizer, zoals bij `label_rescan`.
4. **Sleutellijst van 4.2.** Begint gesloten. Groeit alleen via de reviewwachtrij.
5. **`Maarten op de Kraaijenbrink` valt onder geen enkele pass.** In `voor cliënt Maarten op de
   Kraaijenbrink (BSN …)` geeft spaCy alleen `ORG` op de achternaam: er is geen PERSON-span om te
   verlengen (4.1), geen label met dubbele punt (4.3), geen veld (4.2), en de naam heeft
   hoofdletters (4.4). §6 verwachtte 13 → 0; met alle vier passes is het 13 → 1. Staat als strikte
   xfail in de tests. Kandidaat: `cliënt` zonder dubbele punt als aankondiging, maar dat is een open
   patroon in lopende tekst en vraagt een eigen meting.

## 9. De voornamenlijst (§8.1)

Gebouwd op 05-12-2026 na het besluit in §8.1. Stand van de eerste run: 2.761 namen, 197
woordbotsingen (`app/resources/voornamen.meta.json`).

### 9.1 Bron

| bron | licentie | frequentie | bulk | oordeel |
|---|---|---|---|---|
| Meertens Nederlandse Voornamenbank | algemene voorwaarden: substantiële delen alleen met toestemming | ja, uit de BRP | nee, alleen per naam | niet scrapen; wel toestemming vragen |
| Wikidata (voornaam-items, SPARQL) | CC0 | geen; alleen een proxy (zie onder) | ja | **voorstel** |
| SVB/CBS babynamen-top | onduidelijk | ja, alleen top-100 per jaar | nee | te dun |

**Voorstel: Wikidata als basis, met de Voornamenbank als latere ijking.** Vraag alle voornaam-items
(`wdt:P31` = voornaam, mannelijke of vrouwelijke voornaam) die gedragen worden door personen met de
Nederlandse of Belgische nationaliteit (`wdt:P27`), met het aantal dragers als frequentieproxy. Dat
is CC0, reproduceerbaar en zonder sleutel op te vragen.

De zwakte is bekend en meetbaar: Wikidata telt bekende personen, dus oudere en "notabele" namen
staan te hoog, en recente populaire namen en namen uit migrantengemeenschappen te laag. Daarom de
evaluatie uit §5.2 op uitgehouden namen. Een recall-tekort daar is de aanleiding om bij het Meertens
toestemming te vragen voor een frequentielijst; die vraag kan nu al uit.

**Omvang:** geen top-N maar een drempel op het aantal dragers, zodat de lijst niet met de
Wikidata-groei verschuift: ≥ 3 Nederlandse dragers, of ≥ 20 Belgische (573 van de bijna 5.000
Belgische voornaam-items). Vooraf schatte ik 5.000 à 15.000 namen; het werden er 2.761.

Twee valkuilen die de eerste run vond:

- **Nederlanders staan onder `Q29999`** (Koninkrijk der Nederlanden), niet onder `Q55`
  (Nederland): 111.717 tegen 2.692 personen. Met alleen `Q55` bleven er 115 namen over.
- **Een afgekapt antwoord is een HTTP 200.** `query.wikidata.org` kapt af op 60 s en zet dan een
  Java-stacktrace onder half CSV. Het script vraagt daarom JSON op (dat parseert niet als het
  afgekapt is) en draait per land een eigen query. Het gebruikt standaard de QLever-spiegel
  (`qlever.dev`), omdat de Wikidata-service die dag na een storing 1000 s per verzoek liet wachten.
  QLever gaf voor `Q29999` dezelfde aantallen (8.352 van 8.353 items identiek). Terugschakelen kan
  met `--endpoint wdqs`.

### 9.2 De woordenrem (§4.4, rem 1)

Een voornaam die ook een gangbaar Nederlands woord is (`ben`, `wil`, `roos`, `hoop`, `mark`) gaat
eruit. Twee eisen samen:

1. **Het is een woord:** hij staat in kleine letters in de OpenTaal-woordenlijst (BSD en/of CC BY
   3.0, vastgezette commit `b250510`).
2. **Het is gangbaar als woord:** in de vectortabel van `nl_core_news_lg`, die op frequentie
   gesorteerd en hoofdlettergevoelig is, is de kleine vorm minder dan 12 keer zo zeldzaam als de
   vorm met hoofdletter (`app.voornamen.WOORD_FACTOR`).

OpenTaal alleen bleek te grof: daar staan ook `maarten`, `wouter`, `koen` en `dirk` in kleine
letters in, en 265 namen vielen af, waaronder twee uit de gemeten lekken. Met eis 2 erbij zijn het
er 197. Gemeten verhoudingen (rang klein / rang Hoofdletter): `ben` 0,2, `roos` 1,0, `bas` 1,7,
`merel` 2,6, `mark` 7,7 en `jan` 10,3 (`3 jan 2024`) zijn woorden; `koen` 16,8, `maarten` 19,9 en
`dirk` 23,9 zijn namen. Eén afwijking van de voorbeelden in §4.4: `rob` blijft in de lijst, want
als woord (zeehond) is hij in het corpus zeldzaam.

De afgevallen namen staan in `voornamen_woordbotsingen.txt`, zodat de review ziet wat de rem doet.
Guardtests: de voorbeelden uit §4.4 staan niet in de lijst, de botsingen ook niet, en de lijst
klopt met zijn metadata.

### 9.3 Het command: verversen als gereviewde commit, niet als cron

`scripts/voornamen_verversen.py`:

1. vraagt per land de dragers per voornaam-item op en daarna de labels (`mul`, anders `nl`,
   anders `en`; `Jan` heeft geen `nl`-label), en haalt de OpenTaal-lijst op de vastgezette commit
   (gecachet in `.cache/`);
2. schrijft `app/resources/voornamen.txt` (één naam per regel, kleine letters, gesorteerd),
   `voornamen_woordbotsingen.txt` en `voornamen.meta.json` (bron, endpoint, drempels, commit,
   modelversie, aantallen). `app/resources` en niet `app/data`: `.gitignore` sluit elke map
   `data/` uit;
3. drukt een diff af en weigert te schrijven als de lijst meer dan 20% krimpt (`--force` om toch
   te schrijven), als een land nul namen oplevert of als het antwoord niet parseert. `--dry-run`
   toont alleen de diff.

Geen automatische periodieke update in productie. De lijst stuurt waar de kleineletterherscan
kijkt, dus een stille verversing is een gedragswijziging zonder omslagpunt in het uitrolregister.
Verversen is daarom een handmatige run, een gereviewde commit en een
regel in het register. Voorstel: elk kwartaal, en eerder als de review een kleingeschreven
voornaam buiten de lijst als lek bevestigt. De guardtest `lower_rescan` importeert `values.py`
niet (§4.4, rem 2) en blijft gelden.

Open: toestemming vragen bij het Meertens voor een frequentielijst uit de BRP. Dat dekt recente en
niet-notabele namen beter dan Wikidata, en is de logische volgende stap als de review kleingeschreven
voornamen buiten de lijst als lek bevestigt.
