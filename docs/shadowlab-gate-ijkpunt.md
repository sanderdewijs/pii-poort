# Shadowlab — het gate-ijkpunt

**Peildatum: 18 augustus 2026.** Ontstaan uit één vraag die het nachtrapport niet
beantwoordde, en uit wat er tijdens het beantwoorden boven water kwam. De
bevindingen staan hier volledig, niet alleen de oplossing: bijna alles wat hier
misging, ging mis omdat een cijfer *bijna* de goede vraag beantwoordde.

## De vraag

Het einddoel van de redactieketen is niet "alles redigeren". Het is er één van
twee, en de tweede is de realistische:

1. we kunnen alle gegevens betrouwbaar pseudonimiseren, of
2. als dat niet lukt, kunnen we betrouwbaar **bepalen dát** er iets is blijven
   staan — en die zaak gaat dan naar menselijke behandeling.

Doel 1 is wat `strict_recall` meet, elke nacht, prominent bovenaan het rapport.
Doel 2 is de *gate*. Die had geen eigen meetpunt.

## Wat we dachten dat de gate mat, en waarom dat niet klopte

Het rapport toonde `analyse-recall` — gevangen lekken / lekken. Dat lijkt de
gate te meten. Vier redenen waarom niet.

### 1. Verkeerde eenheid: spans tegenover zaken

`analysis_recall` telt per injectie-span. De gate beslist per record: gaat deze
zaak naar een mens, ja of nee. Dat verschil is niet theoretisch — in de batch
van 07-08 miste de stapel één injectie, maar dat record had een tweede lek dat
wél gezien werd. De zaak was correct doorgezet. De spanmeting rekende het als
misser.

Over alle drielaagse nachten: **44 van 45 lekken** per span, **45 van 45
lek-records** per zaak.

### 2. Verkeerd subject: de stapel tegenover één laag

`analysis_recall` is presidio + GLiNER + Ollama samen. De vraag ging over een
lokale LLM. Per record uitgesplitst, over dezelfde nachten:

| Gate | Lek-records gevangen |
|---|---|
| stapel | 30 / 30 |
| **ollama alleen** | **26 / 30 (87%)** |
| gliner alleen | 27 / 30 (90%) |
| presidio alleen | 4 / 30 (13%) |

De tabel *Vangnet per laag* in het rapport gaf alleen absolute treffers zonder
noemer. Daarmee was 100% af te lezen waar 87% stond.

### 3. Geen kostenkant

Een gate die elke zaak doorzet haalt 100% recall en is waardeloos. Wat er
feitelijk gebeurde, en in geen enkel rapport stond:

- Op canary-nachten met **nul** lekken (08-08, 08-11, 08-14, 08-17) markeerde de
  stapel toch **26 van de 100 records**.
- Op productie zou ook een flink deel van de records naar menselijke behandeling gaan.

Een gate die een groot deel van de zaken doorzet is een andere businesscase dan een
die er 2% doorzet. Zonder dat getal is recall alleen misleidend.

### 4. Fail-open was onzichtbaar

`shadowlab/analyze/layer_ollama.py` slaat een chunk over bij een time-out of een
onparseerbaar antwoord (`continue`, met een teller in `stats`). Het record
levert dan minder vondsten op en oogt schoner dan het is. Die tellers landden
wél in `summary-*.json` als `layer_stats`, maar werden **nergens gerenderd** —
niet in de Markdown, niet in `trend.jsonl`.

Eenmaal stond in een batch met echte tekst `parse_failures: 1`: een stuk échte
cliënttekst dat de LLM nooit heeft beoordeeld, zonder één woord daarover in het
rapport. Voor een gate is dat de gevaarlijkste faalvorm die er is — het record
ziet er schoon uit omdat er niet gekeken is.

## De harde beperking: draagkracht

Dit was de belangrijkste bevinding, en de reden dat het ijkpunt een eigen corpus
nodig had in plaats van een extra kolom.

Sinds de drielaagse stapel draait zijn er **30 onafhankelijke lek-records**. Niet
45: de manifesten van 09-08 en 16-08 bevatten dezelfde 519 surfaces. Dat is geen
fout maar opzet — de zondagrun draait 300 canary's met `--seed 42` juist zodat
die trendlijn recognizer-wijzigingen meet en niet de toevalligheid van de
steekproef.

Voor de recall-trend klopt dat. Voor gate-*bewijs* niet: dezelfde 15 lekken twee
keer zien is één waarneming, geen twee. Een reeks die voor het ene doel goed is
opgezet, is daarmee niet automatisch te poolen voor het andere. Vandaar de dedup
op tekst-hash in de ijkset.

Op 30 waarnemingen zonder misser ligt de 95%-bovengrens van de miskans op ~10%
(regel van drie). Het bewijs draagt dus **"≥90%"**. Niet 100%, niet 99%.

En het wordt erger naarmate het beter gaat. De gate-meting leeft van lekken, en
`strict_recall` staat inmiddels op 97–100%. Vier van de laatste tien nachten
leverden nul lekken en dus een lege gate-meting (`analysis_recall: null`). De
nachtstroom produceert ~1,7 lek-records per nacht; voor een claim van ≤0,1%
zouden er ~3.000 nodig zijn. Dat is vijf jaar.

