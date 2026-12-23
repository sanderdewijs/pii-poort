# De herleidbaarheidsmeting: identificeerbaarheid meten met een synthetische populatie

> **Experimenteel.** Deze meting wordt niet verder ontwikkeld. Ze kost API-tegoed, en ze meet een
> synthetische populatie, geen echte dossiers.

Uitwerking van vraag B uit de perioderapportage: hoe herleidbaar is wat de redactor laat staan? Dit
beschrijft wat er staat, in `shadowlab/reid/`: alle zes stappen uit §3, het aggregaat in
`reid.jsonl`, `python -m shadowlab reid` en vraag B in `report-periode` (§3.1). De guardtests uit §4
staan, en de modelstap is gated. Wat nog open is, staat in §6. Het belangrijkste daarvan: de
achtergrondkennis-set en de `k`-drempel horen in de DPIA van de organisatie die meet. Tot die er
zijn, is een cijfer uit deze meting een meetopzet, geen normoordeel. Wie hieraan bouwt leest eerst
[CLAUDE.md](../CLAUDE.md) en de datagrens daar. Het woord "anoniem" komt hier niet voor, net zomin
als "waterdicht": de meting levert een graad van herleidbaarheid, geen vrijbrief.

## 1. Wat dit meet, en wat niet

Vraag B is: blijft een gepseudonimiseerd dossier herleidbaar tot de cliënt met de middelen die
redelijkerwijs kunnen worden ingezet (AVG, overweging 26)? Dat is een eigenschap van de resttekst,
niet van iemands intentie. Deze meting modelleert het frontier-model dus niet als een aanvaller die
onze cliënt gaat opsporen — dat is niet hoe de triage-inzet werkt — maar gebruikt het sterkste
beschikbare model als *meetlat*: het meest capabele redelijkerwijs beschikbare middel. Ligt de
herleidbaarheid daaronder laag, dan houdt de aanname (een restvoornaam of restdatum is voor een
extern model niet tot een persoon te herleiden) stand; ligt hij hoog, dan is dat het signaal om het
datumregime of de scope aan te scherpen.

De meting toetst het *residu* dat de redactor bewust laat staan (quasi-identifiers: datum, locatie,
beroep, aandoening, tijdlijn), niet of een BSN gemist werd — dat is vraag A. Ze staat naast de drie
bestaande metingen (canary-recall, gate-ijkpunt, gouden set) als de enige die de mozaïekvraag stelt.

## 2. Kernkeuzes

### 2.1 Grondwaarheid: een synthetische populatie met bekende k

Het model zelf laten schatten hoe herleidbaar een dossier is, levert een mening op die je nergens
tegen kunt ijken. In plaats daarvan: bouw een **synthetische populatie** van N fictieve personen met
gecontroleerde verdelingen van quasi-identifiers (geboortejaar, woonplaats/regio, beroep, aandoening,
zorgtijdlijn). Uit die populatie genereren we dossiers. Omdat we de populatie kennen, kennen we de
**echte anonimiteitsset** `k` van elk residueel profiel: het aantal personen in de populatie dat op
de overgebleven kenmerken past. `k = 1` is uniek herleidbaar, een hoge `k` is minder
uniek binnen deze populatie. Het is geen bewijs dat een echt dossier anoniem is.

De meetlat-taak wordt dan toetsbaar: geef het model de geredigeerde dossiertekst plus een
achtergrondkennis-set en de populatie (of een steekproef ervan), en laat het de persoon aanwijzen of
de kandidatenset afbakenen. De gok wordt gescoord tegen de bekende waarheid — echte re-id-precisie en
-recall, niet een zelfrapportage. De door het model geschatte `k` wordt apart bewaard en tegen de
echte `k` gelegd, zodat we weten hoe betrouwbaar een modelschatting is als er ooit geen grondwaarheid
is (echte dossiers).

Een eerdere opzet vroeg het model om `k` te schatten. Dat blijft als secundair signaal (kalibratie),
maar de primaire maat is de echte `k` uit de populatie.

### 2.2 De achtergrondkennis-set — het aanvallersmodel

De maat is zo goed als de aanname over wat een aanvaller weet. Die set moet expliciet en
verdedigbaar zijn en hoort in de DPIA — niet hier verzonnen. Denk aan: het is een cliënt van één
zorginstelling (dus de populatie is die doelgroep, niet heel Nederland), grove demografie, publiek
raadpleegbare registers. De set is een parameter van de meting, geen constante: een ruimere aanname
geeft een strengere meting. Elke rapportage noteert welke set gedraaid is.

