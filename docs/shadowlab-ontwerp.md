# Shadowlab — ontwerp

Meetinstrument rond het schaduwdraaien van de redactor naast een bronapplicatie. Doel: een
**gemeten, herhaalbare residual leak rate** — niet de claim "de LLM vindt alles", maar "op geseede
ground truth vangen we X%, en dat cijfer trendt zo". Dat is de vorm die een DPO of auditor
accepteert.

> **Stand: 9 augustus 2026.** Dit was oorspronkelijk een ontwerp
> vooraf; sinds de bouw af is beschrijft het de werkelijke opzet. Loopt de code
> vooruit op dit document, dan is dat een bug in het document — het is de plek
> waar de VPS-kant zijn aannames vandaan haalt.
>
> De ops-laag (cron, transport, uitrol) hoort bij een installatie en zit niet in deze
> repo; dit document beschrijft wat die laag moet doen. Voor de vraag of de
> controle-laag een gemist gegeven er betrouwbaar uitpikt — een ander meetpunt dan de
> recall hieronder — `docs/shadowlab-gate-ijkpunt.md`.

## Uitgangspunten

1. **Een detector kan zijn eigen recall niet bewijzen.** Alleen geïnjecteerde canaries met bekende
   ground truth maken de miskans meetbaar — van de redactor én van elke controle-laag erachter.
2. **Geen dossiertekst verlaat de eigen infrastructuur.** Analyse draait volledig lokaal (Mac,
   Ollama). Alleen het experimentele `reid` roept externe modellen aan, en uitsluitend met
   synthetische dossiers.
3. **De Mac is verwerkingsomgeving, dus minimaliseer wat hem raakt.** Primair gaan alleen
   *geredigeerde* teksten over de lijn; die zijn per definitie bijna schoon. `PII_MASTER_KEY`
   blijft op de VPS.
4. **LLM-vondsten zijn pas vondsten na verificatie.** Elke geflagde span moet letterlijk citeerbaar
   zijn uit de brontekst; wat niet substring-matcht is hallucinatie en telt niet.

## Architectuur

```
VPS — de service plus een eigen ops-laag (cron)
─────────────────────────────────────────────────────────────────────────────
  applicatie ──┐
               ├─► redactor (service) ──────► shadow_log (vault.db)
  canary ──────┘                                   │
                                                   ├─► export  (cursor)     canary-stroom
                                                   └─► sample  (grootboek)  productiestroom
                                                            │
                                                            ▼
                                                   publish_to_outbox
                                                            │
                                                            ▼
                                          een outbox-map
                                          alleen hier komt het rsync-account; vault.db
                                          en de master key blijven erbuiten
─────────────────────────────────────────────────────────┬───────────────────
  rsync -e ssh --remove-source-files  (Mac, launchd 21:00)│
─────────────────────────────────────────────────────────▼───────────────────
Mac (24 GB) — ~/shadowlab/inbox
  analyze    laag A  Presidio + eigen recognizers
             laag B  GLiNER-PII
             laag C  Ollama, twee passes
                 │
                 ▼
  span-verificatie ──► findings ──► rapport + trend.jsonl
                 ▲
  het canary-manifest reist mee met de batch en is de ground truth
```

Twee stromen dus, geen één. Ze bestaan naast elkaar omdat ze verschillende
dingen meten: canary's dragen ground truth en leveren daarmee recall,
productierecords hebben die niet maar leveren residuals uit échte tekst. Alleen
productie draaien meet geen recall (nul canary's, alle metrieken
n.v.t.); alleen canary's draaien meet je eigen fantasie.

Alles onder één package `shadowlab/` naast `app/`, met twaalf subcommando's:

