# Naslag

API, detectielagen, instellingen en shadowlab. Beginnen doe je met de [README](../README.nl.md);
draaien op een server staat in [uitrol-voorbeeld.md](uitrol-voorbeeld.md).

> **Callers met een `entity_types`-allowlist moeten `ADDRESS` zelf toevoegen.** Het type bestaat sinds 08-08-2026; een request dat expliciet opsomt welke types het wil, krijgt straatnamen anders nog steeds ongeredigeerd terug. Dat is precies het lek dat dit type moest dichten.

> **Werk je aan de annotatielaag of aan `decide()`?** De annotatielaag is ontworpen en nog niet
> gebouwd; van `decide()` staat stap 1 t/m 4 er (`decide/`, `schemas/`), de kalibratie nog niet. Lees
> [`docs/annotatielaag-en-rag-keten.md`](annotatielaag-en-rag-keten.md) (lokaal model als extra
> spanbron, en waar in een RAG-keten geredigeerd wordt) en
> [`docs/decide-ontwerp.md`](decide-ontwerp.md) (getypeerde, gekalibreerde keuzes uit een
> gesloten verzameling; de rolclassificatie is de eerste afnemer, bouwvolgorde in §14).
> [`CLAUDE.md`](../CLAUDE.md) heeft de werkafspraken en de volledige documentindex.

## Detectielagen

Drie lagen leveren kandidaat-spans, in strikte prioriteitsvolgorde:

| Prioriteit | Laag | Bron | Aard |
|---|---|---|---|
| 1 | `manifest` | `known_entities` uit het request | Deterministisch — de caller *weet* dat dit PII is |
| 2 | `regex` | Presidio PatternRecognizers (BSN, IBAN, e-mail, …) | Deterministisch, maar gevonden i.p.v. opgegeven |
| 3 | `ner` | spaCy `nl_core_news_lg` | Probabilistisch |

Bij overlap wint de **laag** eerst, de score pas daarna. Dat is de hele reden voor deze volgorde: een lange, vage NER-span mag nooit een precieze manifest-treffer opslokken en zo een bekende naam laten staan. Elke span in de response draagt een `layer`-veld, zodat je ziet welke laag wat pakte.

### BSN vs. RSIN

Een BSN en een RSIN zijn allebei negen cijfers achter dezelfde elfproef, dus het nummer zélf kan ze nooit onderscheiden — alleen de context eromheen. Daarom mag de elfproef in deze twee recognizers alleen *afwijzen*: bij een geldig nummer geeft `validate_result()` bewust `None` terug ("geen oordeel"), waarna de pattern-score plus Presidio's context-boost beslissen.

Dit is niet vrijblijvend: `True` teruggeven zet de score op `MAX_SCORE`, waardoor beide op 1.00 uitkomen en de winnaar willekeurig wordt. Precies zo kwam `BSN 999990111` ooit als `NL_RSIN` uit de service.

| Tekst | NL_BSN | NL_RSIN | Uitkomst |
|---|---|---|---|
| `BSN 999990111` | 0.75 | 0.20 | `NL_BSN` |
| `RSIN 999990111` | 0.40 | 0.55 | `NL_RSIN` |
| `999990111` | 0.40 | 0.20 | `NL_BSN` — een kaal elfproef-nummer is eerder een burger |

spaCy leest die cijfers overigens óók als `DATE_TIME` (0.85), hoger dan de BSN op 0.75. Dat het tóch een BSN blijft, komt puur doordat de `regex`-laag van de `ner`-laag wint, ongeacht score.

Kandidaten onder `PII_SCORE_THRESHOLD` (default `0.4`) worden weggefilterd vóór redactie. Kale KvK/RSIN-treffers (base 0.20) vallen daardoor weg tenzij context de score optilt; een kale elfproef-BSN (0.40) blijft wel staan.

### Adressen (`ADDRESS`)

Tot 08-08-2026 was er geen adresrecognizer. Een adres leverde twee losse spans op — `NL_POSTCODE` uit een regex en `LOCATION` uit spaCy — en de straatnaam plus het huisnummer bleven staan. Shadowlab mat dat als 135 gedeeltelijke lekken op rij, elke keer de straat.