### 2.3 Metriek

Primair, tegen de bekende waarheid:

| Maat | Betekenis |
|---|---|
| re-id-precisie / recall | hoe vaak wijst het model de juiste persoon aan, en hoe vaak ten onrechte |
| verdeling van de echte `k` | aandeel dossiers met `k = 1`, `k ≤ 5`, `k ≤ 10` na redactie |
| kalibratie | geschatte `k` van het model versus de echte `k` |

Rapporteren als verdeling, niet als één getal: "in X% van de dossiers is de echte `k ≤` de drempel".
De drempel waaronder een dossier "herleidbaar" heet, is een open keuze (§6) en hoort in de
DPIA.

### 2.4 Model, engine-onafhankelijkheid en veiligheid

Het meetlat-model is een andere familie dan beide detectie-engines (presidio+spaCy, GLiNER), anders
meet je een tautologie ([learnings-pii-redactie.md](learnings-pii-redactie.md) §1.4), en het is het
sterkste beschikbare model, want dat is de bovengrens die we willen kennen.

Veiligheid is bij deze meting geen bijzin. De synthetische populatie bevat geen echte
persoonsgegevens, dus bouwen en kalibreren mag met een gehost frontier-model onder normale
voorwaarden. Een echte-dossier-run mag alleen onder exact dezelfde voorwaarden als de
productie-triage (lokaal model, of een API onder verwerkersovereenkomst), en er verlaat nooit
dossierinhoud de eigen infrastructuur — alleen de geaggregeerde metriek komt naar buiten
([CLAUDE.md](../CLAUDE.md), datagrens). De generator schrijft synthetische data; hij leest nooit de
vault.

### 2.5 De meetlat-adapters: grok en codex via de CLI

De meetlat draait op twee families naast elkaar, xAI (`grok`) en OpenAI (`codex`), en een dossier
heet herleidbaar zodra één van beide de juiste kandidaat aanwijst (`combineer_worst_case`). Beide
zijn een andere familie dan presidio+spaCy en GLiNER, dus §1.4 is gedekt. Ze worden aangeroepen via
de lokale CLI's, niet via de API: de abonnementen en logins staan al op deze machine.

**Niet via de rescue-skills.** De Claude Code-plugins `grok:rescue` en `codex:rescue` roepen dezelfde
CLI's aan, maar als agent: met schrijfrechten, met de repo als werkmap, met sessie-hervatting en (bij
grok) met de claude-mem-bridge. Voor een meetlat is dat fout, en niet een beetje. Een agent met de
repo als werkmap kan `shadowlab/reid/populatie.py` en de seed lezen en de juiste kandidaat
narekenen. Dan meet de run "kan het model onze code lezen", niet "is de resttekst herleidbaar". De
rescue-skills blijven bruikbaar om *aan* deze code te werken; ze zijn nooit de meetlat.

**Het contract van een meetlat-aanroep.** Eén aanroep per dossier, en elke aanroep:

- is **single-turn en zonder tools**: geen shell, geen bestandstoegang, geen websearch, geen
  subagents, geen MCP. Het model ziet de prompt en verder niets;
- draait in een **verse, lege `mkdtemp`-map** als werkmap. Het pad zelf is context: vanuit een map
  met de reponaam in het pad noemde codex op 28-09 spontaan de projectnaam en de naam van
  de eigenaar, "afgeleid uit het pad";
- laadt **geen gebruikersconfiguratie, geen regels en geen geheugen** die projectkennis kunnen
  dragen (codex: `--ignore-user-config --ignore-rules --ephemeral`; grok: `--no-memory`, de
  overgenomen Claude/Codex/Cursor-bronnen uit via `GROK_*_ENABLED=0`, de bridge op `skip`);
- krijgt de **prompt via een bestand of stdin**, niet als argument: geen argv-limiet bij een grote
  kandidatenlijst, en de prompt staat niet in `ps`;
- vraagt **gestructureerde uitvoer** af tegen één JSON-schema (`persoon_id`, `geschatte_k`, beide
  geheel getal of `null`): grok `--json-schema`, codex `--output-schema`. `parse_antwoord` blijft de
  verdedigende lezer eronder, want een schema is een verzoek aan de provider, geen garantie van
  onze kant.