| Commando | Draait op | Doet |
|---|---|---|
| `shadowlab canary` | VPS | injecteert synthetische PII via `/v1/pseudonymize`, schrijft het dagmanifest |
| `shadowlab export` | VPS | ontsleutelt shadow-entries → JSONL, incrementeel via een cursor |
| `shadowlab sample` | VPS | per dag gestratificeerde greep uit het shadow-log, via een grootboek |
| `shadowlab analyze` | Mac | drielaagse detectie op een batch, schrijft findings |
| `shadowlab report` | Mac | batchrapport + trend over eerdere batches |
| `shadowlab report-periode` | Mac | perioderapportage uit `trend.jsonl` en het reviewgrootboek, zonder dossierinhoud: directe lekken (vraag A) en herleidbaarheid (vraag B) strikt gescheiden |
| `shadowlab reid` | Mac | meet herleidbaarheid op een synthetische populatie en schrijft alleen het aggregaat naar `reid.jsonl`; zie `herleidbaarheidsmeting-ontwerp.md` |
| `shadowlab prune` | Mac | wist findings/summaries/rapporten ouder dan de bewaartermijn |
| `shadowlab gate-build` | Mac | bevriest canary-records met bekend residual in de ijkset |
| `shadowlab gate-bench` | Mac | draait de ijkset: gate-recall en vals-positieven per record |
| `shadowlab review` | Mac | legt het menselijke oordeel over vondsten vast als precisiemeting |
| `shadowlab decide-score` | Mac | scoort residual-kandidaten met `decide()` en bewaart alleen de verdeling, zodat de kalibratieset de retentie overleeft |

`shadowlab` importeert uit `app/` (recognizers, `Vault`) maar `app/` kent `shadowlab` niet —
de dependency-pijl wijst één kant op. De service zelf verandert niet.

Op de VPS draait dit bij voorkeur niet uit een venv maar containerized: per aanroep een
wegwerp-container met de repo bind-mounted op `/work`. Omdat
`/work` daarmee vooraan in `sys.path` staat, leest het CLI-proces `shadowlab/` én
`app/` uit de repo — beide zijn live zodra `git pull` klaar is. Een rebuild is
voor de service, die `app/` wél uit het image draait.

## VPS-kant

### Canary-runner

Een klein proces dat realistische logregels met bekende synthetische PII door
**dezelfde route** stuurt als echt verkeer: `POST /v1/pseudonymize`, zelfde vault_id-conventie als
de applicatie. Zo meet je de keten zoals hij echt draait, niet een gunstig laboratorium.

Draait nachtelijks als eerste stap van de nachtrun, niet los per kwartier. Ma–za 25 canary's zonder
seed, zodat nieuwe waardencombinaties aan bod komen; zondag 300 met `--seed 42`, dezelfde waarden
als batch 2 en 3, zodat die trendlijn recognizer-wijzigingen meet en niet de toevalligheid van de
steekproef. De volgorde binnen de nacht ligt vast — injecteren vóór exporteren, want de export pakt
alleen wat op dát moment in het shadow-log staat.

Canary-waarden:

- **BSN's**: geldige elfproef, uit de officiële RvIG-testset — nooit toevallig een echt persoon.
- **Namen**: fictief maar Nederlands-realistisch, inclusief lastige vormen (tussenvoegsels,
  samengestelde namen, initialen, naam met regelafbreking erdoorheen, typo-varianten).
- **Adressen**: postcode + huisnummer in vrije tekst, ook zonder straatnaam.
- **IBAN / telefoon / e-mail / polisnummer**: geldige checksums waar van toepassing.

Elke canary wordt ingebed in template-logregels die op het verkeer van de applicatie lijken:
JSON-payloads, stacktraces, vrije-tekstnotities, URL-encoded parameters, en spans die op
chunkgrenzen kunnen vallen. Templates krijgen een moeilijkheidslabel (`plain`, `embedded`,
`mangled`, `rommel`) zodat het rapport recall per moeilijkheidsgraad kan tonen. `rommel`
(sjabloonset v4, 21-09-2026) is vrije gebruikersinvoer — kleine letters, spreektaal, geen
interpunctie — en is tegelijk de enige groep die een **rol** als ground truth draagt, voor de
kalibratie van `pii.rol.v1` ([decide-ontwerp.md](decide-ontwerp.md) §14.1, stap 4).

