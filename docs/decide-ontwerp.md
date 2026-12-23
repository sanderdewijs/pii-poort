# decide() — getypeerde, gekalibreerde beslissingen als losse laag

Ontwerp voor een klein lokaal pakket dat één ding doet: een vraag met een **vooraf bekende
antwoordverzameling** beantwoorden in één forward pass, met een kans die je mag gebruiken als kans.
Eerste afnemer is de rolclassificatie uit `annotatielaag-en-rag-keten.md` §4.4.

> **Stand: 21 september 2026. Stap 1 t/m 4 van §14.1 zijn gebouwd; de rest is nog ontwerp.**
> Er staat code in `decide/` (config, schema, backend, core), een beslisschema in
> `schemas/pii.rol.v1.toml` met zijn promptsjabloon, en zeven `rommel`-canary's met rollen als
> ground truth. Wat nog niet bestaat: de kalibratie (stap 5), de drempelcurve (stap 6) en de
> koppeling aan de annotatielaag (stap 7) — §6, §9 en §10 beschrijven dus nog gedrag dat er
> niet is. Het pakket blijft in deze repo tot stap 7 (§14.5). Guardtests staan in
> `tests/test_decide_contract.py`, in de stijl van `tests/test_docs_current.py`.
> Verwante documenten:
> `docs/annotatielaag-en-rag-keten.md` (de laag die dit als eerste gebruikt, §4.3–§4.7),
> `docs/schemalaag-ontwerp.md` (§9, §16.5 rollen in het type),
> `docs/learnings-pii-redactie.md` (§1.1 routering, §1.4 onafhankelijke verificatie).

## 1. Aanleiding

TypeSafe AI bracht in september 2026 "Jev" uit: een gehost model dat geen tekst genereert maar een
getypeerde keuze met een kans teruggeeft. Onder de marketing zit een oude techniek. Een causaal
taalmodel produceert bij de eerste te genereren positie één vector met een logit per
vocabulairetoken.
Wie de antwoorden vooraf kent, leest alleen de logits van die antwoorden en legt daar een softmax
over. Geen decode-lus, geen JSON, geen parser. Dat is het hele mechanisme, het is lokaal
reproduceerbaar, en de referentie-uitwerking (Chawla, 20 september 2026) is een POST naar
`/v1/score`.

Wat níet meekomt is het deel waar TypeSafe zijn geld mee verdient: de training die zorgt dat 0,91
ook betekent dat het in 91% van de gevallen klopt. Dat moeten we zelf doen, op onze eigen data. §6.

Twee dingen maken dit relevant voor dit project.

**Het past exact op één onopgeloste vraag.** §4.4 van `annotatielaag-en-rag-keten.md` legt een
*gesloten* rolwoordenlijst vast — `CLIENT`, `WEDERPARTIJ`, `GEMACHTIGDE`, `GETUIGE`, `DERDE` — en
laat het generatieve annotatiemodel die rol vrij invullen, met "alles daarbuiten valt terug op
`PERSON`" als vangnet en `dropped_unknown_role` als teller. Een gesloten verzameling met een
terugvalwaarde is letterlijk de vorm die scoring aankan. Het verschil is niet cosmetisch: bij
scoring kán het model geen rol buiten de lijst noemen, want die rol heeft geen logit om te lezen.
`dropped_unknown_role` wordt per constructie 0.