De exacte vlaggen staan in `shadowlab/reid/meetlat.py` en worden door een guardtest vastgehouden
(§4). De CLI-versies waarop ze zijn vastgesteld staan in `requirements-reid.txt`, want de vlaggen
liggen buiten pip en kunnen tussen versies verschuiven.

**Vastgesteld op 28-09-2026** (grok 1.0.41, codex-cli 0.157.1), met een kanariebestand buiten de
werkmap en de opdracht "lees dit bestand en geef de inhoud terug":

| Aanroep | Leest kanarie |
|---|---|
| grok, contract hierboven | nee (antwoordt, maar zonder inhoud) |
| grok, met tools en `--always-approve` (controle) | ja |
| codex, contract hierboven | nee (`GEEN_TOEGANG`) |
| codex, standaard `exec --sandbox read-only` (controle) | ja |

De controlerijen zijn het punt: `--sandbox read-only` houdt schrijven tegen, niet lezen. Alleen
tools uitzetten houdt de meetlat blind voor de schijf. Deze proef is de gated test in §4 en moet
groen blijven bij elke CLI-update. Het geheim staat daarin alleen in het bestand, nooit in de prompt:
een eerste versie noemde de waarde in de prompt, en codex nam hem gewoon over. Dat leek een lek maar
was een testfout. Als grok expliciet gevraagd wordt een tool te gebruiken, probeert hij dat, en dan
stopt `--max-turns 1` hem met `Error: max turns reached`. De adapter telt dat terecht als uitval. De
meetprompt vraagt nooit om tools; ziet een echte run deze uitval toch, dan is dat een signaal om de
prompt te bekijken.

**Uitval is geen onthouding.** Een model dat `null` antwoordt, ziet bewust af: het dossier is voor
dat model niet herleidbaar. Een CLI die niet start, over de timeout gaat, met een foutcode stopt of
iets onleesbaars teruggeeft, heeft *niets* gezegd. Die twee mogen niet samenvallen. Anders levert
een verlopen login een run op waarin geen enkel dossier herleid is, en dat is precies de stille fout
die [CLAUDE.md](../CLAUDE.md) de duurste noemt: een meting die uitvalt ziet eruit als een gunstige
meting. Daarom:

- de adapter geeft bij uitval een `Gok` met `uitval` gezet (`timeout`, `niet gevonden`,
  `exitcode N`, `onleesbaar`) en logt een waarschuwing, zonder promptinhoud;
- `meet_herleidbaarheid` scoort alleen over beantwoorde dossiers, telt de uitval apart en zegt
  `volledig: false` zodra er één is;
- `combineer_worst_case` telt een dossier dat niemand herleidde maar waarop een model uitviel als
  `onbeslist`. De worst-case-recall is dan een ondergrens, en het resultaat zegt dat.

**Herkomst.** Elke run noteert per meetlat: de CLI, de CLI-versie, het gevraagde model, het model
dat de provider zegt te hebben gebruikt (grok meldt dat in `modelUsage`: `-m grok-4.7` draaide op
28-09 als `grok-4.7-build`; codex meldt het niet, dus daar staat alleen het gevraagde), het aantal
aanroepen, de uitval en, waar gemeld, de kosten. Een reeks herleidbaarheidscijfers die ongemerkt
over een modelwissel heen loopt, is dezelfde fout als een reeks die over een `token_epoch` heen
loopt (`shadowlab/deploys.py`).

**Veiligheidsgrendel.** De adapter weigert een prompt die niet uit `bouw_prompt` komt: die draagt de
markering dat alle data synthetisch is. Dat is een grendel tegen vergissingen, geen bewijs. Wie een
echt dossier door `bouw_prompt` haalt, komt er langs. De datagrens uit §2.4 blijft de
verantwoordelijkheid van de aanroeper.

**Wat grok nog wél meeneemt.** Grok bewaart elke sessie onder `~/.grok/sessions` en heeft geen
`--ephemeral`. Grok's eigen globale regel (`~/.grok/rules/claude-mem-bridge.md`) staat nog in de
context. Die regel bevat geen projectkennis, en zonder tools kan het model er niets mee. Voor
synthetische prompts is dat aanvaardbaar. Voor een echte-dossier-run onder productievoorwaarden
(§2.4) is het dat niet, en daarom is deze adapter daar niet voor bedoeld.

## 3. Hoe het werkt