Het **manifest** (JSONL, één regel per canary-request) legt vast: `request_id` (uit de response),
timestamp, template-id, moeilijkheid, en per geïnjecteerde waarde het type en de exacte string.
Het manifest is zelf de ground truth en bevat dus de onversleutelde canary-waarden — dat is
acceptabel omdat ze synthetisch zijn, maar het bestand reist mee via hetzelfde beveiligde kanaal.

### Export

`shadowlab export` opent `vault.db`, ontsleutelt shadow-entries met de vault-keys
(master key staat er toch al), en schrijft per batch een JSONL:

```json
{"request_id": "req_…", "vault_id": "case_1", "source": "demo-app",
 "timestamp": "…", "spans": [{"start":0,"end":12,"type":"PERSON","layer":"ner","score":0.85}],
 "redacted_text": "…"}
```

Incrementeel via een cursorbestand (laatste geëxporteerde timestamp + request_id), zodat elke run
alleen nieuwe entries pakt. `Vault.fetch_shadow` kent geen cursor en pakt per vault de nieuwste N;
shadowlab heeft daarom eigen queries op dezelfde tabel (`fetch_shadow_since`,
`fetch_shadow_candidates`, `fetch_shadow_by_request_ids`).

De export bevat **alleen geredigeerde tekst**. Originelen blijven in de vault; pas als de analyse
op de Mac iets flagt, zoek je gericht op `request_id` (via `fetch_shadow_by_request_ids` op
de VPS, over SSH): wat er doorheen glipte staat in de geredigeerde tekst van die rij.

### Steekproef

Een cursor werkt voor de canary-stroom, want die is elke nacht vers. Voor
productiedata werkt hij niet: hij loopt één kant op en is na één passage leeg,
terwijl je juist elke nacht ándere records uit de voorraad wilt zien. Vandaar een
tweede mechanisme met een eigen boekhouding — geen cursor maar een grootboek
(`sampled.json`) van al getrokken `request_id`'s, zodat nachtelijke runs vanzelf
door de voorraad roteren.

Gestratificeerd per kalenderdag. Per maand kón niet werken: `SHADOW_RETENTION_DAYS`
staat op 30, dus er staan hooguit twee maandbuckets in het shadow-log en "N per
maand" is in de praktijk "N per nacht" — een vast getal dat niet meeschaalt met
het venster. Per dag telt hetzelfde venster dertig buckets, en is de nachtelijke
capaciteit `per-day × bewaardagen`. Zie ook het punt onder *Beveiliging en AVG*
over hoe die capaciteit zich tot de instroom verhoudt.

Dataminimalisatie zit in de volgorde: de trekking gebeurt op `(request_id, dag)`
zónder decryptie, en pas de gekozen rijen worden ontsleuteld.

### Transport

`rsync -e ssh --remove-source-files` vanaf de Mac (launchd, 21:00): batch-JSONL's en manifest
binnenhalen, bron wissen na geslaagde transfer. Op de Mac: FileVault aan, batches in
`~/shadowlab/inbox/`, en na analyse worden de ruwe batchbestanden gewist — alleen findings en
rapporten (die geen volledige teksten bevatten, enkel geflagde snippets) blijven staan.

Niet rechtstreeks uit `data/shadowlab/`, maar via een tussenstation:
een publicatiestap (`publish_to_outbox`) verplaatst afgeronde artefacten naar een outbox,
waar het rsync-account bij kan. Dat account komt daarmee nooit in de
datamap van de service en dus niet bij `vault.db`. `.part`-bestanden blijven
staan — de exporter hernoemt pas als een batch compleet is — en `cursor.json` en
`sampled.json` blijven op de VPS, want dat is de boekhouding van de stromen.

