# De datumoperator: granulariteit verlagen in plaats van tokeniseren

Uitwerking van regime 1 van het datumbeleid: een datum in vrije tekst gaat terug naar een jaartal.
Regime 2, datums verschuiven, is niet uitgewerkt. Dit is een ontwerp, geen code; de code volgt pas
als de vier keuzes in §2 staan. Wie hieraan bouwt leest eerst [CLAUDE.md](../CLAUDE.md) en de regels
daar.

## 1. Waarom een tweede operator

`pseudonymize_text()` kent één bewerking: elke geselecteerde span wordt `vault.make_token()` →
`vault.store()` → vervangen. Dat is juist voor identificatoren: een token heeft exact-match-
semantiek en is omkeerbaar via de vault. Voor een datum in een tijdlijn is het fout. "In 2006
klacht A, in 2009 kwam B erbij" draagt volgorde en afstand; `<DATE_TIME_a4f2c1>` gevolgd door
`<DATE_TIME_91c0e7>` draagt niets. Schemalaag §16.1 zegt het al: *embeddings voor proza, filters
voor feiten* — en een datum is een feit met een ordening.

De geboortedatum is de uitzondering en blijft een token: het is een anker van de cliënt, komt via
`known_entities` binnen en loopt via de manifestlaag, die buiten elke schakelaar om gaat
(`tests/test_endpoints.py::test_geboortedatum_uit_manifest_overleeft_redact_date_time_uit`).

## 2. Vier keuzes

**2.1 Operator per laag, niet per type.** Dezelfde `DATE_TIME` krijgt twee behandelingen:

| Laag | Bewerking | Vault | Omkeerbaar |
|---|---|---|---|
| `manifest` | token | ja | ja |
| `regex`, `annotation`, `ner` | reduceren tot jaar | **nee** | **nee** |

`REDACT_DATE_TIME` (aan/uit, default `true`) wordt `DATE_TIME_OPERATOR` met waarden `token` \|
`year` \| `month` \| `off`. Default `year`. De oude variabele blijft één release gelezen: `false` →
`off`, `true` → `token`, met een waarschuwing in de log. De manifestlaag negeert de variabele; dat
is de invariant die de guardtest bewaakt.

**2.2 Alleen wat als datum parseert wordt gereduceerd; de rest blijft ongemoeid.** Presidio's
`DATE_TIME` is breed: "vorige week", "3 weken", "'s ochtends", "vorig jaar" zijn allemaal
treffers. Die tot een jaar terugbrengen is onzin en verminkt de tekst. De reducer parseert de
span; lukt dat niet, dan is er géén span en staat de tekst er zoals hij was. Wat wél parseert:

| Invoer | `year` | `month` |
|---|---|---|
| `14-03-2009`, `14/3/2009`, `2009-03-14`, `14 maart 2009`, `14 mrt 2009`, `14.03.2009` | `2009` | `maart 2009` |
| `maart 2009`, `03-2009` | `2009` | ongewijzigd |
| `2009`, `in 2006 en 2009` | ongewijzigd | ongewijzigd |
| `14 maart` (zonder jaar) | `maart` | `maart` |
| `vorige week`, `3 weken`, `'s ochtends`, `eind vorig jaar` | ongewijzigd | ongewijzigd |

Een los jaartal matcht de datumherkenner niet of parseert zonder fijnere component; in beide
gevallen blijft het staan. Dat is de eigenschap waar het beleid om draait, en hij krijgt een
eigen test (§4).

**2.3 Een gereduceerde datum is een transformatie, geen pseudoniem.** Hij gaat niet de vault
in en is niet terug te draaien. `/v1/depseudonymize` raakt hem niet aan. *Vastgesteld 22-09-2026:*
dat is geen beperking, want de arts werkt altijd in de originele tekst; de geredigeerde versie
bestaat alleen voor het externe model, en wat daaruit terugkomt hoeft alleen de tókens terug te
kunnen vertalen. De vault hoeft dus niets te weten van datums, en dat is ook beter zo — een vault
vol datums is een vault vol quasi-identificatoren. Wie ooit regime 2 (verschuiven) bouwt, heeft
de offset nodig en niet de datums; die offset hoort dan in het manifest.

