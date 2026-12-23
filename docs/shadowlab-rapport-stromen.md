# Stroomherkomst in het shadowlab-rapport

Wat er op 17 augustus 2026 veranderde aan de batchrapporten, `summary-*.json` en
`trend.jsonl`, en wat een dashboard of artifact dat op deze data draait ermee moet doen.

Geschreven als overdracht: wie het dashboard bijwerkt, heeft aan dit bestand genoeg en
hoeft de diff niet te lezen.

---

## 1. Het probleem dat dit oplost

De nachtrun levert elke nacht **twee** batches:

1. de canary-stroom — synthetische testtekst met ground truth;
2. de productiestroom — echte records uit het shadow-log.

Ze worden ongeveer dertig seconden na elkaar geschreven en verschillen in hun batch-id
alleen in die seconden. Hun rapporten waren daarna niet uit elkaar te houden: dezelfde
titel, dezelfde koptekst, dezelfde drie secties, en allebei een sectie "Residuals —
kandidaat-lekken voor menselijke review".

Dat verschil is niet cosmetisch. In één nacht:

| | canary-batch | productiebatch |
|---|---:|---:|
| records | 300 | 10 |
| residuals | 83 | 5 |

Die 83 staan in verzonnen zinnen en zijn vrijwel allemaal vangnetruis. Die 5 staan in
echte cliënttekst en zijn de enige lijst die een mens moet nalopen. Wie de verkeerde
opensloeg, werkte een uur aan de verkeerde lijst.

De enige manier om ze te scheiden was tot nu toe een afleiding uit een *afwezige* waarde:
"recall staat op `n.v.t.`, dus dit zal de steekproef zijn". Die redenering faalt precies
wanneer het ertoe doet — mislukt de canary-injectie een nacht, dan leest die batch als
productie en lijken 83 residuals uit fictie opeens echte kandidaat-lekken.

---

## 2. Nieuw: `stream`

De exporteur schreef `source` al op elk record (`shadowlab-canary` respectievelijk
de naam van de bronapplicatie, hier `demo-app`); de analyse liet dat veld vallen. Nu niet meer.

**`shadowlab/analyze/pipeline.py`** classificeert per record en telt op tot een
batchoordeel (`classify_stream`):

| waarde | betekenis |
|---|---|
| `canary` | alle records zijn canary's — synthetische tekst |
| `productie` | alle records komen uit het shadow-log — echte tekst |
| `gemengd` | allebei in één batch |
| `onbekend` | geen enkel record draagt een bronveld |

Een record telt als canary wanneer zijn bron in `CANARY_SOURCES` staat (`shadowlab-canary`)
**of** wanneer het ground truth in het canary-manifest heeft. Die tweede regel is er voor
canary's van vóór de eigen bronwaarde: die droegen nog de bron van de applicatie en zijn
alleen aan hun manifest te herkennen.

`onbekend` is bewust géén synoniem voor productie. Nul canary-records bewijst niet dat het
om echte tekst gaat — een lege bron bewijst nooit iets.

### Nieuwe velden in `summary-<batch_id>.json`

```json
"stream": "productie",
"stream_counts": { "canary": 0, "productie": 10 },
"sources": { "demo-app": 10 }
```

### Nieuw veld op elke finding in `findings-<batch_id>.jsonl`

```json
"source": "demo-app"
```

Nodig om een gemengde batch per rij te kunnen splitsen.

---

## 3. Wat er in het Markdown-rapport veranderde

### 3.1 Titel en kop

Vóór — beide batches, niet te onderscheiden:

```markdown
# Shadowlab-rapport: shadow-batch-20260201T200000Z

Gegenereerd: 2026-02-01T21:00:00+00:00
Entries geanalyseerd: 10
```

Na:

```markdown
# Shadowlab-rapport: shadow-batch-20260201T200000Z (productie)

Stroom: **Productie** — echte gegevens uit het shadow-log (10 records; bron: demo-app)
Gegenereerd: 2026-02-01T21:00:00+00:00
Entries geanalyseerd: 10
```

De stroom staat zowel in de `<h1>` (zichtbaar in een bestandslijst of een inhoudsopgave)
als op een eigen `Stroom:`-regel direct daaronder. De regelvormen per stroom:

```
Stroom: **Canary** — synthetische testgegevens met ground truth (300 records; bron: shadowlab-canary)
Stroom: **Productie** — echte gegevens uit het shadow-log (10 records; bron: demo-app)
Stroom: **Gemengd** — canary's én productierecords in dezelfde batch (2 canary-records, 1 productierecord; bronnen: demo-app, shadowlab-canary)
Stroom: **Onbekend** — geen bronveld op de records van deze batch (geanalyseerd vóór de stroomkolom)
```

Bij een oude samenvatting die als canary is *afgeleid* staat dat er expliciet bij:
`(afgeleid uit de injecties, geanalyseerd vóór de stroomkolom)`. Een afgeleid label is
niet hetzelfde als een gelezen label.

### 3.2 Sectie 1 — Canary-recall

Bij nul injecties vervallen de drie lege uitsplitsingen (`### Per type`,
`### Per moeilijkheid`, `### Vangnet per laag`) — die bestonden uit één streepje en een
rij nullen, en lieten het rapport eruitzien als een canary-meting die was mislukt. In
plaats daarvan één zin:

> Deze batch bevat geen canaries, dus hier valt geen recall te meten. Het recallcijfer
> over dezelfde nacht staat in het canary-rapport; alles hieronder gaat over de tekst van
> deze batch zelf.

De metriektabel zelf blijft staan, inclusief `| Geïnjecteerde canaries | 0 |` en de
`n.v.t.`-rijen: nul injecties is ook een uitkomst, en bij een canary-batch die niets
injecteerde is dat juist het signaal.

### 3.3 Sectie 2 — Residuals

De kop is nu neutraal (`Niet-canary vondsten: **7**.`) en de duiding staat in een zin
eronder die per stroom verschilt:

- **canary** — "Deze vondsten staan in **synthetische canary-tekst** — geen echte
  persoonsgegevens. […] De echte reviewlijst staat in het productierapport van dezelfde
  nacht."
- **productie** — "Deze vondsten staan in **échte productietekst** — dit is de
  reviewlijst: kandidaat-lekken die een mens moet nalopen."
- **gemengd** — verwijst naar de bronkolom.
- **onbekend** — "[…] Behandel de lijst als productie tot het tegendeel blijkt."

Alleen bij `gemengd` krijgen de tabellen 2a en 2b een extra kolom **bron** (derde kolom,
na `verwerkt`). Bij een enkelvoudige stroom zou die kolom in elke rij hetzelfde zeggen en
een toch al zeven kolommen brede tabel verder oprekken.

---

## 4. Wat er in `trend.jsonl` veranderde

Drie velden erbij per regel:

| veld | betekenis |
|---|---|
| `stream` | `canary` / `productie` / `gemengd` / `onbekend` |
| `canary_records` | aantal canary-records (`null` bij oude samenvattingen) |
| `production_records` | aantal productierecords (`null` bij oude samenvattingen) |

---

## 5. Wat een dashboard hiermee moet doen

1. **Splits op `stream`, niet op `null`-recalls.** De oude heuristiek blijft werken als
   terugval, maar `stream` is nu het gegeven.
2. **Tel `residual_count` nooit over de stromen heen op.** 83 + 5 is geen 88
   kandidaat-lekken; het zijn 5 kandidaat-lekken en 83 observaties over het gedrag van de
   lagen. Twee reeksen, twee assen, of alleen de productiereeks.
3. **Recall komt uitsluitend uit de canary-stroom.** Ongewijzigd, maar nu expliciet
   filterbaar op `stream == "canary"` in plaats van op de aanwezigheid van een getal.
4. **`record_last` blijft de juiste x-as**, niet `timestamp`: het gaat om
   wanneer de redactor de tekst verwerkte, niet om wanneer wij hem analyseerden.
5. **Behandel `onbekend` als een eigen categorie**, niet als productie. Grijs, of buiten
   de reeks.

### Oude batches classificeren

Batches van vóór deze wijziging zijn achteraf te classificeren, maar alleen op bewijs:

- **canary** — `injections_seen > 0` (alleen de canary-runner injecteert), óf request-id's van de
  batch komen voor in een `canary-manifest-*.jsonl`.
- **productie** — nul injecties, geen enkele request-id in enig manifest, én er bestaat een manifest
  van diezelfde nacht. Dat laatste maakt de afwezigheid pas tot bewijs in plaats van een gat in de
  administratie.

### `stream_backfilled`

Een achteraf vastgesteld label is geen gemeten label, en dat blijft zichtbaar. Backfilled
regels dragen `"stream_backfilled": true` en hun rapportkop luidt:

```
Stroom: **Productie** — echte gegevens uit het shadow-log (achteraf vastgesteld uit de canary-manifesten)
```

Regels die de sleutel niet dragen, zijn uit het bronveld gelezen — dat is de normale gang van
zaken en verdient geen `null` in elke toekomstige regel. Een dashboard dat het onderscheid
niet nodig heeft, kan de sleutel negeren.

### Batches zonder bewijs

Geldt geen van beide sporen, dan blijft de batch ongelabeld. `stream_of()` in
`shadowlab/report.py` leidt dan af waar dat hard kan en raadt verder niet:

- injecties > 0 → `canary` (alleen de canary-runner injecteert; dit is bewijs)
- injecties = 0 → `onbekend`

`onbekend` is geen synoniem voor productie: nul injecties bewijst niets.

---

## 6. Waar het in de code staat

| Wat | Waar |
|---|---|
| classificatie + telling | `shadowlab/analyze/pipeline.py` — `CANARY_SOURCES`, `classify_stream`, `analyze_batch` |
| terugval voor oude samenvattingen | `shadowlab/report.py` — `stream_of` |
| kopregel | `shadowlab/report.py` — `stream_header_line` |
| duidingszinnen per stroom | `shadowlab/report.py` — `_RESIDUAL_LEAD` |
| uitsplitsingen van sectie 1 | `shadowlab/report.py` — `_canary_breakdown_lines` |
| trendregel | `shadowlab/report.py` — `trend_row` |
| tests | `tests/shadowlab/test_analyze.py::TestStreamHerkomst`, `tests/shadowlab/test_report.py::TestStroomInHetRapport` e.v. |

Oude rapporten opnieuw genereren kan met `shadowlab report --force`; die krijgen dan de
`onbekend`- of afgeleide `canary`-kop uit §5.