Het dagmanifest reist mee met de batch van dezelfde nacht. Zou het achterblijven,
dan ziet de analyse nul injecties en wist ze de batch daarna: de meting van die
nacht is dan definitief weg. De Mac slaat daarom alleen manifesten over die de
laatste `MANIFEST_SETTLE_MIN` minuten nog zijn aangeraakt (default 15), in plaats
van de oudere en grovere regel "sla het manifest van vandaag over".

## Mac-kant: drielaagse analyse

Input is de geredigeerde tekst — alles wat daar nog als PII in staat is per definitie een lek
(tokens als `<PERSON_a4f2>` zijn herkenbaar en worden vooraf gemaskeerd zodat lagen er niet over
struikelen).

| Laag | Wat | Waarom |
|---|---|---|
| A | Presidio + de eigen recognizers uit `app/recognizers` (elfproef, postcode, …) | Deterministisch, gratis, 100% van elke batch |
| B | GLiNER-PII (`urchade/gliner_multi_pii-v1`), CPU/MPS | Klein NER-model specifiek voor PII, andere foutmodus dan spaCy — vangt wat laag A qua patroon mist |
| C | Ollama, **twee onafhankelijke passes** met verschillende prompts; de union telt | Vangt context-afhankelijke PII ("de moeder van cliënt woont op nummer 12") die geen enkel patroon ziet |

Laag C in detail: chunks van ~1.500 tekens met 200 overlap, temperature 0, structured output
(JSON: type, exacte geciteerde substring, motivatie). Elke vondst wordt programmatisch
substring-geverifieerd tegen de chunk; mislukt dat, dan vervalt de vondst. Pass 1 prompt is
generiek ("vind alle persoonsgegevens"), pass 2 is typegericht met NL-voorbeelden (BSN-vormen,
tussenvoegsels, postcode-combinaties) — verschillende prompts missen verschillend, de union boost
recall.

**Model bij 24 GB**: `qwen3:14b` is de default (past ruim, redelijk NL), instelbaar
via `SHADOWLAB_OLLAMA_MODEL`. `gemma3:27b` in q4 past
krap — proberen waard als vergelijking, maar de beslissing is empirisch: draai beide tegen
dezelfde canary-batches en laat de recall-cijfers kiezen. Dat is precies waarvoor de canaries
bestaan; geen enkele modelkeuze hoeft op gevoel.

### Findings en review

Per batch één findings-JSONL. Elke finding: request_id, `record_timestamp`, laag/lagen die hem
zagen, type, span, geciteerd snippet, en of het een canary-hit is (match tegen manifest). Drie
categorieën in het rapport:

1. **Canary-recall** — per laag en gecombineerd, uitgesplitst naar type en moeilijkheid. Dit is
   het kerncijfer: recall van de redactor (welke canaries stonden nog in de geredigeerde tekst)
   én recall van de analyse-lagen (welke daarvan vingen wij).
2. **Residuals** — geflagde niet-canary-vondsten: kandidaat-echte-lekken, met snippet, voor
   menselijke review. Review-uitkomst (lek / vals alarm) gaat terug het systeem in als
   precision-meting. Bij meerdere lagen splitst het rapport ze in *2a* (door twee of
   meer lagen bevestigd — de review-shortlist) en *2b* (alles, met een kolom
   overeenstemming). Eén laag betekent één vlakke tabel: overeenstemming zegt daar
   niets. Familierelaties, ziektenamen en briefwendingen halen bij één laag zo vaak
   de lijst dat de echte lekken erin verdrinken; overeenstemming tussen lagen tilt
   ze naar boven.
3. **Disagreements** — spans waar lagen elkaar tegenspreken; de nuttigste review-steekproef,
   want daar zit de onzekerheid.
