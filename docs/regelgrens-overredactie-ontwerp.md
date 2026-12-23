# Over-redactie over de regelgrens

Gebouwd op 03-12-2026: de knip uit §3 staat in `app/line_trim.py`, met unittests in
`tests/test_line_trim.py` en guardtests in `tests/test_regelgrens_overredactie.py`. Het canary-veld
uit §5 zit in sjabloonset v6. De besluiten uit §7 zijn genomen en daar genoteerd. Voorganger:
[labelregel-namen-ontwerp.md](labelregel-namen-ontwerp.md) §6. Wie hieraan bouwt leest eerst
[CLAUDE.md](../CLAUDE.md).

## 1. Meetaanleiding

Bij het bouwen van het canary-sjabloon `embedded_labelregel_verificatie` (set v6) is lokaal
gemeten wat de redactor met de regel ónder de naam doet. 300 trekkingen, `analyze_text()` zoals op
03-12-2026, labelherscan aan:

```
Verificatie door: <naam>
Kunstmatige beademing ja        <- deze regel
```

| oorzaak | regel meegemaskeerd |
|---|---|
| `name_extend` neemt `Kunstmatige` erbij | 231/300 |
| spaCy-span loopt over de regelgrens | 49/300 |
| totaal | **280/300** |

Met `name_extend` uit zakt het naar 60/300. Dit is geen randgeval maar het gewone gedrag op deze
vorm. Het maskeert precies de informatie waarvoor de tekst verwerkt wordt, en de canary ziet het
niet: hij meet alleen of de naam weg is.

Een spaCy-span kan meer dan één regel meenemen. Gemeten: `PERSON 'Zalka Hoekstra\nKunstmatige
beademing ja\nBeleid op'` en `LOCATION 'Ravensbergen\nKunstmatige beademing ja\n'`.

## 2. Waarom het regeleinde niet gewoon dicht kan

`name_extend` steekt bewust één regeleinde over. De meetaanleiding van die pas bevatte
`Femke\nZwiersen`: een naam die over twee regels is afgebroken, waarvan de achternaam bleef staan.
Het canary-sjabloon `mangled_name_linebreak` meet die vorm elke nacht. Een harde regel "nooit over
een regeleinde" zet dat lek weer open.

De twee gevallen zijn wel uit elkaar te houden:

| | regel met de naam | regel erna |
|---|---|---|
| afgebroken naam in lopende tekst | lopende tekst | `Zwiersen over de regeling.` |
| afgebroken naam achter een label | `Verificatie door: Femke` | `Zwiersen` |
| record met één veld per regel | `Verificatie door: Anna Zwiersen` | `Kunstmatige beademing ja` |

Het onderscheid zit in twee dingen samen. Is de regel met de naam een labelregel? En bestaat de
regel erna alleen uit naamwoorden? Alleen de derde rij heeft een labelregel gevolgd door een regel
die geen naam is.

## 3. Contract

Een nabewerking, `app/line_trim.py`, die als laatste stap in `analyze_text()` draait, na alle
herscans en uitbreidingen.

- **Schakelaar.** `PII_LINE_TRIM_ENABLED`, standaard aan, met resolverfunctie.
- **Welke spans.** Elke span van de NER-laag (`_NER_RECOGNIZERS`), van elk entiteitstype, die
  begint in de waarde van een labelregel: na de dubbele punt van een label uit `TRIM_LABELS`
  van `app/label_rescan.py` (de eerste negen uit `LABELS`; `Patiënt:`, `Cliënt:` en `Voor:` kwamen
  er later bij en zijn voor de knip niet gemeten), op dezelfde regel. Dus ook een span die midden in de naam begint
  (`Roelvink` uit `mw. Ilse Roelvink`) en een LOCATION-span. Spans van de regex- en manifestlaag
  blijven onaangeroerd: een adresregex die over regels loopt is daar correct.
- **De knip.** Bij elk regeleinde binnen de span: bestaat de volgende regel (tot `,`, `;`, `(` of
  regeleinde) volledig uit een naam volgens `name_span()` uit `label_rescan`, dan loopt de span
  door. Zo niet, dan eindigt hij vóór dat regeleinde, zonder witruimte aan het eind. Een span over
  twee regeleindes wordt per regeleinde getoetst.
- **Herkenbaar.** Een geknipte span krijgt `recognition_metadata["line_trimmed"] = True` en de
  oorspronkelijke lengte. Er wordt per aanroep geteld en op INFO gelogd hoeveel spans geknipt zijn,
  zonder tekst. Een knip die niemand kan zien is de stille fout uit CLAUDE.md.
- **Faalt open.** Een uitzondering in de knip levert de ongeknipte spans op en een WARNING in de
  log. Uitval betekent dan "redigeert zoveel als nu", nooit minder.

Het prototype van dit contract (scratchpad, niet in de repo) gaf op 03-12-2026:

| | medische regel geraakt | gelekte injecties, alle 33 sjablonen × 60 |
|---|---|---|
| zonder knip | 280/300 | 85 |
| met knip | 0/300 | 85 |

De volledige suite bleef groen. Alleen de vier `test_volgende_regel_blijft_staan`-gevallen
sloegen om naar XPASS, en de acht gaten in `test_regelgrens_overredactie.py` ook.