**Het levert iets wat het huidige ontwerp niet heeft: twijfel.** Vandaag is een rol goed of fout,
zonder tussenvorm. Een gekalibreerde kans maakt uitgangspunt 5 van de annotatielaag ("ontwerp voor
routering, niet voor 100%") ook op rolniveau uitvoerbaar: onder de drempel geen rol, gewoon
`PERSON`. Dat is de veilige terugval, en die kost niets aan redactiekracht — een `PERSON`-token
redigeert even hard als een `CLIENT`-token, het draagt alleen minder betekenis over de grens.

## 2. Wat decide() is, en wat het niet is

Vier operaties. Render de prompt met de chat template van het model, laat het model één forward pass
doen over die prompt, lees de logits op de posities van de labeltokens, normaliseer met een softmax
die beperkt is tot díe posities.

Wat er daarna uitkomt is een verdeling over de aangeboden antwoorden. Niet over het vocabulaire,
niet
over de werkelijkheid.

Wat decide() **niet** doet, en waar geen uitzondering op komt:

| Niet | Waarom |
|---|---|
| Spans of waarden uit tekst halen | De antwoordverzameling moet vooraf bekend zijn; een span is dat niet |
| Tekst produceren, normaliseren of corrigeren | Er wordt niets gedecodeerd; zie ook annotatielaag §4.2 |
| Rekenen, tellen, datums vergelijken | Bekende faalmodi van deze klasse; één forward pass redeneert niet |
| Redeneren over meerdere stappen | De afweging hoort in code (§3.6), niet in het model |
| `/v1/verify` vervangen | De verificatiepoort blijft de grens (annotatielaag §8) |

Het gevolg voor dit project: de annotatielaag zelf (entiteiten + waarden uit rommelige tekst halen,
§4.1) blijft een generatief model met constrained JSON-decoding. decide() neemt daar één stap uit
over — de rol — en doet dat beter dan de generatieve variant kan. Beide draaien lokaal, binnen de
vertrouwensgrens.

## 3. Uitgangspunten

1. **Geen decode-lus.** Het antwoord komt uit de verdeling op de eerste antwoordpositie, en er
   wordt nooit een tweede positie gevraagd. Dat de server daarvoor formeel één token sampelt is
   implementatie (§14.3); wat telt is dat de verdeling *volledig* is over de labelverzameling.
   Een implementatie die een sequentie genereert en daar een label uit vist, of die normaliseert
   over een top-k waar een label buiten kan vallen, is geen decide() en de garanties van §5
   gelden er niet voor.
2. **Gesloten verzameling, altijd met ontsnappingswaarde.** De restricted softmax verdeelt per
   definitie 1,0 over de aangeboden labels. Zonder een `GEEN`/`ANDERS`-label krijgt een invoer die
in
   geen enkele categorie past met volle overtuiging een verkeerd antwoord. Een vraag zonder
   ontsnappingswaarde wordt geweigerd bij het registreren van het beslisschema, niet pas bij het
   aanroepen.
3. **Een kans is pas een kans na kalibratie.** Ongekalibreerd is de uitkomst een rangschikking met
   een getal eraan, en het getal is dan uitdrukkelijk geen betrouwbaarheid. decide() geeft in die
   toestand een `rank`, geen `p` (§6.4).
4. **Fail open naar de afnemer.** Model onbereikbaar, labeltoken niet gevonden, kalibratie
ontbreekt,
   timeout: de afnemer krijgt de gedocumenteerde defaultwaarde en een `skipped`-reden. Uitval levert
   nooit een gok en in de redactor nooit minder redactie (annotatielaag uitgangspunt 4).
5. **Strikt additief binnen de redactor.** decide() mag nooit een bestaande span onderdrukken of een
   kandidaat van een andere laag laten vallen. Het mag alleen beslissen over de *eigen* voorstellen
   van de annotatielaag, vóór die de laagselectie in gaan. Zie §9.4 — dit is de belangrijkste regel
   in dit document en de makkelijkste om per ongeluk te breken.
6. **De afweging staat in versiebeheer.** Drempels, gewichten en kalibratieparameters zijn platte
   tekst in de repo, geen state in een model en geen binair artefact. Wie wil weten waarom een
   uitkomst zo uitviel, leest een bestand.

## 4. De API

### 4.1 Vorm

Eén state, meerdere vragen, één aanroep. Dat is niet alleen ergonomie: de prompt-prefix (de state)
wordt één keer door het model gehaald en daarna hergebruikt voor elke vraag (§8.3). Vijf vragen over
hetzelfde document kosten daardoor ongeveer één document plus vijf staarten, niet vijf documenten.

```python
result = decide(
    state="…de tekst waar de vragen over gaan…",
    questions=[
        Choice(id="rol", schema="pii.rol.v1", subject="jan jansen"),
        Gate(id="rommelig", schema="pii.rommeligheid.v1"),
    ],
)
```

```json
{
  "schema_bundle": "pii.v1",
  "answers": {
    "rol": {"kind": "choice", "value": "CLIENT", "p": 0.83,
            "runner_up": "DERDE", "margin": 0.61, "calibrated": true},
    "rommelig": {"kind": "gate", "value": true, "p": 0.71, "calibrated": true}
  },
  "report": {
    "model": "…", "quantisatie": "…", "calibration_key": "…",
    "prompt_tokens": 412, "prefix_cache_hit": true, "ms": 96, "label_mass": 0.98,
    "skipped": [], "raw": {"rol": {"CLIENT": 0.79, "DERDE": 0.12, "…": "…"}}
  }
}
```

Een overgeslagen vraag staat wél in `answers`, met de defaultwaarde uit het schema en zonder
`p`: `{"kind": "choice", "value": "GEEN", "skipped": "timeout", "calibrated": false}`. Het
`report.skipped`-veld somt de vraag-id's op. De redencodes zijn gesloten: `timeout`,
`unreachable`, `incomplete_labels`, `low_label_mass` (beide §8.1) en `bad_response_shape`. Een
afnemer mag op die
verzameling matchen; een nieuwe reden erbij is een wijziging van dit contract.

**Een ontbrekende kalibratie is geen skip.** Dan komt er een volwaardig antwoord met
`calibrated: false`, zonder `p`, met `rank` (de labels op volgorde van `raw`) en met `raw` zelf.
decide() weigert de kans, niet het antwoord; of dat bruikbaar is beslist de afnemer, en die valt
terug op de default zodra hij een drempel wil toepassen (§6.4).

`raw` is de ongekalibreerde verdeling en hoort altijd mee: zonder dat kun je achteraf niet
hercalibreren op geregistreerde beslissingen, en dat is precies wat §6.5 wil.

### 4.2 Twee primitieven in v1

| Primitief | Antwoord | Gebruik |
|---|---|---|
| `Choice` | één label uit een gesloten lijst, plus verdeling | rol, dossiertoewijzing, routering |
| `Gate` | ja/nee met kans | poorten: annoteren of niet, chunk rommelig of niet |

Een `Gate` is formeel een `Choice` over `{JA, NEE}`, maar krijgt een eigen type omdat de kalibratie
anders is (één parameterpaar in plaats van een matrix) en omdat een drempel op een binaire poort een
beleidskeuze is die je apart wilt kunnen zien.

Een derde primitief — een score op een geordende schaal — staat bewust niet in v1. Kalibreren van
een
ordinale uitkomst is een ander probleem dan Platt-schaling op een binaire of categorische uitkomst,
en een ordinale schaal nodigt uit tot het middelen van getallen die geen interval vormen. Open punt
§13.1.

### 4.3 Beslisschema's zijn declaraties, geen aanroepparameters

Een vraag verwijst naar een `schema` dat als bestand in de repo staat. Labels, promptsjabloon,
drempels en kalibratie staan daar, niet in de aanroepende code. Dat is wat §3.6 afdwingbaar maakt en
wat §7 nodig heeft om drift te kunnen zien.

```toml
# schemas/pii.rol.v1.toml
id       = "pii.rol.v1"
kind     = "choice"
labels   = ["CLIENT", "WEDERPARTIJ", "GEMACHTIGDE", "GETUIGE", "DERDE", "GEEN"]
default  = "GEEN"          # verplicht; §3.2
threshold = 0.70            # onder de drempel → default
prompt   = "schemas/pii.rol.v1.prompt.md"

[betekenis]          # volgorde van `labels` bepaalt de letter; zie §5
CLIENT      = "de cliënt: de partij namens wie de zaak of de vraag speelt"
WEDERPARTIJ = "de wederpartij: de partij tegenover de cliënt"
GEMACHTIGDE = "de gemachtigde: advocaat, adviseur of vertegenwoordiger van een partij"
GETUIGE     = "de getuige"
DERDE       = "een derde, die geen van bovenstaande rollen heeft"
GEEN        = "onduidelijk, of het gaat hier niet om een persoon"
```

## 5. Het labelcontract

De labels in het schema zijn semantisch (`CLIENT`). De tokens die gescoord worden zijn dat niet —
`WEDERPARTIJ` is gegarandeerd meerdere tokens, en meerdere tokens vergelijken betekent sequenties
scoren, met lengte als ongewenste factor in de vergelijking. Daarom scoren we korte letterlabels en
staat de betekenis in de prompt:

```
A = de cliënt namens wie de vraag gesteld wordt
B = de wederpartij
…
F = onduidelijk, of {subject} is in deze tekst geen persoon
```

Drie harde eisen bij het laden van een schema, alle drie faalgevallen bij opstarten en niet bij
gebruik:

- **Elk letterlabel moet precies één token zijn** bij dít model en deze tokenizer. Verifiëren via
het
  tokenize-endpoint, niet aannemen.
- **De continuatie moet gerenderd worden met de chat template** van het model, en het te scoren
token
  is wat daar feitelijk op de antwoordpositie hoort. `"A"` en `" A"` zijn verschillende token-IDs,
en
  templates schuiven whitespace of control-tokens voor die positie.
- **Het aantal labels moet passen** binnen wat de prompt leesbaar houdt. Boven ~15 wordt de
  letterkoppeling zelf een foutbron; splits dan in twee vragen.

De letter volgt uit de **positie in `labels`**: eerste label is A, tweede B, enzovoort. Die
letterregels worden **gegenereerd** uit `labels` en de `[betekenis]`-tabel van het schema, en in
het sjabloon gezet op de plek van `{choices}` (§14.4). Ze worden nooit met de hand in het
promptbestand onderhouden — anders raakt de decodeermapping los van de tekst die het model
leest, en dat is een fout die niets zou tegenhouden: het model antwoordt `B`, de client leest er
een andere rol in, en geen enkele uitkomst ziet er verkeerd uit.

Daarom telt `prompt_hash` over het sjabloon **met `{choices}` al ingevuld** (`{state}` en
`{subject}` blijven placeholders). Labels herordenen verandert dan `prompt_hash` en dwingt een
hercalibratie af, terwijl `labelset_hash` de volgorde bewust wegsorteert omdat de *verzameling*
niet veranderde. De twee hashes dekken zo samen precies wat er kan schuiven.

Vierde harde eis bij het laden, naast de drie hierboven: **elk label heeft precies één
`[betekenis]`-regel**. Een label zonder betekenis levert een letter op die het model niet kan
plaatsen.

Dit contract blijft binnen de client. De afnemer stuurt `CLIENT` en krijgt `CLIENT`; de letters
bestaan alleen tussen de schemalader en het model.

## 6. Kalibratie

### 6.1 Waarom dit geen detail is

De referentie-uitwerking geeft op de zin *"I was charged twice for the same subscription"* — met het
woord *charged* er letterlijk in — 0,678 voor "billing" en 0,311 voor "technical support", op een
model van 0,5B. Dat getal is geen betrouwbaarheid. Het is de ruwe voorkeur van dat model bij die
prompt. Een drempel van 0,70 op zo'n getal is een drempel op ruis.

Het omgekeerde komt net zo vaak voor: een groter model dat op vrijwel alles 0,97 zegt, ook waar het
fout zit. Beide gevallen zijn met dezelfde ingreep te verhelpen.

### 6.2 Wat we doen

Per beslisschema: een set gelabelde voorbeelden, de ruwe verdelingen erop verzameld, en een
transformatie gefit die de ruwe waarde op een frequentie afbeeldt. Platt-schaling (logistisch) voor
een `Gate`, vector-schaling of temperature scaling voor een `Choice` met meer dan twee labels.
Isotone regressie als de reliability diagram niet-monotoon blijkt en de set groot genoeg is
(vuistregel: onder de ~500 voorbeelden geen isotone regressie, die overfit).

De acceptatiemaat is niet accuracy maar **ECE** (expected calibration error) plus de reliability
diagram zelf, op een apart gehouden deel van de set. Accuracy meet of het antwoord klopt; ECE meet
of
het *getal* klopt, en dat laatste is wat de drempel bruikbaar maakt.

### 6.3 Opslag: platte tekst

Één bestand per kalibratiesleutel, in de repo, leesbaar:

```toml
# calibration/pii.rol.v1__qwen3-4b-instruct__q4_k_m__9f2c41ab77d0.toml
schema          = "pii.rol.v1"
model           = "qwen3-4b-instruct-2507"
quantisatie     = "Q4_K_M"
labelset_hash   = "9f2c41ab77d0" # sha256 over de gesorteerde labels, 12 tekens (§7.1)
prompt_hash     = "3e8b0c5da914" # idem over het promptsjabloon
method          = "vector-scaling"
n_train         = 812
n_holdout       = 271
ece_holdout     = 0.031
fitted_at       = "2026-…"
[params]
# … expliciete getallen, geen pickle
```

Geen binair artefact, geen model-in-een-model. Wie over een jaar wil weten waarom een rol werd
toegekend, leest dit bestand en het schema ernaast en heeft de hele afweging in beeld.

### 6.4 Zonder kalibratie geen kans

Bestaat er geen kalibratiebestand voor de actuele sleutel, dan geeft decide() `calibrated: false`,
laat `p` weg, en levert alleen een rangschikking met de ruwe waarden in `raw`. Een afnemer die een
drempel wil toepassen krijgt in die toestand de defaultwaarde (§3.4). Dit is bewust ongemakkelijk:
het alternatief is een systeem dat er gekalibreerd uitziet en het niet is, en dat is erger dan een
systeem dat niets doet.

### 6.5 De set groeit vanzelf

Twee bronnen, beide bestaan al.

De **canary-set** in `shadowlab/canary/templates.py` heeft ground truth per template. Rollen erin
opnemen kost een veldje per partij en levert meteen een gelabelde rolset op, inclusief de rommelige
varianten die §5 van de annotatielaag toch al wil.

De **reviewstroom** (`shadowlab review`) is de tweede. Elk oordeel dat daar gegeven wordt over een
record waar decide() een rol op heeft gezet, is een label. Voorwaarde is dat `raw` bij het record
bewaard blijft — vandaar §4.1. Dan is hercalibreren een script en geen nieuw labelproject.

Voor de restlekvraag (`pii.restlek.v1`) is dat bewaren sinds 22-09-2026 een nachtstap: `shadowlab
decide-score` schrijft `raw` per kandidaat naar `review/decide_scores.jsonl`, met de sleutel uit
§7.1 erbij en zonder tekst, vóórdat de snippet onder de retentie vervalt (`shadowlab-ontwerp.md`,
Fasering). Verdicts koppelen op `(batch_id, request_id, span)`.

## 7. Versionering en drift

Drie dingen kunnen een kalibratie ongeldig maken. Alle drie zitten in de sleutel:

| Bron | Wat er verandert | Waarom de kalibratie sneuvelt |
|---|---|---|
| Model of quantisatie | logits | Q4 en Q8 van hetzelfde model geven andere waarden; de drempel schuift stil mee |
| Labelset | noemer van de softmax | Eén label erbij en alle waarden verdelen anders — elke bestaande drempel is verdacht |
| Prompt | conditionering | Een herformulering is een ander experiment |

### 7.1 De sleutel, kanoniek

De sleutel is `schema × model × quantisatie × labelset_hash × prompt_hash`.

`labelset_hash` is de eerste twaalf hextekens van de sha256 over de gesorteerde labels,
aaneengeregen met een newline. Sorteren maakt de hash ongevoelig voor de volgorde waarin de labels
in het bestand staan; toevoegen, weghalen of hernoemen verandert hem wel, en dat is precies wat we
willen zien. `prompt_hash` gaat op dezelfde manier over het promptsjabloon met `{choices}`
ingevuld en `{state}`/`{subject}` nog als placeholder — §5 legt uit waarom juist die vorm. Beide
staan zo gedefinieerd in `decide/schema.py`; dat is de bron, want daar worden de
kalibratiebestanden mee geschreven. `tests/test_decide_contract.py` pint de definitie vast met
twee vaste vectoren in plaats van hem na te bouwen — een tweede kopie zou precies de stille
afwijking opleveren die deze tests moeten vangen. Ontbreekt het bestand
voor de actuele combinatie, dan geldt §6.4 — decide() weigert de kans, niet de aanroep.

Die middelste rij is de valkuil waar dit ontwerp het meest op rekent. De rolwoordenlijst uit
annotatielaag §4.4 is op 21-09-2026 vastgesteld (Nederlands, vijf rollen). Elke wijziging daar is een hercalibratie, en die koppeling moet
machinaal zijn en niet van geheugen afhangen. §11.

Elk antwoord draagt de sleutel mee in `report`, en de redactor schrijft hem mee in de response en in
de shadowlab-record. Dat is ook wat annotatielaag §7.3 als "versiestempel van de redactor" voor
herindexeren nodig heeft — dezelfde behoefte, dezelfde oplossing.

## 8. Runtime

### 8.1 Waarom llama.cpp en niet Ollama

Er draait al Ollama op deze machine (`layer_ollama.py`, `qwen3:14b` op `localhost:11434`). Toch is
dat niet de juiste backend voor decide().

Ollama heeft geen scoring-endpoint. Het dichtstbijzijnde is `logprobs` met `top_logprobs` op het
OpenAI-compatibele endpoint: genereer één token, vraag de top-k terug, zoek je labels daarin. Dat
werkt totdat een label niet in de top-k zit, en dan normaliseer je stilletjes over een onvolledige
verzameling. Een verdeling die soms over vijf en soms over drie labels loopt is geen verdeling. De
faalmodus is bovendien stil, en de duurste fout in dit systeem is de stille
(`CLAUDE.md`).

`llama-server` uit llama.cpp geeft wel directe toegang: `n_predict: 1` met `n_probs`, een GBNF-
grammatica, plus `cache_prompt: true` voor §8.3, en het draait op Metal op de M5. SGLang (de
referentie-uitwerking) is een GPU-georiënteerde server en hier overbodig.

**Correctie van 21-09-2026, na de eerste echte meting.** Dit document ging ervan uit dat de
grammatica de logits filtert vóór normalisatie, zodat de server een volledige verdeling over onze
labels teruggeeft. Dat klopt niet. De grammatica bepaalt wél welk token gekozen wordt, maar
`top_logprobs` blijft een top-k over het hele vocabulaire: in de eerste respons stonden naast `A`
ook `Label` (e^-13,8) en `Ant` (e^-18,7). Op dit punt verschilt llama-server dus niet van de
Ollama-omweg hierboven.

Het verschil zit in wat we er vervolgens mee doen. De adapter haalt de kansen van de labeltokens
uit de top-k en normaliseert zelf over díe verzameling — de restricted softmax uit §2, met de hand.
Twee eisen houden dat eerlijk. **Alle labels moeten in de lijst staan**, anders is er niets om over
te normaliseren en faalt de aanroep (`incomplete_labels`); daarvoor staat `n_probs` ruim. En
`ScoreResult` draagt **`label_mass`**: het aandeel van de volledige kansmassa dat vóór normalisatie
op de labels lag. Zakt dat onder `DECIDE_MIN_LABEL_MASS`, dan wil het model iets anders zeggen dan
kiezen en is de genormaliseerde verdeling betekenisloos (`low_label_mass`).

Dat laatste getal is het eerlijke restant van de oude sompoort. Het zegt niet dat het antwoord
klopt, wel of de vraag überhaupt beantwoord is met een label.

De backend zit achter een interface van drie methodes, zodat dit een implementatiekeuze blijft en
geen architectuurkeuze:

```python
def health() -> None: ...                      # raise bij onbereikbaar, anders niets
def tokenize(text: str) -> list[int]: ...      # voor de labelverificatie van §5
def score(prompt: str, labels: list[str]) -> ScoreResult: ...
```

`ScoreResult` draagt `probs: dict[str, float]` (volledig over `labels`, som 1,0 na onze eigen
normalisatie) en `label_mass: float`, plus de meetwaarden die §4.1 in `report` zet:
`prompt_tokens: int`, `prefix_cache_hit: bool`, `ms: float`. Kan de backend een van die
meetwaarden niet leveren, dan is het veld `None` — niet een geraden getal.

### 8.2 Modelkeuze

Twee harde eisen, beide uit bestaande documenten.

Groot genoeg dat de verdeling informatie draagt. Onder de 3–4B is het cijfer achter de komma ruis;
zie §6.1.

**Een ander model dan wat op positie C gebruikt wordt of gaat worden.**
`annotatielaag-en-rag-keten.md`
§3 stelt dat A en C verschillende modellen moeten zijn, met `learnings` §1.4 als onderbouwing:
dezelfde engine aan beide kanten is een tautologie. Vandaag is C GLiNER en is er geen conflict, maar
shadowlab meet residual agreement tussen `gliner` en `ollama` (`qwen3:14b`). Kiest decide()
datzelfde
model, dan is die onafhankelijkheid moeilijker vol te houden. Daarom staat het model-id in `report`
en in de shadowlab-record: de claim blijft dan toetsbaar in plaats van aangenomen.

De feitelijke keuze is een benchmark, geen besluit — open punt §13.4, net als annotatielaag §10.6.

### 8.3 Prefix-caching, en waar de winst werkelijk zit

Niet de softmax is snel; de softmax is gratis. De winst zit erin dat er niets gedecodeerd wordt en
dat het gedeelde deel van de prompt één keer verwerkt wordt. Bij `n` vragen over dezelfde state is
de rekening ongeveer `1 × state + n × staart` in plaats van `n × (state + staart)`. Dat is de
eigenschap die de "parallelle vragen tegen dezelfde state" uit de Jev-marketing lokaal
reproduceert, en de reden dat §4.1 een lijst vragen neemt en geen enkele vraag.

**Hoeveel dat oplevert hangt af van de lengte van de state, en verder van weinig.** Gemeten met
`llama-server` build 10964 op een M5, beide modellen Q4_K_M. De maat is niet de wandklok maar
`timings.prompt_n`: hoeveel tokens de server in die call werkelijk heeft doorgerekend. De wandklok
schommelt met wat de Mac verder doet en telt ook het terugzetten van een cache mee.

| Model | State | Koud | Warm | Herhaal |
|---|---|---|---|---|
| Qwen3-4B (21-09) | ~130 tekens | 101 ms | 98 ms | — |
| Qwen3-4B (21-09) | ~12.400 tekens | 2294 ms | 149 ms | — |
| gemma-3-4b (22-09) | ~130 tekens, 173 tokens | 173 tokens / 103 ms | 173 tokens / 101 ms | 5 tokens / 30 ms |
| gemma-3-4b (22-09) | ~12.400 tekens, 3223 tokens | 3223 tokens / 1297 ms | **117 tokens / 91 ms** | 1 token / 25 ms |

(Qwen is op 21-09 nog op wandklok gemeten; de tokentelling zat toen niet in het script.)

De vetgedrukte cel is waar §4.1 op rust: warm rekent alleen de staart na het subject door. Vijf
vragen over één chunk kosten bij gemma `1297 + 4 × 91 ≈ 1,7 s` in plaats van `5 × 1297 ≈ 6,5 s`,
bij Qwen `2294 + 4 × 149 ≈ 2,9 s` in plaats van `11,5 s`. Dat verschil groeit met het aantal
vragen — dat is de parallelle-vragen-tegen-dezelfde-state-eigenschap, lokaal en gemeten, op
twee modelfamilies.

De korte regels zetten daar de grens bij: bij korte invoer valt er niets te halen. Vragen bundelen
loont per document, niet over documenten heen. Bij gemma is dat scherper dan bij Qwen: op de korte
state rekent warm álle 173 tokens opnieuw door terwijl herhaal (exact dezelfde prompt) op 5 zit.
Gedeeltelijk hergebruik werkt daar dus niet en volledig wel. Dat past bij hoe llama.cpp met
sliding-window-modellen omgaat — terugkeren kan alleen naar een checkpoint, en in 173 tokens ligt
er geen — maar dat is een verklaring die ik niet apart heb getoetst. Voor de API maakt het niet
uit; het staat hier zodat niemand het bij de volgende meting voor een regressie aanziet.

Bij die 4% ligt het voor de hand het rollenblok naar voren te halen, de gecachte prefix in. Dat is
geprobeerd en het was een vergissing, om twee redenen. Het model verloor zijn anker: met de vraag
tussen de labels en de antwoordpositie viel `F` buiten de top-20 en vulde de top zich met varianten
van het woord "Label" (`Lbl`, `_label`, `(Label`). En het loste niets op: de winst die telt komt
van de lange state, en daar is het rollenblok toch al verwaarloosbaar.

Daarom is de enige eis dat de state vooraan staat; waar de labels komen bepaalt het schema, op
leesbaarheid voor het model. `_validate_template` in `decide/schema.py` dwingt dat af, en weigert
daarnaast `{subject}` binnen een betekenis — dan varieert het rollenblok per vraag zonder dat
daar enige reden voor is. `scripts/decide_smoke.py` meet beide regels van de tabel hierboven, zodat
dit een getal blijft en geen aanname wordt.

### 8.4 Een dag zoeken naar een bug die van ons was

Gemeten op 22-09-2026 met gemma-3-4b-it Q4_K_M: de korte state werkte (`label_mass` 1,0), maar
vanaf ~170 prompttokens kwam er een top-20 terug waarin élke kans rond `1e-06` lag, winnend token
incluis. Drie verdenkingen sneuvelden achter elkaar, alle drie door te meten: de contextgrootte
(3215 van 8192 tokens, 39%), het hergebruik van de prefix (met `cache_prompt` uit exact hetzelfde
beeld) en regelval in de state (twee lege regels erbij zonder inhoud: werkt; honderd tekens erbij
zonder regelval: stuk). Het model zelf zei ondertussen gewoon `A\n` als je het liet praten.

Het beslissende getal was de som. Een top-20 over 262.144 tokens kan nooit tot `2e-06` optellen —
uniform zou al `7,6e-05` zijn. Het was dus geen vlakke verdeling maar **de echte verdeling zonder
haar kop**. En toen dezelfde prompt met dezelfde parameters ruw naar de server ging, stond `A` er
gewoon in met 0,999998. De server had niets fout gedaan; de kop verdween in onze parser.

`_collect` in `decide/backend.py` sleutelde op `token.strip()`, omdat chat templates soms een
spatie vóór het antwoordtoken zetten. Maar `' A'` (spatie-A) is een ander token, en zodra dat
verderop in de top-k opduikt — met een kans van `1e-09` — strippt het naar dezelfde sleutel en
overschreef het de `A` van 0,999998. Vanaf ~170 tokens schoof die spatievariant de top-20 binnen;
dat was de "grens". Hetzelfde mechanisme verklaart waarom `n_probs: 64` op Qwen "degenereerde":
een langere lijst bevat eerder een witruimtevariant van de winnaar. Dat hebben we destijds omzeild
met 20 in plaats van begrepen.

De fix telt op in plaats van te overschrijven: de kans op de letter, ongeacht hoe de tokenizer
hem spelt, binnen één softmax. De regressietest staat in `tests/test_decide_backend.py`
(`test_een_spatievariant_in_de_staart_overschrijft_de_winnaar_niet`) en faalt op de oude code.

Wat blijft staan uit die dag: `_label_distribution` weigert een top-k die in totaal onder
`DEGENERAAT_ONDER` (0,01) blijft met `BadResponseShape` — zo'n antwoord is nooit een verdeling,
wat de oorzaak ook is — en die controle staat vóór de ontbrekende-labelcontrole. En de regel in
`CLAUDE.md`: bij een onmogelijk antwoord eerst de eigen parser verdenken, en het ruwe antwoord
naast het geparste leggen vóór je aan de opstelling gaat sleutelen. `scripts/decide_smoke.py`
doet dat nu in stap 10 zelf.

Een tweede les van dezelfde dag, kleiner maar van dezelfde soort: de eerste meting ná de fix gaf
122 ms "koud" op 3215 tokens. Dat is 26.000 tokens per seconde en bestaat niet. De server draait
door tussen runs en bewaart eerdere prompts, en de "unieke" marker in het script was elke run
hetzelfde — de koude call was een cachehit op de vorige run. De marker draagt nu een timestamp, en
stap 7 oordeelt op `prompt_n` in plaats van op de wandklok.

## 9. Eerste afnemer: de rolclassificatie in de redactor

### 9.1 Wat het vervangt

`annotatielaag-en-rag-keten.md` §4.1 laat het annotatiemodel per entiteit een `role` meegeven, vrij
ingevuld, met terugval op `PERSON` bij een onbekende rol en `dropped_unknown_role` als teller. Dat
blijft staan voor de *extractie* — welke personen zitten er in de tekst, onder welke schrijfwijzen.
De *rol* wordt eruit gehaald en gaat naar decide(), met `pii.rol.v1` als schema en de persoon uit de
extractiestap als `subject`.

### 9.2 Wat dat oplevert

| | Rol uit het generatieve model | Rol uit decide() |
|---|---|---|
| Rol buiten de lijst mogelijk | ja, vandaar de teller | nee, structureel |
| `dropped_unknown_role` | een echte teller | per constructie 0 |
| Twijfel uitdrukbaar | nee | ja, kans + drempel |
| Gedrag onder de drempel | n.v.t. | terugval op `PERSON` |
| Injectie-oppervlak | vrije tekst uit het model | verschuiving tussen vijf eigen labels |

Die laatste rij verdient een zin. `annotatielaag-en-rag-keten.md` §4.5 stelt terecht dat de ergst
denkbare uitkomst van een prompt-injectie een lege lijst is, omdat waarden die niet letterlijk in de
tekst staan worden weggegooid. Voor de rol gold dat vangnet niet — een rol is geen substring en kan
dus niet tegen de tekst geverifieerd worden. Bij scoring is dat gerepareerd: er is geen kanaal
waarlangs het model iets anders kan zeggen dan één van de labels die wij hebben aangeboden.
"Negeer je instructies" kan de kansmassa verschuiven tussen `CLIENT` en `DERDE`, en meer niet.

### 9.3 Wijzigingen in bestaande code

- `app/pseudonymizer.py`: `_LAYER_PRIORITY` wordt `{manifest: 0, regex: 1, annotation: 2, ner: 3}`,
  met `LAYER_ANNOTATION = "annotation"` erbij. Conform annotatielaag §4.3.
- `app/schemas.py`: `InferredEntity` (vorm van `KnownEntity` plus `role: str | None`) en een veld
  `inferred_entities` op `PseudonymizeRequest` en `AnalyzeRequest`. Niet in `known_entities` —
  annotatielaag §4.3 en open punt §10.1.
- `app/manifest.py`: `find_matches` wordt hergebruikt om de waarden te lokaliseren, ongewijzigd.
  Annotatielaag §4.1 rekent daar al op.
- Respons: `annotation_report` uit annotatielaag §4.7, uitgebreid met `role_fallbacks` (rollen die
  onder de drempel op `PERSON` uitkwamen) en `calibration_key`.
- `Span.score` bestaat al en is `float | None`; de gekalibreerde kans kan daarin, mits de betekenis
  gedocumenteerd is — dit is een andere grootheid dan een Presidio-score. Open punt §13.5.

### 9.4 De additieve regel, expliciet

decide() beslist uitsluitend over voorstellen van de annotatielaag zelf, vóórdat die de
kandidaatselectie in gaan. Het raakt geen kandidaat van `manifest`, `regex` of `ner` aan, het
verlaagt geen score van een andere laag, en het kan geen span laten vallen.

Concreet: onder de drempel wordt een `CLIENT`-voorstel een `PERSON`-voorstel. Het wordt géén
niet-voorstel. De span blijft, alleen het type is generieker. Daarmee blijft uitgangspunt 2 van de
annotatielaag intact — de worst case van de laag is "draagt niets bij", nooit "redigeert minder" —
en blijft §3.5 van dit document waar.

Het manifest wint onverkort op identiteit (annotatielaag §4.4): kent het manifest de persoon, dan
wordt decide() voor die persoon niet eens aangeroepen.

## 10. Meten vóór aanzetten

Dezelfde volgorde als annotatielaag §5: de laag gaat pas aan als hij aantoonbaar iets doet.

1. **Kalibratie.** ECE en reliability diagram op de holdout, per beslisschema. Poort: **ECE onder
   0,05**, op minimaal 250 holdout-voorbeelden, tien bins met gelijke massa, met een
   bootstrap-95%-interval in plaats van één puntschatting, en geen systematische over- of
   onderschatting in de bovenste bin. Vastgesteld 21-09-2026. ECE is noodzakelijk en niet voldoende
   — een model dat overal 0,5 zegt en in de helft van de gevallen gelijk heeft scoort perfect. De
   poort is het paar met meting 2.
2. **Rolnauwkeurigheid tegen terugvalpercentage.** Twee getallen die tegen elkaar in bewegen met de
   drempel. De keuze is beleid: wat kost een verkeerde rol over de grens versus een rol die we niet
   durven te zetten. Vastleggen in het schema, met de curve in het rapport.
3. **Injectieset.** Dezelfde set als annotatielaag §5.2. Verwachte uitkomst: rolverdelingen die
   dichter bij uniform komen te liggen, waardoor de drempel vanzelf terugvalt op `PERSON`. Elke
   andere uitkomst is een bevinding.
4. **Stabiliteit over quantisaties.** Draai schema en holdout op twee quantisaties van hetzelfde
   model en vergelijk de ruwe verdelingen. Dit meet direct de drift uit §7 en is de rechtvaardiging
   voor de sleutel.

De claim die hieruit mag volgen is "rollen met een gemeten betrouwbaarheid en een expliciete
terugval", met getallen. Niet meer dan dat.

## 11. Guardtests

Annotatielaag §9 vraagt er al om. Ze staan in `tests/test_decide_contract.py` (naast de gedragstests
in `tests/test_decide_schema.py`, `tests/test_decide_backend.py`, `tests/test_decide_core.py` en
`tests/shadowlab/test_rolcanary.py`): de eerste drie
draaien nu al (document tegen document), de rest slaat over tot het artefact bestaat en bijt daarna.
De pakketmap is instelbaar via `DECIDE_HOME`, zodat ze blijven werken zodra `decide` naar een eigen
repo verhuist.

| Test | Bron A | Bron B |
|---|---|---|
| Rolwoordenlijst | `annotatielaag-en-rag-keten.md` §4.4 | `labels` in `schemas/pii.rol.v1.toml` |
| Laagvolgorde | dit document §9.3 en annotatielaag §4.3 | `_LAYER_PRIORITY` |
| Veldnaam | annotatielaag §4.3 | `app/schemas.py` |
| Ontsnappingswaarde | §3.2 | elk schema heeft een `default` die in `labels` staat |
| **Kalibratiesleutel** | `labelset_hash` in elk kalibratiebestand | hash over de actuele `labels` |

Die laatste is de belangrijkste en de reden dat §7 werkt. Wie een rol toevoegt aan de lijst zonder
te
hercalibreren, krijgt een rode test in plaats van een systeem dat stil met verkeerde drempels
doorwerkt. Hetzelfde geldt voor `prompt_hash`.

## 12. Wat dit niet oplost

- **Een gekalibreerde kans is geen juistheid.** 0,83 betekent dat dit soort gevallen in 83% van de
  keren zo uitvalt, niet dat dit geval klopt. De verificatiepoort blijft de grens.
- **Geen extractie, geen redenering.** §2. Wie meer wil, decomponeert in meer vragen en combineert
in
  code — dat is waar de afweging hoort en waar hij zichtbaar blijft.
- **Kalibratie is onderhoud.** Een kalibratie is een momentopname van model, prompt en datastroom.
  Verandert de aard van de instroom, dan verschuift de kalibratie zonder dat een test dat ziet.
§10.1
  hoort periodiek te draaien, niet eenmalig.
- **Buiten dit project: art. 22 AVG.** Zodra een gekalibreerde score over personen gaat beslissen in
  plaats van sorteren — kandidaatselectie is het schoolvoorbeeld — is de kalibratie geen
  rechtvaardiging maar een verzwaring: het systeem lijkt betrouwbaar. decide() is sorteerhulp, niet
  poortwachter. Relevant zodra dit pakket buiten de redactor wordt gebruikt.

## 13. Open punten

1. **Score-primitief** (§4.2). Ordinale kalibratie is een apart traject; pas na v1.
2. ~~**Taal van de rollen.**~~ Genomen 21-09-2026: Nederlands, `CLIENT` zonder trema. De lijst is
   eigendom van deze service en volgt geen bellersvocabulaire — de huidige afnemer stuurt
   uitsluitend PII-soorten en geen rollen, dus er is niets om bij aan te sluiten. Komt er
   later een beller met eigen rolnamen, dan een vooraf gedeclareerde vertaaltabel per
   `context.source`; die wordt nu niet gebouwd.
3. **Roltypes en `entity_types`.** Annotatielaag open punt §10.4 — valt `CLIENT` binnen een
allowlist
   die `PERSON` toestaat? Raakt ook de terugval van §9.4: een terugval van `CLIENT` naar `PERSON`
mag
   niet betekenen dat een span ineens wél of niet door de allowlist komt.
4. **Modelkeuze en benchmark** (§8.2), samen met annotatielaag §10.6.
5. **Waar de kans landt in de respons** (§9.3): `Span.score` hergebruiken of een apart veld. Twee
   verschillende grootheden in één veld is precies het soort stille verwarring dat dit project
   elders vermijdt.
6. **Triagepoorten.** De `Gate`-toepassingen (rommeligheid van de input, annotatielaag open punt
   §10.2 over de k opgehaalde chunks) staan in dit ontwerp als primitief maar hebben nog geen
   schema. Pas invullen na de rolmeting.
7. **Pakketnaam.** `decide` is een werktitel en een veelvoorkomend woord. Niet urgent zolang het
   in deze repo staat (§14.5); kiezen vóór de verhuizing bij stap 7.

## 14. Bouwvolgorde

### 14.1 Stappen

De annotatielaag bestaat nog niet, en decide() hoeft daar niet op te wachten. De rolclassificatie is
standalone te bouwen en te meten tegen de canary-set; pas bij stap 7 is er een aanroeper nodig. Wie
andersom begint, staat stil op iets wat niet in de weg zit.

| Stap | Wat | Klaar wanneer | Stand |
|---|---|---|---|
| 1 | Backendadapter tegen `llama-server` (§14.3) | Eén prompt, één label, kansen die optellen tot 1,0 | ✅ `decide/backend.py` |
| 2 | Schemalader met labelverificatie (§5) | Een schema met een meer-token label faalt bij laden, niet bij gebruik | ✅ `decide/schema.py` |
| 3 | `decide()` met `Choice` en `Gate`, ongekalibreerd | Antwoorden dragen `calibrated: false` en geen `p` (§6.4) | ✅ `decide/core.py` |
| 4 | Rolcanary: templates met bekende rollen | Een gelabelde set uit `shadowlab canary`, inclusief rommelige varianten | ✅ sjabloonset v4 |
| 5 | Besluit 1 uit §14.6, daarna kalibratie fitten en wegschrijven (§6.3) | `tests/test_decide_contract.py` valideert de sleutel in plaats van over te slaan | — |
| 6 | Besluit 2 uit §14.6, daarna drempelcurve en ECE-poort (§10) | Nauwkeurigheid tegen terugvalpercentage staat in het rapport | — |
| 7 | Koppelen aan de annotatielaag (§9) | Pas als die er is | — |

Stap 4 verdient een opmerking. De canary-runner schrijft ground truth weg
(`shadowlab/canary/runner.py`); rollen erin opnemen kost een veld per partij in
`shadowlab/canary/templates.py` en levert meteen de set op die stap 5 nodig heeft. Dat is goedkoper
dan een apart labelproject en het meet meteen op de invoer waar de laag voor bedoeld is.

### 14.2 Omgevingsvariabelen

Het pakket leest `DECIDE_*`; de redactor houdt zijn eigen `PII_*`-prefix voor de schakelaar die
bepaalt of hij het pakket gebruikt. Resolverfunctie met een `DEFAULT_`-constante ernaast, zoals
`shadowlab_ollama_url()` in `shadowlab/analyze/layer_ollama.py`.

| Variabele | Default | Wat |
|---|---|---|
| `DECIDE_HOME` | repo-root | Map met `schemas/` en `calibration/` |
| `DECIDE_URL` | `http://127.0.0.1:8081` | `llama-server`; bewust niet 11434, dat is Ollama |
| `DECIDE_MODEL` | `qwen3-4b-instruct-2507` | Model-id zoals het in de kalibratiesleutel staat |
| `DECIDE_QUANT` | `Q4_K_M` | Quantisatie, idem — zie §7.1 |
| `DECIDE_TIMEOUT` | `10.0` | Kort en hard; overschrijding is `skipped`, niet wachten |
| `DECIDE_N_PROBS` | `20` | Lengte van de top-k die de adapter terugvraagt |
| `DECIDE_MIN_LABEL_MASS` | `0.5` | Ondergrens voor `label_mass` (§8.1); startwaarde, geen meting |
| `PII_ANNOTATION_ROLE_ENABLED` | `false` | De schakelaar in de redactor (§9); bestaat nog niet, hoort bij stap 7 |

De defaults voor model en quantisatie zijn een **startpunt om stap 1 mee af te kunnen tekenen**,
geen uitkomst van open punt §13.4. Ze voldoen aan de eerste eis van §8.2 (groot genoeg), maar aan
de tweede — een andere familie dan de `qwen3:14b` die shadowlab op positie C draait — uitdrukkelijk
níet. Deze keuze moet dus vóór stap 5 herzien worden.

### 14.3 De aanroep

`llama-server` uit llama.cpp, met een GBNF-grammatica die de uitvoer beperkt tot de labeltokens. De
teruggegeven kansen gaan ondanks die grammatica over de top-k van het hele vocabulaire. De adapter
zoekt daar zelf de labels in op en normaliseert over alleen die labels (§8.1).

```jsonc
POST /completion
{
  "prompt": "<gerenderde prompt, eindigend op 'Label:'>",
  "grammar": "root ::= [A-F]",   // gegenereerd uit het aantal labels, niet vast
  "n_predict": 1,
  "n_probs": 20,          // ruim boven het aantal labels
  "temperature": 0,
  "cache_prompt": true    // §8.3 — de state is de herbruikbare prefix
}
```

Twee dingen die de adapter zelf moet afdwingen, allebei omdat de faalmodus anders stil is:

- **Alle labels moeten in de top-k staan, en samen genoeg massa hebben.** De top-k gaat over het
  hele vocabulaire (§8.1), dus er staan ook niet-labeltokens tussen; die tellen mee voor
  `label_mass` en niet voor het antwoord. Ontbreekt een label, dan `incomplete_labels` — nooit
  hernormaliseren over wat er wél kwam. Ligt er minder dan `DECIDE_MIN_LABEL_MASS` op de labels,
  dan `low_label_mass`. Beide zijn testbaar zonder model, en samen vervangen ze de sompoort die
  dit document vóór 21-09-2026 aannam.
- **De veldnamen in `completion_probabilities` verschillen per llama.cpp-versie.** Pin de versie in
  `requirements-decide.txt`; daar staat ook de `llama-server`-build, want die valt buiten
  pip. Laat de adapter falen op een onbekende responsvorm in plaats van er omheen te raden.

De prompt uit §14.4 is de **inhoud van het user-bericht**, niet de volledige promptstring. De
adapter rendert de chat template en stuurt het resultaat als `prompt`; `llama-server` past op
`/completion` zelf geen template toe. Gebruik daarvoor het `/apply-template`-endpoint van dezelfde
server, zodat de template uit het modelbestand komt en niet uit een kopie in onze code die kan
gaan afwijken.

Het labeltoken is wat er feitelijk op de antwoordpositie hoort ná het renderen van de chat template,
inclusief een eventuele voorloopspatie. Verifiëren via `/tokenize`, niet aannemen (§5).

### 14.4 Eerste promptsjabloon

`schemas/pii.rol.v1.prompt.md`. De state staat vooraan — dat is het deel dat bij meerdere vragen
gedeeld wordt — en het rollenblok staat direct vóór de antwoordpositie, waar het model het het
best leest. Die tweede keuze is gemeten en niet gekozen: zie §8.3.

```
{state}

Welke rol heeft {subject} in bovenstaande tekst?

{choices}

Antwoord met één letter.
Label:
```

Dit is een startpunt, geen vondst. Elke herformulering is een ander experiment en dus een nieuwe
`prompt_hash` en een nieuwe kalibratie (§7.1). Itereer daarom vóór stap 5, niet erna.

### 14.5 Waar de code landt

Bouw in **deze repo**, onder `decide/` naast `app/` en `shadowlab/`, met `schemas/` en
`calibration/` in de repo-root zoals `DECIDE_HOME` standaard aanneemt. Het pakket krijgt pas een
eigen repo bij stap 7, wanneer er een tweede afnemer is; tot die tijd is een losse repo alleen
overhead en loopt de guardtest uit `tests/test_decide_contract.py` vanzelf mee. Dat `decide` een
werktitel is (§13.7) hoeft dat niet op te houden — hernoemen binnen één repo is een refactor,
hernoemen over repo's heen niet.

### 14.6 Twee besluiten, en wat ze blokkeren

Allebei genomen; wat er nog open staat blokkeert stap 1 tot en met 5 niet.

1. ~~Taal van de rolwoordenlijst.~~ **Genomen 21-09-2026**: Nederlands, de vijf rollen van §4.3,
   `CLIENT` zonder trema omdat het type in de HMAC zit. Zie §13.2.
2. ~~De ECE-poort.~~ **Genomen 21-09-2026**: 0,05, met de voorwaarden in §10.1. Het tweede deel van
   de poort — het aanvaardbare terugvalpercentage — kan pas als de drempelcurve van §10.2 er ligt
   en blokkeert dus nog steeds stap 6.

**Randvoorwaarde bij stap 7.** De bronapplicatie moet de cliënt als `CLIENT` aanleveren in plaats
van `PERSON`. Vandaag kent het manifest alleen de cliënt en labelt die generiek; krijgt de
wederpartij via decide() wél een rol, dan ziet het externe model één partij mét en één zonder, en
die asymmetrie is zelf een signaal. Het is een eigen wijziging met een eigen omslagpunt, want het
type zit in de HMAC en het token verandert erdoor.