4. **Redactiebeslissingen** — de andere foutrichting: niet wat er bleef staan, maar wat de
   redactor heeft wéggehaald. Per recognizer hoeveel, van welk type en in welke scorerange, plus
   een reviewtabel met de laagste scores eerst. De data hiervoor (`spans`) zat al sinds de eerste
   export in elke batch en werd tot 18-08-2026 nooit gelezen — over-redactie was daardoor
   onzichtbaar terwijl het bewijs ervoor elke nacht binnenkwam.
5. **Gate-ijkpunt** — de laatste `gate-bench`-run: gate-recall en vals-positieven *per record*,
   per laag en voor de stapel, met betrouwbaarheidsinterval. Dit cijfer komt niet uit de batch
   die je leest; het staat erbij omdat de vraag die volgt op "hoeveel lekte de redactor" altijd
   "en pikken we dat er dan uit" is. Zie [shadowlab-gate-ijkpunt.md](shadowlab-gate-ijkpunt.md).

`record_timestamp` is wanneer de *redactor* dat record verwerkte, niet wanneer wij het
analyseerden. Bij de canary-stroom vallen die samen; bij de steekproef liggen ze dagen uit
elkaar, en dan bepaalt dat verschil of een residual iets zegt over de code die nu draait. De
kolom staat in beide residualtabellen, het bereik van de batch staat als `record_window` in de
samenvatting en als `record_first` / `record_last` in `trend.jsonl`.

Rapport als Markdown per batch plus een trendregel (recall en residual-rate over batches heen) —
dat trendbestand is later het bewijsmateriaal richting een DPO of auditor.

## Metriekdefinities

- **Redactor-recall (strikt)** = volledig schone injecties / geïnjecteerde canaries. Headline-cijfer:
  alleen injecties waarvan géén significant fragment meer lekt tellen als vangst.
- **Substring-recall** (oude definitie) = 1 − (volledige surface-string nog aanwezig als substring /
  injecties). Blijft gerapporteerd en in `trend.jsonl` (`surface_recall` / historisch
  `redactor_recall`) voor continuïteit; is optimistisch bij deels-lekken (bijv. alleen voornaam
  getokeniseerd, of alleen postcode binnen een adres).
- **Deels-lek** = surface weg, maar ≥1 alfanumeriek fragment ≥4 tekens (min tussenv./stopwoorden
  zoals van/der/de/het) nog als heel woord in de geredigeerde tekst. Heuristiek; bovengrens van
  werkelijke lekkage.
- **Analyse-recall** = door lagen gevangen lekken (volledig gemist + deels) / (gemist + deels).
  Meet hoe goed het vangnet is, onafhankelijk van de redactor.
- **Gate-recall** = hard-records waarin een laag het bekende residual raakte / hard-records.
  Per *record*, niet per span: de doorzetbeslissing gaat over een zaak, en een record met twee
  lekken waarvan er één gezien wordt is correct doorgezet. Gemeten op de vaste ijkset, niet op de
  nachtbatch — daar zijn de lekken te schaars voor een uitspraak.
- **Doorzet-recall** = hard-records waarin een laag *iets* vond / hard-records. Altijd ≥
  gate-recall; het verschil is waar de gate het juiste doet om de verkeerde reden.
- **Gate-vals-positief** = schone ijkset-records met een vondst / beoordeelde schone records.
  De prijs van de gate in zaken die onnodig naar een mens gaan. Zonder dit getal zegt gate-recall
  niets: alles doorzetten haalt 100%.
- **Sjabloongeneratie** (`template_set`) = welke versie van de canary-sjabloonset een batch
  injecteerde. Staat in het manifest, de samenvatting en `trend.jsonl`. Verspringt dit nummer, dan
  verspringt de recall om die reden — de seed levert bij een gewijzigde sjabloonlijst een compleet
  andere trekking.
- **Maskervondst** = een laag-vondst waarvan ≥50% uit de ``#``-maskering van de redactor bestaat.
  Telt niet als residual (de waarde is er per definitie uit) maar wordt wél apart geteld als
  `masked_count`: dat aantal zegt iets over de laag, niet over de tekst.