## 4. Dit is een uitzondering op "lagen zijn additief"

CLAUDE.md zegt dat een laag spans toevoegt en nooit onderdrukt, met als slechtste geval "draagt
niets bij". De knip voldoet daar niet aan: hij laat de redactor minder redigeren, en dat is ook
precies de bedoeling. Waarom dat hier toch kan:

1. **Wat hij weghaalt is gemeten geen persoonsgegeven.** In 280 van de 280 gevallen ging het om
   een medische regel. Het doel van de pijplijn is dat die inhoud bij het model aankomt.
2. **Hij is begrensd tot één vorm.** Alleen spans die beginnen op een labelregel uit een gesloten
   lijst. Overal anders verandert er niets, en dat bewaakt
   `test_label_buiten_de_lijst_verandert_niets`.
3. **Er lekt niets extra, en dat wordt gecontroleerd.** `test_geen_canary_sjabloon_gaat_meer_lekken`
   vergelijkt per sjabloon de redactor met en zonder knip. Hij mag nooit meer lekken.
4. **De name_extend-afweging zegt het al.** Die module kiest bij twijfel voor een woord te veel,
   "behalve wanneer dat woord uit het medische domein komt, want dan sloopt het juist de informatie
   waarvoor het model wordt aangeroepen".

**Geaccepteerd faalgeval:** een naam die direct achter een label over een regel is afgebroken, en
waarvan de volgende regel na de achternaam doorgaat (`Verificatie door: Femke\nZwiersen belde`). De
regel erna is dan geen pure naam, dus de knip haalt `Zwiersen` eruit. Dat vraagt een
regelafbreking precies na een labelwaarde én lopende tekst erachter. In BgZ-blokken komt dat niet
voor, en er is geen meting waarin het optrad.

## 5. Shadowlab

De canary meet nu alleen of de naam weg is. Om over-redactie in de nachtelijke reeks zichtbaar te
maken krijgt `embedded_labelregel_verificatie` een tweede veld: de medische regel als injectie met
`expect=EXPECT_SURVIVES` (`blijft`). Daarvoor komt er een generator `ZORGREGEL` in
`shadowlab/canary/values.py` die uit een vaste lijst kiest (`Kunstmatige beademing ja`,
`Opname op intensive care nee`, `Reanimatie nee` …). De uitkomst landt dan in het bestaande blok
"Bruikbaarheid" (`usability_by_expect`) en niet in de recall.

Set v6 was nog niet uitgerold. Het veld gaat in dezelfde uitrol mee (§7, besluit 3), dus het
blijft v6. Lokaal geeft het veld een nulpunt
van ongeveer 5% `blijft:kapot`, door een oorzaak buiten de knip (§6).

## 6. Wat dit niet oplost

- **Records zonder label uit de lijst.** `Besproken met: Anna Zwiersen` gevolgd door een medische
  regel blijft zoals het is. Een open labelpatroon zou meer pakken, maar dan geldt de knip ook voor
  `Notitie: … van Femke\nZwiersen …`-achtige regels, en dat is de vorm die `name_extend` juist
  moest dichten.
- **spaCy die het medische woord zelf een entiteit noemt.** Een span die pas op de volgende regel
  begint start niet op een labelregel en valt buiten de knip. Twee keer gezien: `PERSON
  'Kunstmatige'` in 1 van de 300 trekkingen met de eerste, smallere spanvoorwaarde (met de
  voorwaarde uit §3 kwam hij niet terug; waarom niet, is niet uitgezocht), en `LOCATION
  'Behandelbeperking'` in 5 van de 100 trekkingen zodra die regel in de `ZORGREGEL`-lijst kwam.
  Dat laatste is precies wat het canary-veld uit §5 moet laten zien: het verschijnt in het blok
  Bruikbaarheid als `blijft:kapot`. Een rem ervoor hoort in een eigen meting, niet in deze knip.
- **Over-redactie binnen één regel.** De knip gaat alleen over regeleindes.

## 7. Besluiten en openstaande punten

Besloten op 03-12-2026:

1. **De uitzondering uit §4** is akkoord, op voorwaarde dat hij beschreven en onderbouwd is. Dat
   staat in §4, in de moduledocstring van `app/line_trim.py`, en als regel in CLAUDE.md.
2. **Eigen module en eigen schakelaar.** `app/line_trim.py`, met `PII_LINE_TRIM_ENABLED` los van
   `PII_LABEL_RESCAN_ENABLED`. De labeldetectie (`LABEL_LINE_RE`, `name_span`) en de NER-tabel
   (`_NER_RECOGNIZERS`, `_recognizer_name`) worden geïmporteerd, niet gekopieerd.
3. **Het canary-veld gaat mee in v6**, in dezelfde uitrol. De registerregel van 03-12-2026 is
   aangevuld.

Open:

4. **Het tellen.** Of het aantal knippen naast de log ook in de shadow-log of in `/v1/analyze`
   terechtkomt. Nu alleen de log (INFO, zonder tekst) en `line_trimmed` in de metadata.
5. **`Behandelbeperking` als LOCATION** (§6). Het canary-veld laat dit zien; een rem hoort in een
   eigen meting.