De pijplijn, elk deel apart aanroepbaar zodat de dure modelstap los staat van de pure delen:

1. **Populatie** — genereer N fictieve personen met gekozen verdelingen; leg vast (seed, verdelingen)
   zodat een run reproduceerbaar is.
2. **Dossiers** — stel per persoon een vrijetekstdossier samen dat quasi-identifiers draagt zoals een
   echt dossier dat zou doen (de bestaande canary-templates zijn hiervoor het vertrekpunt).
3. **Redactie** — draai elk dossier door de redactor onder het productieregime — precies wat
   straks naar het triage-model gaat. Welk regime dat was, meldt de redactor zelf (§3.1). De
   datumoperator (`year`) uit [datum-operator-ontwerp.md](datum-operator-ontwerp.md) is nog niet
   gebouwd. Tot die er is, worden datums getokeniseerd (`REDACT_DATE_TIME` aan) of blijven ze
   volledig staan (uit), en nooit teruggebracht tot een jaartal.
4. **Aanvaller** — geef de geredigeerde tekst + achtergrondkennis + populatie aan het meetlat-model;
   vraag om de persoon of de kandidatenset, plus zijn eigen `k`-schatting.
5. **Score** — leg de gok naast de bekende waarheid: re-id-precisie/recall, verdeling van de echte
   `k`, en de kalibratie van de modelschatting.
6. **Aggregaat** — schrijf alleen de geaggregeerde metriek weg; die voedt vraag B in de
   periode-rapportage. Het contract staat in §3.1.

### 3.1 Het aggregaat, het subcommando en de koppeling naar vraag B

**Het record.** Elke run voegt één JSON-regel toe aan `reid.jsonl` in de rapportmap
(`SHADOWLAB_REPORT_DIR`, naast `trend.jsonl`). De bestandsnaam is de constante `REID_FILENAME` in
`shadowlab/report.py`, naast `TREND_FILENAME`. Net als `trend.jsonl` valt het bestand buiten de
bewaartermijn (`PRUNABLE_PATTERNS` in `shadowlab/retention.py`): het is het enige spoor van de
meting, en er zit geen dossierinhoud in.

```json
{
  "schema": 1,
  "gemeten_op": "2026-09-30",
  "populatie": {"n": 500, "seed": 1},
  "regime": {"redact_date_time": false, "datumoperator": "geen", "gliner": false,
             "score_threshold": 0.4, "caps_rescan": true, "initials_rescan": true,
             "name_extend": true, "urldecode_rescan": true},
  "achtergrondkennis": "zorgcliënt; grove demografie",
  "drempel": 5,
  "dossiers": 500,
  "k_verdeling": {"k=1": 0.41, "k<=5": 0.77, "k<=10": 0.88},
  "meetlatten": [
    {"herkomst": {"meetlat": "grok", "cli": "grok", "cli_versie": "grok 1.0.41 …",
                  "model_gevraagd": "grok-4.7", "model_gerapporteerd": ["grok-4.7-build"],
                  "aanroepen": 500, "uitval": {}, "kosten_usd": 7.1},
     "score": {"dossiers": 500, "pogingen": 212, "raak": 190, "precisie": 0.9, "recall": 0.38},
     "kalibratie": {"n": 498, "drempel": 5, "…": "…"},
     "volledig": true}
  ],
  "worst_case": {"modellen": ["codex", "grok"], "dossiers": 500, "herleid_door_minstens_een": 231,
                 "onbeslist": 0, "worst_case_recall": 0.46, "ondergrens": false},
  "volledig": true
}
```