- **Residual leak rate** = bevestigde echte lekken / geanalyseerde entries (na review).
- **Precision** (per laag) = bevestigde lekken / geflagde residuals — bewaakt review-lastdruk.
  Komt uit het verdict-grootboek (`shadowlab review`), niet uit een schatting.
- **Over-redactiegraad** = onterechte redacties / beoordeelde redacties. De prijs van de redactor
  aan de andere kant: tekst die het triagemodel niet meer kan lezen zonder dat daar een
  persoonsgegeven onder zat.
- **Precisie binnen redactie-scope** = bevestigde lekken / beoordeelde vondsten, geteld over
  alleen de typen die de redactor hoort weg te nemen (`REDACTED_TYPES`). LOCATION en DATE_TIME
  worden wél gedetecteerd maar bewust niet geredigeerd; een reviewer die daar "lek" antwoordt
  bedoelt "ja, dat is echt een datum", geen beleidsschending. Ongesplitst tilden die het kopcijfer
  op.
- **Verborgen-lek-aandeel** = door de heuristiek als vals alarm voorspelde vondsten die een mens
  toch als lek beoordeelde, gedeeld door alle besliste voorspellingen. `fp_reason()` in
  `scripts/shadowlab_inspect_misses.py` haalt vondsten uit de dagelijkse review vóór iemand ze
  ziet; dit getal is de enige controle op dat filter.

## Beveiliging en AVG

- Master key en originelen verlaten de VPS nooit; de Mac ziet geredigeerde tekst plus synthetische
  canary-waarden, en gericht opgevraagde originelen alleen bij een bevestigde flag.
- Mac: FileVault, batches gewist na analyse, geen cloud-sync op de shadowlab-map (Time
  Machine/iCloud uitsluiten).
- Ollama draait lokaal zonder uitgaand verkeer; GLiNER-model eenmalig downloaden, daarna offline.
- Shadow log op de VPS blijft een tijdelijk meetinstrument: `SHADOW_RETENTION_DAYS` kort houden,
  en de export-then-delete-cyclus houdt de accumulatie beperkt.
- Die bewaartermijn is tegelijk de horizon van de productiesteekproef, en dat is geen detail: de
  nachtelijke capaciteit is `--per-day × SHADOW_RETENTION_DAYS`. Zakt dat product onder de
  dagelijkse instroom, dan verlopen records voordat een detectielaag ze ooit heeft gezien. De
  `sample`-stap rekent dat elke nacht voor en meldt het op stderr; stratificeren per kalendermaand
  kon het per definitie niet zien, want binnen dertig bewaardagen bestaan er hooguit twee.
- Dit hele construct is een dev-fase-opzet. Het eindmodel draait dezelfde drielaagse
  analyse server-side naast de redactor; het ontwerp houdt de analyzer daarom vrij van
  Mac-specifieke aannames (alles config, geen hardcoded paden).

## Package-structuur

```
shadowlab/
  __main__.py        # subcommando-dispatch
  config.py          # env/TOML: paden, model, endpoints
  canary/
    values.py        # RvIG-test-BSN's, naamlijsten, generators
    templates.py     # logregel-templates met moeilijkheidslabel
    runner.py        # injectie + manifest schrijven
  export.py          # cursor-export uit shadow_log naar JSONL
  sample.py          # per dag gestratificeerde greep, met grootboek
  retention.py       # bewaartermijn op findings/summaries/rapporten
  analyze/
    layer_presidio.py
    layer_gliner.py
    layer_ollama.py  # chunking, dual-pass, span-verificatie
    pipeline.py      # orkestratie, token-maskering, findings
  report.py          # batchrapport + trend
  review.py          # verdict-grootboek: oordelen zonder tekst
  decide_scores.py   # nachtelijke decide()-scores: verdelingen zonder tekst
  deploys.py         # uitrolregister en token_epoch
tests/shadowlab/     # unit- en canary-fixturetests
scripts/             # reviewhulpen op de reviewmachine
```