`DutchStreetAddressRecognizer` gebruikt de **postcode als anker**: een Nederlandse postcode is eenduidig genoeg dat "hoofdletterwoord + huisnummer" er vlak voor een adres is, wat dat woord ook is. Daardoor is er geen straatnamenlijst nodig, is er geen dekkingsgat voor onbekende straten, en levert het één span op in plaats van drie — dus ook niets ertussen dat nog kan lekken. Voor adressen zónder postcode valt de recognizer terug op een suffixlijst (`-straat`, `-laan`, `-dreef`, …) met een lagere score.

De score van 0.9 is dragend, niet cosmetisch: `_candidate_sort_key` weegt score vóór lengte, en een `NL_POSTCODE` met context-boost haalt 0.85. Daaronder wint de postcode de overlap en wordt het adres eromheen bijgesneden.

### Naam-uitbreiding, labelregel- en URL-herscan, regelgrensknip

Deze passes vullen aan of corrigeren wat spaCy structureel fout doet. Ze staan allemaal standaard aan:

| Schakelaar | Wat het doet |
|---|---|
| `PII_CAPS_RESCAN_ENABLED` | Zet reeksen in hoofdletters in een kopie om naar gewone schrijfwijze en laat spaCy er nog een keer naar kijken (`DE HEER VAN BERKHOUT`). |
| `PII_INITIALS_RESCAN_ENABLED` | Vervangt initialen in een kopie door een voornaam van dezelfde lengte, waarna spaCy de naam wel herkent (`Betreft: W.V. Williamson`). |
| `PII_NAME_EXTEND_ENABLED` | Breidt een `PERSON`-span naar rechts uit over tussenvoegsels en aansluitende hoofdletterwoorden. spaCy levert op "mevrouw Ilse de Veenuhizen" namelijk `PERSON 'Ilse de'` — het tussenvoegsel zit er al in, de achternaam niet. |
| `PII_LABEL_RESCAN_ENABLED` | Maakt een naam achter een vast label aan het begin van een regel (`Verificatie door:`, `Behandelaar:`, gesloten lijst) tot `PERSON`. spaCy geeft zo'n naam vaak een label dat Presidio negeert (`ORG`, `WORK_OF_ART`). De span stopt aan het einde van de regel; afdelingen en specialismen (`Cardiologie`, `Huisarts`) worden overgeslagen. Ontwerp: `docs/labelregel-namen-ontwerp.md`. Sinds `samengestelde-namen-ontwerp.md` §4.3 ook `Patiënt:`, `Cliënt:` en `Voor:`, en ook aan het begin van een zin. |
| `PII_SALUTATION_RESCAN_ENABLED` | Maakt een naam direct achter `Mevrouw`, `Mw.`, `Dhr.` of `De heer` tot `PERSON`, ook met initialen zonder punten in kapitalen (`Mevrouw HMT VEENHUIZEN, Huisarts`). Die vorm lekte in productie: `initials_rescan` kent alleen initialen mét punten, en `caps_rescan` maakt er `ORG` van. Ontwerp: `docs/samengestelde-namen-ontwerp.md` §4.3. |
| `PII_FIELD_RESCAN_ENABLED` | Maakt een naam als waarde van een JSON- of logfmt-veld met een sleutel uit een gesloten lijst (`"client": "…"`, `naam="…"`) tot `PERSON`. In logfmt vond spaCy zelfs `Esmee de Vries` niet. De span blijft binnen de aanhalingstekens. Ontwerp: `docs/samengestelde-namen-ontwerp.md` §4.2. |
| `PII_LOWER_RESCAN_ENABLED` | Spiegelbeeld van de hoofdletter-herscan: een kleingeschreven voornaam uit `app/resources/voornamen.txt` en wat erop volgt krijgt in een kopie hoofdletters, waarna spaCy er nog een keer overheen gaat (`sanne sterrenburg`). De reeks stopt bij een gangbaar woord (`sanne heeft koorts`). Tweede spaCy-ronde alleen als er zo'n voornaam staat. Ontwerp: `docs/samengestelde-namen-ontwerp.md` §4.4. |
| `PII_NAME_EXTEND_LEFT_ENABLED` | Verlengt een `PERSON`-span die met een koppeltekenachternaam begint met de voornaam links ervan, als die in de voornamenlijst staat. spaCy labelt in `cliënt Esmee Zwiersen-Molenkamp` alleen de achternaam. Ontwerp: §4.1 van hetzelfde document. |
| `PII_LINE_TRIM_ENABLED` | Knipt een NER-span die op een labelregel begint af aan het regeleinde (alleen bij de eerste negen labels, `TRIM_LABELS`; niet bij `Patiënt:`, `Cliënt:` en `Voor:`), tenzij de volgende regel alleen een naam is (`Femke\nZwiersen`). Zonder knip nam `name_extend` de medische regel eronder mee (`Kunstmatige beademing ja`, 280 van 300 gemeten). De enige stap die spans korter maakt: hij faalt open en markeert wat hij knipt. Ontwerp: `docs/regelgrens-overredactie-ontwerp.md`. |
| `PII_URLDECODE_RESCAN_ENABLED` | Herscant een lengte-behoudende kopie waarin `%20` en `+` weer woordgrenzen zijn, zodat `?name=Yvonne%20van%20Wildeboer` alsnog een naam is. |