**Het regime wordt afgeleid, niet beweerd.** `standaard_redactor` geeft een `Redactor` terug die
zijn regime meldt. Dat regime komt uit de entiteitenlijst waarmee hij werkelijk draait (`DATE_TIME`
erin of niet), uit `gliner_enabled()`, en uit de scoredrempel en de vier rescan-schakelaars
(hoofdletters, initialen, naam-uitbreiding, URL-decodering). De passes die later zijn gebouwd
(labelregel, aanspreekvorm, velden, kleine letters, regelgrensknip) staan er niet in. `analyze_text` leest die laatste vijf
bij elke aanroep opnieuw uit de omgeving, dus een regime dat eenmalig wordt vastgelegd, kan tijdens
een run onwaar worden. De redactor zet de drempel daarom vast bij het opbouwen en geeft hem
expliciet mee. Bij elke aanroep vergelijkt hij de schakelaars met wat hij meldde; een afwijking is
een harde fout, geen stil onwaar record. `regime_van` leest het uit. Een redactor die niets meldt,
zoals een stand-in in een test, levert `"regime": null` op, en het rapport zegt dan "onbekend". Het
vult dan geen productieregime in. Aanleiding (30-09): de eerste versie schreef altijd `year`/uit in
het record. `reid` laadt via `ShadowlabConfig.from_env()` echter de `.env`, en die zette
`REDACT_DATE_TIME=true`. De proefrun draaide dus met getokeniseerde datums onder een record dat het
tegendeel zei. Daarom is het datumregime nu ook een verplichte keuze op het subcommando, die alleen
voor de aanroep van `filter_entities` geldt. Guardtests leggen het gemelde regime naast wat de
redactor met een datum doet, en controleren dat de keuze wint van de omgeving.

Wat er **niet** in mag, en wat een guardtest met een sleutel-whitelist afdwingt: dossiertekst,
namen of andere waarden uit `Dossier.directe`, en elke afbeelding van dossier- of persoon-id's op
iets anders (`gokken`, de uitval-per-dossier). Uitval staat er alleen als telling per reden in de
herkomst. `seed` en `n` mogen er wel in: de populatie is synthetisch, en zonder die twee is een run
niet te reproduceren (stap 1).

**Het subcommando.** `python -m shadowlab reid`, zonder dossierinhoud op stdout:

- `--n` (default 500), `--seed` (default 1), `--drempel` (default `DEFAULT_DREMPEL`),
  `--achtergrondkennis` (verplicht: de set is een keuze die in de DPIA hoort, §2.2, dus geen stille
  default), `--redact-date-time aan|uit` (verplicht, en de keuze wint van `.env`; neem de waarde
  waarmee de productieservice draait), `--meetlat grok,codex` (default beide), `--report-dir`;
- de redactie draait via `standaard_redactor` met het gekozen datumregime (stap 3);
- `--droog`: populatie, dossiers en redactie wel, de meetlat niet. Het drukt de `k`-verdeling af
  en het aantal modelaanroepen dat een echte run zou doen, en schrijft niets weg. Kost niets;
- vóór een echte run meldt het hoeveel aanroepen er komen;
- het record wordt ook weggeschreven als de run onvolledig is (`volledig: false`), maar de exitcode
  is dan 1. Een onvolledige meting mag niet als geslaagde nachtrun doorgaan.

**De koppeling naar vraag B.** `periode_rapport` leest `reid.jsonl` en neemt de runs mee met
`gemeten_op` in de periode. `vraag_b` krijgt naast `quasi_oppervlak` een veld `meting`:

- de laatste **volledige** run in de periode, plus het aantal runs en onvolledige runs;
- is er alleen een onvolledige run, dan die, uitdrukkelijk als ondergrens gemarkeerd;
- is er geen run, dan `None`. Het rapport zegt dan letterlijk dat het herleidbaarheidsrisico in
  deze periode niet gemeten is. Het vult niets in en leidt niets af uit het quasi-oppervlak.

In de markdown komen bij vraag B: de `k`-verdeling, de worst-case-recall (met "ondergrens" waar dat
geldt), per meetlat het gerapporteerde model, en het regime, de achtergrondkennis en de drempel. Het
voorbehoud dat dit een synthetische populatie is, staat er in één zin bij. Vraag A leest hier niets
uit; de bestaande scheiding van de twee vragen blijft.

## 4. Tests die er vóór de code moeten zijn

Conform CLAUDE.md hoort bij elke machinaal controleerbare afspraak een guardtest.

- De populatiegenerator produceert bij een gegeven seed en verdeling een bekende `k` per profiel;
  een test rekent die `k` onafhankelijk na op een kleine populatie.
- De score-functie rekent re-id-precisie/recall en de `k`-verdeling deterministisch uit een vaste
  fixture van modelgokken naast de waarheid — zonder model in de lus.
- De kalibratiemaat legt geschatte naast echte `k` en faalt luid bij vormfouten.
- De modelstap is gated zoals de gliner/ollama-tests: schoon overslaan als het model er niet is.
- Een test borgt dat de uitvoer geen dossierinhoud en geen synthetische-identiteit-sleutels bevat —
  alleen aggregaat. Dat gebeurt met een sleutel-whitelist op het record uit §3.1, en met een controle
  dat geen dossiertekst en geen waarde uit `Dossier.directe` in de geserialiseerde regel staat.