Dependencies voor laag B (`gliner`) staan in `requirements-gliner.txt` en niet in
`requirements.txt`, zodat het Docker-image van de service er niet van groeit. Laag
C praat over HTTP met een lokale Ollama, via de `httpx` die er toch al is, en
heeft dus geen eigen dependency.

## Fasering — stand

De vijf oorspronkelijke stappen zijn af:

1. ✅ Canary-generator + templates + manifest, met tests (elfproef, geen botsing met echte formaten).
2. ✅ Export met cursor + rsync-recept; end-to-end droogtest met een lokale service-instantie.
3. ✅ Laag A (hergebruik `app`-analyzer) + rapportskelet.
4. ✅ Laag B (GLiNER), laag C (Ollama dual-pass + verificatie).
5. ✅ Trendrapport, review-terugkoppeling, launchd-automatisering.

Daarna bijgekomen, niet voorzien in de oorspronkelijke fasering:

6. ✅ Productiesteekproef naast de canary-stroom (`sample`), omdat een run met
   alleen canary's je eigen fantasie meet en een run met alleen productie geen
   recall oplevert.
7. ✅ Bewaartermijn op het meetmateriaal (`prune`), op batchdatum en niet op
   wijzigingstijd — de rapportstap herschrijft elke run alle rapporten, dus
   `find -mtime` liet juist de bestanden mét snippets nooit verlopen.
8. ✅ Ops-laag onder versiebeheer, in een eigen repo per installatie. Staat hij alleen
   op de server, dan kunnen code en cron uit de pas lopen zonder dat iemand het ziet.

Het verdict-grootboek (`shadowlab review`, `SHADOWLAB_REVIEW_DIR`) legt het menselijke oordeel
vast als *beslissing*, nooit als tekst: request_id, span, type, laag, recognizer, oordeel en
categorie — geen snippet, geen brontekst. Daarom valt het buiten de bewaartermijn en mag het mee
richting FG/DPO. Een `note` met zes of meer opeenvolgende cijfers wordt geweigerd; het bestand is
permanent en deelbaar, en één geplakt nummer sloopt precies de eigenschap waarvoor het bestaat.
Het grootboek is append-only: een herzien oordeel is een nieuwe regel, want de vorige beoordeling
hoort bij het verhaal.

Naast het grootboek staat sinds 22-09-2026 `decide_scores.jsonl` in dezelfde map
(`shadowlab decide-score`, laatste stap van de nachtelijke analyse). Findings vervallen
na dertig dagen, verdicts niet, dus elke meting van `decide()` draaide op een kleinere set dan de
vorige. De nachtrun scoort daarom zelf elke residual-kandidaat uit de productiestromen — ook de al
beoordeelde, want dát is de kalibratieset — en bewaart per kandidaat alleen de kansverdeling
plus de sleutel waarop een verdict koppelt (`batch_id`, `request_id`, `span`) en de meetsleutel
uit `decide-ontwerp.md` §7.1 (schema, model, quantisatie, twee hashes). Geen tekst; de schrijver
weigert dezelfde velden als het grootboek, met een guardtest erop. Een overgeslagen kandidaat
(`skipped`) telt niet als gescoord en komt de volgende nacht terug. Draait `llama-server` niet,
dan schrijft de stap niets en faalt de run zichtbaar met exit 1; de kandidaten blijven staan
zolang hun findings er zijn.

Wat die lus principieel niet meet: je beoordeelt alleen wat een laag vlagde. Een lek dat geen
enkele laag zag komt nooit op het scherm. De lus meet dus **precisie, geen recall** — recall
blijft canary-werk.

Open: de precision-meting draait pas als er structureel gereviewd wordt. Stel
`--per-day` af op een gemeten instroom van minstens een week.

De reviewscripts in `scripts/` en `shadowlab review` tonen echte dossiertekst. Hun uitvoer
hoort nooit in een issue, een pull request, een chat of een AI-sessie.