**2.4 De span meldt wat er gebeurd is.** `Span` krijgt twee optionele velden:
`operator: "token" | "reduce"` en `replacement: str | None`. Voor tokens blijft `token` gevuld
en is `replacement` leeg; voor gereduceerde datums is `token` leeg en staat de nieuwe tekst in
`replacement`. Beide optioneel, dus afnemers en shadowlab breken niet op de oude vorm.
Een afnemer die spans per type telt, telt een gereduceerde datum als span met `operator: reduce`,
niet als geredigeerde entiteit.

## 3. Waar het landt

- `app/pseudonymizer.py` — `pseudonymize_text()` kiest per kandidaat de operator op
  `(candidate.layer, candidate.entity_type)`. De reducer is een pure functie
  `reduce_date(text: str, granularity: str) -> str | None` in een nieuw `app/dates.py`; `None`
  betekent "niet parseerbaar, laat staan" en de kandidaat vervalt vóór `_rebuild`.
- `app/analyzer.py` — `redact_date_time_enabled()` wordt `date_time_operator()`; `off` haalt
  `DATE_TIME` uit de entiteitenlijst zoals nu, alle andere waarden laten hem staan.
- `app/schemas.py` — de twee velden op `Span`.
- De bronapplicatie — geeft de geboortedatum ook in de vormen `14.03.2009`, `14 mrt 2009` en
  `14-3-'09` mee als aliassen.

## 4. Tests die er vóór de code moeten zijn

1. Tabel uit §2.2 als parametrische unittest op `reduce_date()`; elke rij is één geval.
2. Endpoint: tekst met een volledige datum en twee losse jaartallen, `DATE_TIME_OPERATOR=year`
   → de datum is een jaar geworden, de jaartallen staan er letterlijk nog, de span heeft
   `operator: reduce` en `token: null`, en de vault bevat geen `DATE_TIME`-regel.
3. Endpoint: `DATE_TIME_OPERATOR=off` en `REDACT_DATE_TIME=false` gedragen zich gelijk.
4. De bestaande guardtest voor de geboortedatum blijft groen bij elke waarde van de operator.
5. Depseudonymize van een tekst met een gereduceerde datum geeft die datum ongewijzigd terug.

## 5. Shadowlab

*Gebouwd op 22-09-2026 als sjabloonset v5, vóór de code van §3. De ground truth kent sindsdien
een `expect` per injectie: `weg` (de default en het enige dat in recall meetelt), `blijft` en
`gereduceerd`.*

- **Bruikbaarheidscanary** (nieuwe soort): `plain_tijdlijn_bruikbaarheid` injecteert drie losse
  jaartallen, elk in een eigen zin van een klachtenverloop, die er teken voor teken ongewijzigd
  uit moeten komen. Shadowlab mat tot nu toe alleen wat er te veel doorheen komt; dit meet wat
  er te veel weggaat. Drie losse waarden en niet één samengestelde: wat de keten nodig heeft is
  de volgorde en de afstand ertussen, en die bestaan alleen als de jaartallen los in de tekst
  staan. Zo is bovendien zichtbaar *welk* jaar sneuvelt in plaats van alleen dát er iets
  sneuvelde. De drie komen uit niet-overlappende vensters (`DATE_YEAR_EARLY/MID/LATE`), want
  twee keer hetzelfde jaar maakt "ongewijzigd" dubbelzinnig: één van de twee mag dan ongemerkt
  verdwijnen.