**De nachtelijke canary verhongert precies de metriek die het einddoel nodig
heeft.** Daar is geen rapportagewijziging tegen bestand; er moest een corpus bij
dat accumuleert.

## Het ijkpunt

Twee vaste corpora met bekende ground truth, in
`SHADOWLAB_FIXTURES_DIR/gate-fixtures.jsonl`:

- **hard** — geredigeerde records met minstens één bekend residual. Meet
  gate-recall.
- **schoon** — geredigeerde records waarvan vaststaat dat er niets meer in staat.
  Meet vals-positieven.

### Vier ontwerpkeuzes, en waarom

**De ijkset groeit aan en verloopt niet.** Elk lek dat de redactor ooit
produceerde wordt bevroren voordat de nachtrun de batch wist. Dat is
de kern van de oplossing: tot nu toe verdwenen de zeldzame lekken — het enige
materiaal waar de gate-meting van kan leven — met de batch mee de prullenbak in.

**Alleen canary-tekst.** Geen netheid maar een eis: dit bestand overleeft de
bewaartermijn, en daar hoort geen cliënttekst in. Het maakt het schone corpus
bovendien pas bruikbaar. De sjablonen in `shadowlab/canary/templates.py` bevatten
zelf geen persoonsgegevens — alle PII komt uit `${placeholder}`-velden — dus
"alle injecties schoon" betekent werkelijk "hier hoort niets meer te staan". Bij
productietekst weet niemand dat, en zou elke vondst zowel terecht als onterecht
kunnen zijn.

**Dedup op de tekst-hash.** `fixture_id` is een hash van de geredigeerde tekst.
Daarmee vallen de herhalingen van het 300-corpus samen tot één fixture, en kan
de telfout uit de trendreeks zich hier niet herhalen.

**Degradatie telt nooit als schoon.** Faalt een laag op een record, dan telt dat
in het harde corpus als misser (niet als excuus), en valt het in het schone
corpus buiten de noemer ("niet gevlagd" kan daar ook "niet gekeken" betekenen).
Beide keuzes wijzen dezelfde kant op: het cijfer mag de gate niet vleien.

### Twee recalls, want ze zeggen iets anders

- **Gate-recall** — de laag raakte het bekende residual. Dat is detectie.
- **Doorzet-recall** — de laag vond *iets* in dit record. De zaak gaat naar een
  mens, ook als de vondst naast het residual viel.

Doorzet-recall is altijd ≥ gate-recall. Het verschil is de zone waar de gate het
juiste doet om de verkeerde reden, en dat hoort zichtbaar te zijn in plaats van
weggemiddeld.

### De draagkrachtregel

Het antwoord op "kunnen we 100% claimen" is bijna nooit een percentage maar een
aantal. Het rapport zet daarom bij elk cijfer hoeveel hard-records er nog
ontbreken voor de beoogde miskans, met een Wilson-interval in plaats van een
puntgetal — de normale benadering geeft bij 30/30 een interval van breedte nul
en suggereert zekerheid die er niet is.

## Gebruik

```bash
# vult de ijkset uit de inbox; draait 's nachts automatisch vóór de wis-stap
python -m shadowlab gate-build [--dry-run]

# zet het ijkpunt (duurt lang met ollama; --layers presidio voor een snelle check)
python -m shadowlab gate-bench [--layers presidio,gliner,ollama] [--corpus hard]
```

`gate-bench` schrijft `reports/gate-benchmark-<stempel>.json` plus een regel in
`reports/gate-trend.jsonl`. De rapportstap pikt de nieuwste automatisch op en
rendert hem als **sectie 5** van elk batchrapport.

Draai `gate-bench` opnieuw bij elke wijziging die de gate raakt: ander model,
andere prompt, andere laagcombinatie, nieuwe recognizers. De ijkset ligt vast,
dus alleen dan verschuift het cijfer om een reden die je kunt aanwijzen.

## Wat het ijkpunt niet is

- **Geen meting van de redactor.** Dat blijft `strict_recall` in sectie 1.
- **Geen uitspraak over productietekst.** De ijkset is synthetisch; de
  canary-verdeling is niet de echte verdeling. Dat is dezelfde bewuste
  beperking als bij de nachtelijke recall (zie `learnings-pii-redactie.md`,
  §3.2) en de prijs voor "geen cliëntdata verlaat de server".
- **Geen vervanging van menselijke review.** De vals-positief-kolom zegt hoeveel
  zaken de gate doorzet, niet of die review goed gebeurt.

## Openstaand

- `trend.jsonl` draagt inmiddels tellers voor de injecties (totaal, schoon, deels, gemist),
  maar niet `layer_catches` en `layers`. De bijdrage per laag is daardoor niet te poolen, en
  na `prune --retention-days 30` zijn de summaries weg — de analyse in dit
  document is over ouder materiaal niet meer te herhalen. Voor materiaal dat als
  bewijs richting een DPO meegaat is dat het grootste gat in de boekhouding.
  `gate-trend.jsonl` maakt die fout bewust niet.
- `layer_stats` (parse-fouten, weggegooide hallucinaties) hoort ook in het
  nachtrapport en in de trendregel, niet alleen in het ijkpunt.
- De trendreeks markeert niet dat de zondagrun een seed-herhaling is. Voor de
  recall-trend is dat de bedoeling; wie de reeks poolt voor iets anders heeft
  geen enkel signaal dat hij dezelfde meting dubbel telt.