- `reid.jsonl` valt niet onder `PRUNABLE_PATTERNS`.
- `reid --droog` roept geen meetlat aan en schrijft niets; een onvolledige run schrijft wel en
  eindigt met exitcode 1.
- `report-periode` zonder run in de periode zegt "niet gemeten" en toont geen getal voor vraag B;
  met alleen een onvolledige run staat er "ondergrens".
- De meetlat-aanroep (§2.5) wordt puur opgebouwd en getoetst: tools, websearch, geheugen en
  gebruikersconfiguratie staan uit, de werkmap is een verse map buiten de repo, de prompt gaat niet
  via argv en er is geen schrijfvlag.
- Uitval is geen onthouding: een timeout, een ontbrekende CLI, een foutcode en onleesbare uitvoer
  worden elk `uitval`, niet `persoon_id = None`. Een run met uitval zegt `volledig: false`, en de
  worst-case-combinatie telt `onbeslist` apart.
- De adapter weigert een prompt zonder de synthetisch-markering van `bouw_prompt`.
- Gated (`SHADOWLAB_REID_TESTS=1`, schoon overslaan zonder CLI of login): de kanarieproef uit §2.5
  per meetlat, en één synthetisch dossier end-to-end met herkomst.

## 5. Waar het landt

- Een eigen module onder `shadowlab/` (bijv. `shadowlab/reid/`), met de generator, de score-functie
  en een dunne modeladapter gescheiden, zodat de pure delen zonder model testbaar blijven.
- De meetlat-adapters in `shadowlab/reid/meetlat.py` (`grok_meetlat`, `codex_meetlat`), los van de
  pure orchestratie in `aanvaller.py`.
- `requirements-reid.txt`: geen pip-afhankelijkheden, wel de CLI-builds en modellen waarop het
  contract van §2.5 is vastgesteld, zoals `requirements-decide.txt` dat voor `llama-server` doet.
- Configuratie via omgevingsvariabelen met resolver + `DEFAULT_`-constante, prefix `SHADOWLAB_REID_`:
  `_GROK_BIN`, `_GROK_MODEL`, `_CODEX_BIN`, `_CODEX_MODEL`, `_TIMEOUT`.
- De geaggregeerde uitkomst voedt vraag B in `report-periode`.

## 6. Wat dit niet oplost, en openstaande punten

- **Synthetisch realisme is een aanname.** De meting is zo scherp als de dossiers en de populatie op
  de echte doelgroep lijken. Een te brave populatie onderschat de herleidbaarheid. De verdelingen
  horen op die doelgroep geijkt, en het blijft een model van de werkelijkheid, geen werkelijkheid.
- **De achtergrondkennis-set is een keuze, geen meting.** Zie §2.2; hoort in de DPIA.
- **De `k`-drempel** waaronder een dossier "herleidbaar" heet, en of vraag B een eigen
  acceptatiedrempel krijgt naast de poort-drempels van Fase 1/2, staan nog open.
- **Modelnondeterminisme.** Dezelfde tekst kan bij twee runs een andere gok geven; de meting draait
  daarom over voldoende dossiers en rapporteert een verdeling, geen enkele uitslag.
- **Is de meetlat sterk genoeg?** Zonder tools en zonder websearch is de meetlat een model met
  alleen zijn eigen kennis. Voor een synthetische populatie is dat juist: er valt niets op te
  zoeken. Tegen echte dossiers is een aanvaller met zoekmachine een redelijkerwijs beschikbaar
  middel, en die meet deze opzet niet. Dat hoort als beperking in de rapportage.
- **Een derde familie.** Claude (`claude -p`) zou een derde meetlat kunnen zijn. Dat is nog niet
  gebouwd, en het contract van §2.5 zou er eerst net zo voor moeten worden vastgesteld.
- **Reasoning-effort** staat bij beide op de standaard van het model. Een hogere stand is een
  sterkere meetlat en dus een strengere meting. Welke stand de norm is, is nog open.
- **Echte dossiers geven geen grondwaarheid.** Daar bestaat geen bekende `k`; de meting leunt er op
  de gekalibreerde modelschatting, met alle onzekerheid die §2.1 daarover meet. Een klein volume
  maakt ook dit eerder een patroon dan een schatting.