- **Reductiecanary**: `plain_datum_reductie` injecteert een volledige datum waarvan het jaar moet
  blijven en de dag moet verdwijnen. Dat is een derde uitkomst naast "geredigeerd" en "gemist":
  *gereduceerd*. De analyse onderscheidt drie afloopvormen, en dat onderscheid is het punt:
  `niet_gereduceerd` is de toestand vóór de uitrol en dus het nulpunt, `te_veel_weg` betekent dat
  het jaartal óók verdwenen is en dat is wél een regressie. Het rapport zet er woorden bij, want
  als getal zien die twee er hetzelfde uit.
- **Buiten elke recallteller**, inclusief de noemer `injections_seen`. Zouden ze meetellen, dan
  zakt `strict_recall` op het moment dat een canary doet wat hij moet doen. Een manifest van vóór
  v5 draagt het veld niet en telt als `weg`, het oude gedrag.
- **Dunne trekking, en dat is bekend.** De runner kiest uniform uit inmiddels 35 sjablonen, dus
  elk van de drie nieuwe komt op een nacht van 45–90 injecties ongeveer twee keer langs. Voor de
  tijdlijn valt dat mee — die draagt drie metingen per trekking — maar voor de reductiecanary en
  de relatiewoordcanary is het genoeg om een harde breuk te zien en te weinig voor een
  percentage. Erger is de stille variant: trekt
  een nacht nul tijdlijncanary's, dan rendert het bruikbaarheidsblok helemaal niet en lijkt er
  niets aan de hand. Wie daar een cijfer met een betrouwbaarheidsinterval op wil, moet de
  trekking wegen — en dat is een tweede meetwijziging en hoort dus in een eigen uitrol, niet in
  deze. *Open.*
- **Geen geboortedatum in deze sjablonen.** De canary-runner stuurt geen `known_entities`, en de
  geboortedatum is in dit stelsel juist géén datum-in-vrije-tekst maar een anker dat via het
  manifest een token wordt. De consultdatum komt daarom uit de laatste jaren (2016–2025), zodat
  hij onmogelijk als geboortedatum te lezen is; een 1965 achter "eerste consult op" zou de twee
  regimes in de ground truth door elkaar halen.
- **Relatiewoordcanary**: `rommel_relatiewoord_voornaam` hoort niet bij het datumbeleid maar ging in
  dezelfde set mee. Hij injecteert een losse voornaam achter een relatiewoord, de vorm van de helft
  van de bevestigde lekken uit een reviewronde. Het relatiewoord varieert over zes formuleringen
  (`RELATIEWOORDEN`), waaronder het rolwoord "onze huisarts": één vaste zin zou maar één vorm van
  het patroon meten, en een latere contextregel zou dan kunnen slagen op "mijn man" en falen op
  "onze huisarts" zonder dat de meting het ziet. Het woord zelf is geen injectie — het is context en
  hoort juist te blijven staan. De canary telt gewoon in de recall mee en hoort in het begin te
  *missen*; dat is het nulpunt waartegen die contextregel gelezen wordt.
- De residual-detectie ziet na de uitrol geen `DATE_TIME`-kandidaten meer die parseerbaar zijn;
  de "DATE_TIME-lekken" uit de review verdwijnen daarmee uit de wachtrij. Dat is
  geen verbetering van de detector en mag niet zo gelezen worden — vandaar de markering in §6.

## 6. Uitrol

Dit is een gedragswijziging van de redactor: eigen regel in het uitrolregister, nieuwe epoch. Niet
in dezelfde uitrol als de relatiewoord-regel, anders zijn de effecten niet meer uit elkaar te
halen in de reeks.

## 7. Wat dit niet oplost

Leeftijden ("een vrouw van 47"), relatieve tijd ("drie jaar na de operatie") en jaartallen die
samen met een zeldzame aandoening en een regio een quasi-identificator vormen. Dat eerste is een
apart type dat er nog niet is; het laatste hoort in een DPIA en is geen
code-vraag.