De uitbreiding is **positioneel, niet lexicaal**: ze vraagt niet "ken ik deze achternaam?" maar "staat hier een hoofdletterwoord achter?". Daardoor lost ze verschrijvingen (`Veenuhizen`) en over regels afgebroken namen gratis mee op, zonder woordenlijst.

Al deze passes erven bewust de `ner`-prioriteit: de uitbreiding is positioneel geraden en mag nooit een echte patroonmatch overrulen. Dat vergt een regel in `_NER_RECOGNIZERS` in `pseudonymizer.py`, want `_from_analyzer` classificeert elke onbekende recognizer-naam als `regex`.

### Optionele GLiNER NER-laag

Naast spaCy kun je een tweede statistische NER aanzetten via [GLiNER](https://github.com/urchade/GLiNER) (`urchade/gliner_multi_pii-v1`). Die vult gaten die spaCy mist (adressen, sommige namen, gesplitste BSN/postcodes) en deelt de `ner`-prioriteitslaag met spaCy.

In Docker: zet in `.env` `WITH_GLINER=true` en bouw opnieuw. Buiten Docker:

```bash
pip install -r requirements-gliner.txt   # trekt o.a. torch binnen
# in .env:
PII_GLINER_ENABLED=true
PII_GLINER_THRESHOLD=0.6                 # optioneel; default 0.6
PII_GLINER_MODEL=urchade/gliner_multi_pii-v1
```

Eerste start downloadt het model (~600 MB) naar de Hugging Face-cache; daarna blijft het lokaal. Op CPU is de extra latency orde van grootte **honderden ms tot enkele seconden per zin** (afhankelijk van tekstlengte en hardware) — niet gratis, dus default uit. Het Docker-image blijft torch-vrij zolang `WITH_GLINER` niet op `true` staat.

We mappen géén GLiNER-label `location` (steden dekt spaCy al; ziekenhuisnamen als UMCG werden vals als location gemarkeerd) en filteren na afloop een denylist van voornaamwoorden en rollen (`ik`, `huisarts`, `cliënt`, …) omdat die ondanks de 0.6-drempel nog hoog scoren.

Gated integratie-/corpus-tests: `PII_GLINER_TESTS=1 pytest -m gliner` (of de volledige suite met `PII_GLINER_TESTS=1`).

## Stack

- Python 3.12 + FastAPI + Uvicorn
- Microsoft Presidio (`presidio-analyzer`, `presidio-anonymizer`)
- spaCy met `nl_core_news_lg` voor NL NER
- Optioneel: GLiNER (`requirements-gliner.txt`, `PII_GLINER_ENABLED`)
- SQLite + Fernet + HKDF voor de vault
- Docker / docker-compose voor deploy

## API

Alle `/v1`-endpoints vereisen header `X-PII-Token: $PII_TOKEN`. `/healthz` en `/readyz` niet.

### `POST /v1/pseudonymize`

Detecteert PII en vervangt door deterministische tokens, opgeslagen in de vault.

```bash
curl -X POST http://127.0.0.1:8000/v1/pseudonymize \
  -H "X-PII-Token: $PII_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "text": "Mijn naam is Jan Jansen, BSN 999990111",
    "vault_id": "user_42",
    "context": {"source": "smoke"}
  }'
```

Response:
```json
{
  "redacted_text": "Mijn naam is <PERSON_a4f2c1>, BSN <NL_BSN_9c1e07>",
  "spans": [...],
  "vault_id": "user_42",
  "request_id": "req_..."
}
```

#### `known_entities` — de manifest-laag

Kent de aanroepende applicatie de partijen al (dossierpartijen, cliëntnamen, wederpartijen)? Stuur ze mee. Die kennis is beter dan wat welke recognizer ook kan afleiden, dus deze treffers winnen van elke andere laag.

```json
{
  "text": "Verweerder Woonwinkel De Boer betwist dat BOER is gehoord.",
  "vault_id": "case_1",
  "known_entities": [
    {
      "type": "PERSON",
      "values": ["J. de Boer", "De Boer", "BOER"],
      "canonical": "J. de Boer"
    }
  ]
}
```

Eén entry = één echte entiteit, met al zijn aliassen. Alle aliassen delen **één token** (afgeleid van `canonical`, of anders van de eerste alias), zodat een LLM stroomafwaarts één coherente partij ziet in plaats van drie vreemden. Aliassen matchen hele woorden, hoofdletterongevoelig, en tolereren een regelafbreking middenin een naam. Aliassen korter dan twee tekens worden genegeerd — een losse initiaal matcht de halve tekst.

Let op bij `/v1/depseudonymize`: manifest-hits herstellen naar hun **canonieke** vorm, niet naar de oorspronkelijke schrijfwijze. `BOER` wordt dus `J. de Boer`. Voor de LLM-flow (redact → prompt → antwoord → restore) is dat gewenst; wil je een brondocument byte-exact terugkrijgen, gebruik dan geen manifest voor dat verzoek.

Het veld is optioneel en de service slaat het niet op — het manifest is zelf PII, en blijft zo eigendom van het bronproject.

#### `entity_types` en `excluded_entity_types` — welke PII-types meedoen

`entity_types` is een allow-list: alleen deze types worden gezocht (default: alles). `excluded_entity_types`
is een deny-list die ná de allow-list wordt toegepast — nuttig wanneer een aanroeper zeker weet dat een
bepaald type **structureel onmogelijk** in een veld kan voorkomen. Onbekende of verkeerd gespelde namen
worden genegeerd, niet geweigerd — een typo heeft dan simpelweg geen effect in plaats van dat de hele
request faalt.

```bash
curl -X POST http://127.0.0.1:8000/v1/pseudonymize \
  -H "X-PII-Token: $PII_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "text": "Paracetamol 1000mg per dag.",
    "vault_id": "case_1",
    "excluded_entity_types": ["CRYPTO"]
  }'
```

Gebruik dit mechanisme niet als workaround voor een recognizer die zelf te los matcht — dat kost recall op
elders wél geldige waarden van hetzelfde type. `NL_POSTCODE` matchte bijvoorbeeld ooit vals op doseringen
("1000mg") en jaartallen ("1978 en"); dat is inmiddels bij de bron opgelost in
`DutchPostcodeRecognizer.validate_result()` (een denylist op het gematchte letterpaar), niet via uitsluiting
van het hele type per veld — anders was een écht adres in diezelfde tekst ook niet meer geredigeerd.

### `POST /v1/depseudonymize`

Zet tokens terug naar originele waarden.

### `POST /v1/analyze`

Detecteert PII zonder vault-mutatie.

### Verificatie (`POST /v1/verify`)

Onafhankelijke restlek-scan als poort vóór LLM-triage: de caller stuurt
**al geredigeerde** tekst, en de service zoekt residuale PII met een
*andere* detector dan de redactor.

Herschannen met dezelfde engine die de redactie deed is een tautologie —
deterministisch vindt die niets nieuws. Daarom draait `/v1/verify` altijd
standalone GLiNER (gecalibreerde service-mapping, drempel
`PII_VERIFY_THRESHOLD`, default 0.6), ongeacht of `PII_GLINER_ENABLED` voor
redactie aan staat. Pseudonymisatie-tokens (`<PERSON_…>`) worden eerst met
zelfde-lengte `#` gemaskeerd zodat ze geen vals alarm geven.

```bash
curl -X POST http://127.0.0.1:8000/v1/verify \
  -H "X-PII-Token: $PII_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"text": "Cliënt <PERSON_a4f2c1> woont op Kerkstraat 8."}'
```

Response (offsets only — geen snippet-tekst):

```json
{
  "status": "suspect",
  "suspicions": [{"start": 32, "end": 44, "type": "ADDRESS", "score": 0.91}],
  "filtered": 0,
  "request_id": "req_..."
}
```

**Relatiewoordfilter** (`PII_VERIFY_RELATION_FILTER_ENABLED`, standaard uit): laat
PERSON-vermoedens vallen die alleen uit een relatiewoord bestaan ("mijn man", "moeder van
mij"), mits het woord erna aantoonbaar geen naam is. Het aantal weggevallen vermoedens
staat in `filtered` en in de logregel. Zie `docs/verify-relatiewoord-filter-ontwerp.md`
voor de regels en voor de meting die vóór het aanzetten nodig is.

`status` is `"suspect"` als `suspicions` niet leeg is, anders `"clean"`. Geen
vault-mutatie, geen shadow log. Vereist het optionele `gliner`-pakket
(in Docker: `WITH_GLINER=true` en opnieuw bouwen); zonder dat pakket → HTTP 503.
`/readyz` blijft ongewijzigd (verify is een optionele capability). Eerste
aanroep downloadt ~600 MB model (HF-cache), daarna process-cache.

**Beoogde inzet:** redactie blijft spaCy+regex (`PII_GLINER_ENABLED`
uit); verify = GLiNER als second opinion vóór LLM-triage.

### `GET /healthz`, `GET /readyz`

Liveness en readiness checks.

## Vault

Mappings staan in `/data/vault.db` (SQLite, op host-volume gemount). Per `vault_id` wordt een unieke key afgeleid via HKDF uit `PII_MASTER_KEY`. Verlies je de master key, dan zijn alle vaults verloren — bewaar hem in een password manager.

Een token is zes hexcijfers lang. Botst het met dat van een andere waarde in dezelfde kluis, dan
krijgt de latere waarde een langer token. De kluis draait in WAL-modus met `synchronous=NORMAL`: bij
stroomuitval kunnen de laatste mappings verloren gaan.

**De service ruimt niet uit zichzelf op.** `VAULT_RETENTION_DAYS` (default 90, gerekend vanaf het
laatste gebruik) en `SHADOW_RETENTION_DAYS` (default 30) gelden pas als je dit commando dagelijks
inplant. `0` betekent nooit opruimen.

```bash
docker compose exec -T pii-poort python -m app.opruimen
```

## Shadow log (droogdraaien)

Wil je meten wat de redactor in de praktijk mist, zet dan `SHADOW_LOG_ENABLED=true`. Per request wordt dan de **geredigeerde** tekst plus de laag-attributie per span vastgelegd in `shadow_log`.

Dit bestaat omdat het gewone audit-log alleen telt wát er gepakt is. Het kan per definitie niet laten zien wat er *gemist* is — daarvoor moet je naar de output kijken.

Uitlezen (ontsleutelt met de vault-key):

```python
from app.vault import Vault, VaultConfig
for entry in Vault(VaultConfig.from_env()).fetch_shadow("case_1", limit=50):
    print(entry["timestamp"], entry["redacted_text"])
```

⚠️ **Dit log is opzettelijk een PII-oppervlak.** Elke naam die een laag mist, staat er letterlijk in — dat is precies het doel. De tekst wordt versleuteld met dezelfde per-vault key als de mappings, maar:

- laat het niet permanent aanstaan; het is een meetinstrument, geen audit-trail
- `SHADOW_RETENTION_DAYS` (default 30) begrenst de bewaartermijn, maar alleen als `python -m app.opruimen` dagelijks draait
- verlies van `PII_MASTER_KEY` maakt ook dit log onleesbaar

Default is uit.

## Shadowlab

De meetopstelling verdeelt het werk over twee machines. De server injecteert canary's, exporteert en
trekt de steekproef; een aparte reviewmachine analyseert lokaal en maakt de rapporten. De ops-laag
eromheen (cron, transport, uitrol) hoort bij je eigen installatie en zit niet in deze repo.

> **De uitvoer van `shadowlab review` en van de reviewscripts in `scripts/` is echte dossiertekst.**
> Plak die nooit in een issue, pull request of chat, en draai ze niet in een AI-sessie.

Meetinstrument rond het schaduwdraaien (canary-injectie, export, lokale drielaagse analyse) —
zie `docs/shadowlab-ontwerp.md`. Alle fasen uit dat ontwerp zijn gebouwd; de precision-meting vraagt nog structurele review.

### Canary-campagne (server → reviewmachine)

Een exportbatch bevat geredigeerde tekst; een gemiste naam staat er per definitie nog in.
Gefilterde export is daarom de makkelijke default: alleen synthetische rijen verlaten de VPS.

```bash
# VPS: herhaalbare canary-campagne (--seed = exact dezelfde waarden bij een
# tweede meting na een recognizer-wijziging)
python -m shadowlab canary --count 300 --seed 42
python -m shadowlab export --vault-id shadowlab
# rsync alleen de synthetische subdir, bijv. data/shadowlab/export/vault-shadowlab/

# Mac: analyse + rapport
python -m shadowlab analyze --layers presidio,gliner,ollama
python -m shadowlab report
```

Zonder filter of `--all` weigert `export` (exit 2): ongefilterde export bevat echte
casustekst. Deliberate full export:

```bash
python -m shadowlab export --all   # alle shadow-entries → data/shadowlab/export/
```

Gefilterde streams schrijven naar een eigen submap + eigen `cursor.json`
(`vault-<id>`, `source-<naam>`, of `vault-<id>_source-<naam>`), zodat canary-export de
cursor van `--all` niet opslokt. Unfiltered schrijft naar de root met een root-cursor.

```bash
python -m shadowlab canary --count 25            # injecteert via /v1/pseudonymize
python -m shadowlab canary --count 5 --dry-run   # alleen renderen + manifest
python -m shadowlab export --vault-id shadowlab  # VPS: alleen canary-vault → JSONL
```

Ground truth per request komt in `data/shadowlab/canary-manifest-YYYYMMDD.jsonl`, gekoppeld
via `request_id` aan het shadow log. `export` is incrementeel (per-stream cursor) en
schrijft batches atomisch, dus rsync kan nooit een half bestand meepakken. Haal het
manifest van vandaag pas op als de canary-run klaar is; hij appent er nog aan. Canaries
gebruiken default `SHADOWLAB_SOURCE=shadowlab-canary`.

### De cijfers uit de README narekenen

De README noemt 1746 schone waarden op 1755. Dat zijn drie runs met vaste seeds, tegen een service met
de standaardinstellingen en het shadow log aan. Seed 42 is bewust niet gebruikt: op die set is de
redactor afgesteld.

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && python -m spacy download nl_core_news_lg

export PII_TOKEN=$(openssl rand -hex 32) PII_MASTER_KEY=$(openssl rand -base64 32)
export VAULT_DB_PATH=data/meting.db SHADOW_LOG_ENABLED=true PII_ENDPOINT=http://127.0.0.1:8017
uvicorn app.main:app --port 8017 --log-level warning &

for seed in 101 102 103; do python -m shadowlab canary --count 300 --seed $seed; done
python -m shadowlab export --vault-id shadowlab
python -m shadowlab analyze \
  --batch data/shadowlab/export/vault-shadowlab/shadow-batch-*.jsonl \
  --manifest data/shadowlab/canary-manifest-*.jsonl
python -m shadowlab report    # het rapport staat in data/shadowlab/reports/
```

"Schoon" betekent dat er ook geen woorddeel van vier letters of meer is blijven staan. De 97 waarden
die juist zichtbaar moeten blijven, zoals jaartallen in een tijdlijn, tellen niet mee.

### Analyze & report (Mac)

Na rsync staan batches in de inbox. Laag A hergebruikt de service-analyzer (Presidio + NL
recognizers + `PII_SCORE_THRESHOLD`). Laag B (GLiNER standalone) en laag C (Ollama dual-pass)
zitten in dezelfde registry maar staan **niet** in de default: default-runs blijven
dependency-light (geen torch, geen lokaal LLM); zet B/C expliciet aan.

```bash
# Alle shadow-batch-*.jsonl in de inbox; manifest uit SHADOWLAB_MANIFEST_DIR
# Default: alleen laag A (Presidio)
python -m shadowlab analyze

# Expliciete batch + manifest; alleen Presidio (default)
python -m shadowlab analyze \
  --batch data/shadowlab/inbox/shadow-batch-20260716T100000Z.jsonl \
  --manifest data/shadowlab/canary-manifest-20260716.jsonl

# Laag B erbij (vereist `pip install -r requirements-gliner.txt` + HF-cache)
python -m shadowlab analyze --layers presidio,gliner

# Laag C erbij (lokaal Ollama; dual-pass + substring-verificatie)
python -m shadowlab analyze --layers presidio,gliner,ollama

# Markdown-rapporten + trendregel (idempotent; --force overschrijft trend per batch-id)
python -m shadowlab report
python -m shadowlab report --findings data/shadowlab/findings --force
```

Paden (env, defaults tussen haakjes): `SHADOWLAB_INBOX_DIR` (`data/shadowlab/inbox`),
`SHADOWLAB_FINDINGS_DIR` (`data/shadowlab/findings`), `SHADOWLAB_REPORT_DIR`
(`data/shadowlab/reports`), `SHADOWLAB_MANIFEST_DIR` (`data/shadowlab`). Geen `PII_TOKEN`
nodig voor analyze/report.

Laag C (Ollama): `SHADOWLAB_OLLAMA_URL` (`http://localhost:11434`),
`SHADOWLAB_OLLAMA_MODEL` (`qwen3:14b`), `SHADOWLAB_OLLAMA_TIMEOUT` (`120` seconden per request).
Gated real-model test: `SHADOWLAB_OLLAMA_TESTS=1 pytest -m ollama`.

Per batch: `findings-<batchstem>.jsonl` + `summary-<batchstem>.json`, daarna
`report-<batchstem>.md` en één regel in `trend.jsonl` (redactor-/analyse-recall,
residual-count). Zonder manifest meet je alleen residuals op echt verkeer.

### Herleidbaarheidsmeting (experimenteel)

Vraag B van de perioderapportage: blijft wat de redactor laat staan herleidbaar tot de cliënt? De
meting draait op een synthetische populatie, met grok en codex als blinde meetlat via de lokale
CLI. Ontwerp: `docs/herleidbaarheidsmeting-ontwerp.md`. Deze meting wordt niet verder ontwikkeld en
kost API-tegoed.

```bash
# 0. Na een update van grok of codex: de kanarieproef (de meetlat mag de schijf niet lezen)
SHADOWLAB_REID_TESTS=1 pytest -m reid tests/shadowlab/test_reid_meetlat_live.py

# 1. Droog: populatie, dossiers en redactie, geen modelaanroep, schrijft niets
python -m shadowlab reid --droog --redact-date-time uit \
  --achtergrondkennis "<set uit de DPIA>"

# 2. Echt: 2 × --n modelaanroepen; schrijft één regel naar reid.jsonl
python -m shadowlab reid --redact-date-time uit --achtergrondkennis "<set uit de DPIA>"

# 3. Rapport: vraag B leest de laatste volledige run in de periode
python -m shadowlab report-periode --van 2026-10-01 --tot 2026-12-31
```

- `--redact-date-time` is verplicht en wint van `.env`. Neem de waarde waarmee de
  productieservice draait; de compose-default is `true`.
- `--achtergrondkennis` is verplicht: dat is het aanvallersmodel, en het hoort in de DPIA.
- Exitcode 1 betekent een onvolledige meting: een model viel uit (login verlopen, timeout). Het
  record is dan wel geschreven, met `volledig: false`, en het rapport noemt het een ondergrens.
  Kijk in de log welke reden het was.
- Kosten bij de default `--n 500`: 1000 aanroepen. Grok kostte op 28-09 ~$0,015 per aanroep;
  codex meldt geen kosten. Een droge run kost niets.
- Instellingen: `SHADOWLAB_REID_GROK_MODEL` (`grok-4.7`), `SHADOWLAB_REID_CODEX_MODEL`
  (`gpt-5.6-sol`), `SHADOWLAB_REID_GROK_BIN`, `SHADOWLAB_REID_CODEX_BIN`,
  `SHADOWLAB_REID_TIMEOUT` (`300` seconden per aanroep). De geteste CLI-versies staan in
  `requirements-reid.txt`.

## Tests

```bash
pip install -r requirements-dev.txt
python -m spacy download nl_core_news_lg
pytest tests/
```

### Golden corpus (`tests/corpus`)

Hand-annotated NL regression gate for recognizer changes (not the manifest layer).
Each record in `golden_nl.jsonl` embeds markers: `[[TYPE:value]]` / `[[TYPE?:value]]`
(positives; `?` = known miss) and `[[!TYPE:value]]` / `[[!*:value]]` (negatives; optional
`?` = known issue). Gated markers fail the suite when they miss/leak; known-issue markers
only appear in `baseline_report.md`. **Demotion rule:** if today's engine fails a gated
marker, consciously add `?` to that marker (never rewrite the text, never demote silently).

```bash
.venv/bin/python -m pytest tests/corpus/ -q
```
