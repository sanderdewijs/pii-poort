# Learnings: PII-redactie voor LLM-triage in de zorg

**Doel van dit document:** de overdraagbare lessen uit de ontwikkeling en het finetunen van de
PII-redactor (Presidio-gebaseerd, Nederlandstalig, zorgcontext), als input voor een vergelijkbaar
traject op grotere schaal. Technisch publiek; elke les is verankerd in een meting. Peildatum: 2
augustus 2026.

---

## 1. Architectuurlessen

### 1.1 Detectieperfectie bestaat niet — ontwerp voor routering, niet voor 100%

Open-source PII-detectie haalt cross-domein F1 ≈ 0,5 (eigen benchmark-review, juni 2026);
commerciële claims van 0,92+ berusten op domeinadaptatie. De consequentie is architecturaal:
naast "redigeren" en "laten staan" is er een **derde uitkomst** nodig — *twijfel → geen
AI-verwerking, mens handelt af*. Zodra die routering bestaat (bij ons:
`verification_status = clean` als enige AI-waardige status), hoeft de detectie niet perfect te
zijn maar goed genoeg om te routeren. Dat verandert de hele risicodiscussie met een FG/DPO.

### 1.2 Gestructureerde data eerst: de manifest-laag is de sterkste detector

Wie de aanvrager ís, weet het systeem al uit het aanmeldformulier. Die gegevens (naam + losse
naamdelen, adres, postcode-varianten, telefoonvarianten, geboortedatum in vijf schrijfwijzen)
als `known_entities` meegeven aan de redactor is deterministisch, false-positive-vrij en dekt
het grootste lek-kanaal: mensen die hun *eigen* gegevens in vrije tekst herhalen. De
NER/patroon-lagen hoeven dan vooral nog *derden* te vangen — een veel kleiner probleem.
Les: investeer eerst in de koppeling bron-systeem → redactor, dan pas in slimmere modellen.

### 1.3 Lagen met verschillende foutmodi, met deterministische prioriteit

Opbouw: manifest > gevalideerde regex-patronen > NER (spaCy, en opt-in GLiNER in dezelfde laag).
Laagprioriteit wint altijd van score (een 0,85-NER-span verdringt nooit een 0,75-regex-span) —
dat maakt gedrag voorspelbaar en testbaar. De lagen zijn bewust *verschillend* van aard: regex
mist context, NER mist structuur, GLiNER mist checksums; gecombineerd vangnet in de meting:
**96,3%** van de gemiste items, waar geen enkele laag solo boven ~65% kwam.

### 1.4 Verificatie moet onafhankelijk zijn — anders is het een tautologie

Een verificatiegate die herscant met dezelfde engine die de redactie maakte, vindt
deterministisch niets nieuws. Onze `/v1/verify` draait daarom een **andere** detector (GLiNER)
dan het redactiepad (spaCy+regex), los van elkaar configureerbaar. Generiek
principe: de waarde van een controle-laag = wat hij *anders* doet dan de productielaag.

### 1.5 Overlap-resolutie: bijsnijden, nooit weggooien

De klassieke greedy non-overlap-selectie gooide een grote NER-span integraal weg zodra hij een
kleinere regex-span overlapte — waardoor het níet-overlappende deel ongeredigeerd achterbleef:
`"Kerkstraat 8, 3811 ER Amersfoort"` (ADDRESS 0,99) verloor van `"3811 ER"` (NL_POSTCODE 0,50)
en *"Kerkstraat 8, "* lekte. Fix: verliezende spans worden bijgesneden tot hun restanten
(min-heap, zelfde sorteerorde, vault-waarde = restant-tekst), die opnieuw meedingen. Dit lek
zat er los van GLiNER al in en is generiek voor elke span-selectie-architectuur.

---

## 2. Recognizer-lessen (Presidio/NL-specifiek)

### 2.1 Case-gevoeligheid is een detectiesignaal

`1000 mg` vs `1012 EN`: doseringen en stopwoorden zijn kleine letters, echte postcodes
hoofdletters. Een case-sensitieve suffix-denylist loste de dosering-als-postcode false positive
op zonder recall te verliezen. Twee valkuilen daarbij:
- de eerste versie was case-insensitief en verwierp daardoor échte postcodes (productie-incident);
- **Presidio's `PatternRecognizer` matcht standaard met `re.IGNORECASE`** — een `[A-Z]`-patroon
  matcht dus gewoon kleine letters tenzij je `global_regex_flags` expliciet zet.

### 2.2 Checksums zijn de beste poortwachters — maar valideer alleen negatief

Elfproef (BSN) en mod-97 (IBAN) verwerpen look-alikes vrijwel gratis (1/11 vals-positief-kans
bij elfproef). Conventie: `validate_result` geeft `False` (verwerp) of `None` (neutraal), nooit
`True` — een `True` pint de score op maximum en overschrijft de context-weging. Deze
subtiliteit veroorzaakte eerder een BSN/RSIN-verwisseling.

### 2.3 Zonder scoredrempel redigeert álles

Presidio's default drempel is 0. Een KvK-patroon (`\b\d{8}\b`, basisscore 0,20, geen validatie)
redigeerde daardoor elk 8-cijferig getal — datums, dossiernummers. Drempel 0,4 + contextboost
(±0,35) maakt contextwoorden betekenisvol: kale ruis valt weg, "kvk 12345678" komt er wél
doorheen. Zet de drempel vóór je recognizers gaat tunen; anders tune je tegen ruis.

### 2.4 Notatievarianten zijn geen randgeval maar de norm

BSN met punten (`999.997.373`), streepjes of spaties is normale dossiernotatie en werd volledig
gemist (7/91 in de eerste meting; de spatievariant werd slechts *toevallig* gered door een
DATE_TIME-misclassificatie). Patroon: 3-3-3-groepen met **uniforme** separator via backreference
(`\d{3}([.\- ])\d{3}\1\d{3}`) — gemengde separators matchen bewust niet — met de elfproef als
filter die ook geldbedragen (`100.000.000`) eruit houdt. Zelfde les gold voor e-mails in
URL-encoding (`%40` verslaat elke @-regex).

### 2.5 Gulzige patronen eten labels op

`\b[A-Z]{2,3}[ -]?\d{6,9}\b` (polisnummers) matchte ook `BSN 999990111` als geheel; na
overlap-trim bleef het wóórd "BSN" als polis-token achter — geen lek, wel contextvernietiging
plus vault-vervuiling. Fix: separator alleen toestaan als het letterdeel niet in een
label-denylist staat (BSN, KVK, NR, REF, …). Generieke les: over-redactie is een échte kost
(LLM-begrip, vault-hygiëne), geen gratis veiligheidsmarge.

### 2.6 GLiNER: sterk, mits gekalibreerd

`urchade/gliner_multi_pii-v1` (~200M, CPU ~200 ms/tekst) dichtte precies de gaten die regex+
spaCy structureel missen: straatadressen, kale achternamen na rolwoorden, namen in JSON/URL-
context, en het onderscheid persoon/instelling ("zoon Kevin" vs "afdeling Stroke Care"). Drie
kalibratie-lessen uit de probe:
- **drempel 0,6**: echte entiteiten scoorden 0,74–1,00; de grensgevallen-FP's ("ik" 0,55,
  "Als kind" 0,54) net eronder;
- **pronoun/rolwoord-denylist** blijft nodig ("Ik" scoort als persoon tot 0,94);
- **label-selectie is beleid**: het "location"-label vangt steden (dubbelop met spaCy) maar ook
  ziekenhuisnamen — in het redactiepad weggelaten, in het meet-vangnet juist aan.
Upgrade-valkuil: Presidio's ingebouwde `GLiNERRecognizer` **muteert** zijn labellijst en voegt
gevraagde entity-types (LOCATION, ORGANIZATION) stilzwijgend toe; onze subclass schermt dat af.
Resources: reken ±1,5–2 GB RAM per proces dat het model laadt — en let op de vermenigvuldiger
bij meerdere uvicorn-workers (analyzer-cache is per proces).

### 2.7 LLM als detector: alleen met een hallucinatiefilter

Lokale LLM-detectie (qwen3:14b, dual-pass, temperature 0) vangt een dunne maar reële staart die
niets anders ziet: URL-encoded namen, namen over regeleinden, adresresten — 14 unieke vangsten
op 135 lekken. Onmisbare disciplines: **verplichte substring-verificatie** (elke geclaimde quote
moet letterlijk in de bron staan; 9 hallucinaties weggegooid op ~254 passes), twee verschillende
prompts waarvan de unie telt, `<think>`-blokken strippen vóór JSON-parsing, en parse-fouten
tellen in plaats van crashen. Kosten: ~25 s/record op een M-serie Mac — geschikt voor offline
meting, niet voor inline verificatie.

### 2.8 Het echte lek is de onvolledige span, niet de gemiste entiteit (`08-08-2026`)

Zeven nachten shadowlab leverden 253 gedeeltelijke lekken op, en het patroon was 100% consistent:
**135× ADDRESS** (altijd de straatnaam; postcode altijd gemaskeerd, stad meestal), **87× PERSON**
(altijd de achternaam), **24× EMAIL_ADDRESS** (`%40`), **7× NL_PHONE** (gegroepeerde cijfers).
Niet één keer glipte een hele entiteit ongezien voorbij. De redactor vond stelselmatig het
*anker* en dekte de rest niet — en `select_spans` snijdt overlappende kandidaten alleen bij, het
breidt ze nooit uit, dus wat incompleet binnenkomt blijft incompleet.

Drie generieke lessen:

1. **Een anker dat je al betrouwbaar vindt, is gratis dekking voor zijn omgeving.** De postcode
   werd 135 van de 135 keer gemaskeerd. Door het patroon om dat anker heen te leggen (straat +
   nummer + postcode + stad als één span) verdween de hele categorie zonder gazetteer, zonder
   straatnamenlijst en zonder dekkingsgat voor onbekende straten.
2. **Positioneel verslaat lexicaal.** spaCy levert op "Ilse de Veenuhizen" de span `'Ilse de'`:
   het tussenvoegsel zit er al in, alleen het woord erna ontbreekt. De ontbrekende stap is dus
   niet "herken deze achternaam" maar "neem het hoofdletterwoord dat erachter staat mee". Een
   positionele regel heeft geen vocabulaire nodig en loste daarmee de verschrijvingen
   (`Veenuhizen`, `Sterrenubrg`) en de over-regels-afgebroken namen gratis mee op — categorieën
   waar fuzzy matching voor was overwogen.
3. **Lengte-behoudende normalisatie is de goedkope uitweg uit encoding.** Percent-decoderen maakt
   tekst korter en dwingt tot offset-hermapping plus een vault die iets opslaat wat nergens in de
   brontekst staat. `%20` → drie spaties houdt alle offsets 1-op-1 geldig. Waar het leesteken
   binnen die drie tekens staat is niet vrijblijvend: `%27` → `"  '"` houdt `'t` bij elkaar als
   tussenvoegsel, `%2E` → `".  "` houdt de punt bij het woord ervóór.

Resultaat over 520 canary-injecties: strikte recall 90,7% → 98,6%; ADDRESS, EMAIL_ADDRESS en
NL_PHONE naar 100%, PERSON van 77,8% naar 96,7%. De golden-corpus-baseline verschoof geen enkel
cijfer op de naam-uitbreiding — 51 records en 28 gated negatieven leverden geen enkele nieuwe span
op. Dat is het bewijs dat de precisieremmen (leestekens als harde stop, risicovolle voorzetsels
alleen mét lidwoord, hergebruikte denylist, tokenbudget) hun werk deden.

Wat er niet mee opgelost is: negen volledig gemiste namen in `embedded_json`, waar spaCy geen
zinscontext heeft. Dat is een NER-probleem, geen span-probleem, en dus een andere ingreep.

---

## 3. Meetlessen (de belangrijkste sectie)

### 3.1 Substring-recall is een illusie — meet strikt

Onze eerste metriek ("surface form staat niet meer als substring in de output") rapporteerde
89,8% recall; ADDRESS zelfs 100% — terwijl er geen ADDRESS-recognizer bestónd. Wat er gebeurde:
de postcode bínnen het adres werd geredigeerd, waardoor de volledige surface-match brak en
straat + woonplaats leesbaar achterbleven als "succes". Strikte herclassificatie
(schoon / deels / gemist, fragmentheuristiek op hele woorden ≥4 tekens) gaf **74,4%**. Les:
elke redactiemetriek moet deellekken als lek tellen, anders meet je je eigen tokenisatie in
plaats van je privacy. De strikte definitie legde binnen een dag twee productielekken bloot
die de oude meting maskeerde.

### 3.2 Canaries met seed: van gevoel naar bewijs

Synthetische canaries (elfproef-geldige test-BSN's uit het RvIG-bereik, fictieve namen met
tussenvoegsels, drie moeilijkheidstiers plain/embedded/mangled) door de *echte* productieroute,
met een **seed** zodat een herhaalmeting over exact dezelfde waarden gaat. Daarmee werd een fix
dezelfde dag aantoonbaar: polisnummer-recall **24% → 100%** tussen batch 1 en batch 2. Zonder
seed vergelijk je steekproeven; met seed vergelijk je configuraties.
Kanttekening: canaries meten alleen wat de templates bevatten — het is een blinde vlek voor
onbekende patronen in echte tekst. Dat is de bewuste prijs voor "geen cliëntdata verlaat de
server"; de LLM-laag in het vangnet compenseert deels.

### 3.3 Golden corpus als span-exacte regressiepoort

Handgeschreven, geannoteerde casusfragmenten (38 op de peildatum, daarna uitgebreid) met inline-markers (moet-geredigeerd /
mag-niet-als-type-X / bekende-kwestie) draaien in de CI tegen het exacte service-pad. Twee
spelregels die het systeem eerlijk houden: **gegate markers worden nooit stilzwijgend
gedegradeerd** (een `?` toevoegen mag alleen gedocumenteerd), en **empirie beslist over
promoties** (markers die aantoonbaar slagen worden gegate, zodat gedrag vastklikt). De poort
had twee eerdere productie-incidenten vóór de commit gevangen.

### 3.4 Dataminimalisatie in de meetketen zelf

De exportbatch bevat geredigeerde tekst — en een gemiste naam staat daar per definitie in. Dus:
filter **in SQL** (post-filteren ontsleutelt alsnog in procesgeheugen), géén export zonder
expliciet filter of `--all`-vlag (echte tekst exporteren is een bewuste handeling, geen
default), per-filterstroom een eigen cursor + submap (streams kunnen elkaars voortgang niet
opeten), canaries ook op `source` onderscheidbaar, en export-then-delete. Master key en
originelen verlaten de server nooit; alleen bij een bevestigde vondst wordt gericht per
request-id een origineel opgevraagd.

### 3.5 Een metriek die *bijna* de goede vraag beantwoordt, is gevaarlijker dan geen metriek

Het einddoel van de keten is niet "alles redigeren" maar routeren: alles pseudonimiseren, of
betrouwbaar bepalen dát er iets bleef staan en die zaak naar een mens sturen (§1.1). Voor dat
tweede stond `analyse-recall` in het rapport — gevangen lekken / lekken — en dat leek het
antwoord. Vier manieren waarop het net naast de vraag zat:

- **Eenheid.** Het telde per injectie-span; de gate beslist per zaak. Een record met twee lekken
  waarvan er één gezien wordt is correct doorgezet. Per span 44/45, per record **45/45**.
- **Subject.** Het was de héle stapel. De vraag ging over één lokale LLM: per record ollama
  **26/30 (87%)**, gliner 27/30, presidio 4/30 — waar het rapport 100% liet lezen.
- **Geen kostenkant.** Alles doorzetten haalt 100% recall. Op canary-nachten met nul lekken
  markeerde de stapel toch 26 van de 100 records, en op productie zou ook een flink deel van
  de zaken naar een mens gaan. Dat stond nergens.
- **Fail-open onzichtbaar.** De Ollama-laag slaat een chunk over bij een time-out en het record
  oogt schoner dan het is. De teller landde in de summary-JSON maar werd nooit gerenderd; eenmaal
  stond er `parse_failures: 1` op échte cliënttekst, zonder één woord erover in het rapport.

Les: bij elke metriek expliciet opschrijven *welke beslissing* hij ondersteunt, in welke eenheid
die beslissing valt, en wat het kost als hij ja zegt. Een cijfer dat de goede vorm heeft maar de
verkeerde eenheid telt, wordt geloofd — juist omdat het klopt.

### 3.6 Succes verhongert je meting — bouw een corpus dat accumuleert

De gate-meting leeft van lekken. `strict_recall` staat op 97–100%, dus vier van de laatste tien
nachten leverden nul lekken en een lege gate-meting. Erger: de lekken die er wél waren,
verdwenen met de batch mee, want dataminimalisatie wist de geredigeerde tekst na analyse.

De rekensom die het beslissend maakte: 30 onafhankelijke lek-records — niet 45. De
zondagrun injecteert 300 canary's met een vaste seed, bewust, zodat die trendlijn
recognizer-wijzigingen meet in plaats van steekproeftoeval. Voor de recall-trend is dat precies
goed; voor gate-bewijs is dezelfde meting twee keer zien geen twee waarnemingen. Een reeks die
voor het ene doel goed is opgezet, is niet vanzelf te poolen voor het andere. Nul missers op 30 draagt via de regel
van drie een miskans van hoogstens ~10%. Voor ≤0,1% zijn er ~3.000 nodig; bij ~1,7 lek-records
per nacht is dat vijf jaar.

Daarom een vaste ijkset naast de nachtrun, die *aangroeit* in plaats van te verlopen: elk lek
wordt bevroren vóór de wis-stap, gededupliceerd op de tekst-hash, met een schoon corpus ernaast
voor de vals-positieven. Zie [shadowlab-gate-ijkpunt.md](shadowlab-gate-ijkpunt.md).

Les: als de metriek die je einddoel bewijst gevoed wordt door fouten, dan maakt elke verbetering
je bewijs zwakker. Dat is geen reden om minder te verbeteren — het is een reden om het bewijs
apart te bewaren van de nachtelijke meetstroom.

### 3.7 "100%" is een aantal, geen percentage

Op de vraag of we 100% betrouwbaar kunnen bepalen dat er een residual is, is het eerlijke
antwoord nooit een puntgetal. 30/30 met een Wilson-ondergrens van 88% is de uitspraak; de
normale benadering geeft daar een interval van breedte nul en suggereert zekerheid die er niet
is. Het rapport zet er daarom bij hoeveel waarnemingen er nog ontbreken voor de beoogde
miskans. Een percentage nodigt uit tot "dus het werkt"; een ontbrekend aantal doet dat niet.

### 3.8 Meet beide foutrichtingen, anders optimaliseer je er één kapot

Shadowlab keek anderhalve maand lang uitsluitend naar wat er in de tekst *overbleef*. Wat de
redactor had wéggehaald, kwam nooit in beeld — terwijl `log_shadow` de volledige beslissingslijst
al meestuurde (`start/end/type/layer/score/recognizer` per vervangen span) en de exporteur die als
`spans` in elk batchrecord zette. Anderhalve maand lang stond die data in elke batch en las niets
in `shadowlab/` hem.

Het gevolg is niet neutraal: een meetopstelling die alleen recall ziet, duwt elke afweging één
kant op. Drempel omlaag, recognizer agressiever, meer wegredigeren — de cijfers worden mooier en
de tekst wordt onbruikbaar voor het triagemodel, zonder dat iets dat laat zien.

Eén valkuil bij de uitvoering: de span-offsets verwijzen naar de **originele** tekst, en die
verlaat de VPS nooit. De uitlijning is wel reconstrueerbaar (spans zijn niet-overlappend en op
positie gesorteerd, dus het k-de token in de geredigeerde tekst hoort bij `spans[k]`), maar alleen
als de aantallen kloppen. Wijken ze af, dan wordt er niets toegewezen en telt het record als
`unaligned`. Half uitlijnen zou over-redactie aan de verkeerde recognizer toeschrijven, en dan
tunet iemand maanden later de verkeerde drempel.

### 3.9 Een filter dat je review voedt, hoort zelf gemeten te worden

`scripts/shadowlab_inspect_misses.py` bevat een handgeschreven `fp_reason()` met veertien
categorieën bekende valse positieven (ziektenaam, familiewoord, briefwending, beroep/rol …). Dat
filter haalt vondsten weg vóórdat een mens ze ziet. Nuttig — zonder dat filter verdrinken de echte
lekken. Maar of het gelijk had, wist niemand: het is nooit tegen een menselijk oordeel gehouden.

Het verdict-grootboek draait dat om. De heuristiek levert een `predicted_fp_reason`, de mens een
oordeel, en het verschil is meetbaar: **verborgen-lek-aandeel** = hoe vaak het filter een écht lek
uit de review hield. Zolang dat getal niet bestaat, is elk filter in een reviewketen een aanname
die zich voordoet als opruiming.

Algemener: alles wat bepaalt *wat een reviewer te zien krijgt*, is onderdeel van het meetinstrument
en hoort dezelfde verantwoording te dragen als de detectie zelf.

### 3.10 De eerste reviewronde betaalde zichzelf terug in drempels

De eerste ronde leverde drie wijzigingen op die geen van drieën op gevoel te nemen waren:

**Eén filterregel bleek gevaarlijk, de andere niet.** Het enige echte lek dat `fp_reason()`
verborg, kwam van `familie-/relatiewoord` — die classificeert op de
héle gedetecteerde tekst, dus "mijn moeder ⟨naam⟩" verdwijnt zodra het relatiewoord matcht. Een
aanscherping bedenken op n=1 is gokken; die regel uit de filterset houden en blijven meten is dat
niet. De andere mogen nu wél automatisch filteren (`review --filter`), wat de wachtrij flink
inkort.

**Een drempel stond één teken te krap.** De maskerregel eiste "minder dan 3 tekens naast de
###-reeks", terwijl bijna alle gevallen letterlijk `BSN` + masker waren — precies drie. De
grootste ruisgroep glipte er dus net langs. Nu op aandeel (≥50% masker), en dezelfde grens zit in
de analyse-pipeline zodat maskervondsten niet meer als residual tellen.

**Een cijfer meette twee dingen tegelijk.** LOCATION en DATE_TIME worden gedetecteerd maar bewust
niet geredigeerd; een reviewer die daar "lek" antwoordt bedoelt "ja, dat is echt een datum". Een
flink deel van de lekken was van dat soort, en ongesplitst tilden ze de precisie op.

En de bevestigde lekken binnen redactie-scope wezen dezelfde kant op: bijna allemaal
stonden ze pál naast waarden die de redactor wél had weggehaald, en meerdere achter een kopregel met
dubbele punt. Geen enkel canary-sjabloon injecteerde die vorm — de fout was dus structureel
onmeetbaar. Vijf nieuwe sjablonen dekken hem nu af, met synthetische waarden; cliënttekst reist
niet mee, alleen de vorm.

Les: een reviewronde levert niet alleen precisie op. Hij levert de *getallen waarop je drempels
mag verschuiven* — en laat zien welke van je aannames de gevaarlijke was.

### 3.11 Een model als meetlat moet blind zijn, en "read-only" is niet blind

De herleidbaarheidsmeting gebruikt grok en codex als meetlat: kan het sterkste beschikbare model
een cliënt herleiden uit wat de redactor laat staan? De voor de hand liggende route liep via de
rescue-skills van Claude Code, en die was fout. Die skills draaien het model als agent met de repo
als werkmap. Daar staan de populatiegenerator en de seed. Zo'n meetlat rekent het antwoord na in
plaats van het af te leiden, en dan meet je "kan het model onze code lezen".

Gemeten op 28-09 met een kanariebestand buiten de werkmap. Zowel grok met tools als codex met
`--sandbox read-only` lazen het gewoon. Een read-only sandbox houdt schrijven tegen, geen lezen.
Pas met tools uit (`grok --tools ""`, `codex --disable shell_tool`) bleef het bestand onzichtbaar.

Een tweede bron zat in de werkmap. Vanuit de scratchpad-map noemde codex spontaan de projectnaam en
de naam van de eigenaar, "afgeleid uit het pad". Het pad van de werkmap is context. De adapter
werkt daarom in een verse `mkdtemp`-map en weigert een tempmap met de projectnaam erin.

De kanarietest zelf had ook een fout. De eerste versie noemde de geheime waarde in de prompt, en
codex nam hem over zonder iets te lezen: een vals lek. Het geheim staat nu alleen in het bestand.

Les: bij een model als meetinstrument is de vraag niet alleen wat het weet, maar ook wat het kan
zien. Toets dat met een kanarie die het model niet kan raden. Blijf die toets draaien bij elke
CLI-update, want de vlaggen liggen buiten pip.

### 3.12 Uitval is geen onthouding

Een meetlat die `null` antwoordt, ziet bewust af: dat dossier is voor dat model niet herleidbaar.
Een CLI die niet start, over de timeout gaat of iets onleesbaars teruggeeft, heeft niets gezegd. De
eerste opzet maakte van beide `Gok(None, None)`. Een verlopen login had dan een run opgeleverd
waarin geen enkel dossier herleid is: een meting die uitvalt, ziet eruit als een gunstige meting.
Nu telt uitval apart, en een run met uitval zegt `volledig: false`. Over meerdere modellen heen wordt
de worst-case-recall een ondergrens zodra er een dossier `onbeslist` is.

Les: geef "het instrument zweeg" een eigen waarde, los van "het instrument zag niets". Valt dat
samen, dan verschuift elke storing de uitkomst naar de gunstige kant.

### 3.13 Een record dat zijn regime beweert in plaats van afleidt, liegt stil

Het reid-aggregaat schreef in elke regel `"regime": {"datumoperator": "year", "redact_date_time":
false}`. Beide waren onwaar. De datumoperator bestaat nog niet. En `reid` laadt via
`ShadowlabConfig.from_env()` de `.env`, met daarin `REDACT_DATE_TIME=true`. Daarna deed de
`os.environ.setdefault("REDACT_DATE_TIME", "false")` in de redactor niets. De proefrun van 30-09
tokeniseerde dus datums onder een record dat het tegendeel zei. Geen test faalde, want het record
werd nergens naast het gedrag gelegd.

Dezelfde week kwam er nog zo'n fout boven. `standaard_redactor` beloofde in zijn docstring een
wegwerpvault, maar las `VaultConfig.from_env()`, en op de VPS is dat de productievault.

Nu meldt de redactor zijn regime zelf, afgeleid uit de entiteitenlijst waarmee hij draait. Een
redactor die niets meldt, levert `null` op, en het rapport zegt dan "onbekend". Het datumregime is
een verplichte keuze op het subcommando, die wint van `.env`. Een guardtest legt het gemelde regime
naast wat de redactor met een datum doet.

Les: een metagegeven in een meetrecord is zelf een meting. Leid het af van wat er draaide, niet van
wat er bedoeld was, en toets het tegen gedrag. Een `setdefault` is geen configuratie, zodra iets
anders eerder de omgeving vult.

---

## 4. Proceslessen

- **De meetlus is het product.** Fix → herhaalmeting met zelfde seed → delta aantonen, alles op
  één dag. Zonder die lus was elke recognizer-wijziging een geloofsartikel geweest.
- **Nooit tunen of trainen op echte cliëntdata.** Synthetisch + canaries + golden corpus bleek
  voldoende voor alle kalibratie tot nu toe; het houdt de AVG-discussie schoon en de metingen
  deelbaar.
- **Over-redactie expliciet meemeten.** Naast recall ook de false positives bewaken (corpus-
  negatieven: doseringen, medicijnnamen, ziektenamen, jaartallen) — het triagemodel moet de
  tekst nog kunnen begrijpen. Op productiedata kan dat zonder één teken cliënttekst te
  verplaatsen: de beslissingslijst van de redactor zit al in de batch (§3.8).
- **Het oordeel van de reviewer is meetdata, geen bijproduct.** Leg het vast als beslissing
  (request_id, span, type, recognizer, oordeel) en nooit als tekst. Het grootboek blijft dan bruikbaar
  nadat de snippets zijn gewist. Het is wel gepseudonimiseerd en niet anoniem: via `request_id` is het
  aan een dossier te koppelen zolang dat bestaat. Leg er dus een eigen bewaartermijn voor vast.
- **Documenteer de "waarom" bij elke afwijzing** (denylists, drempels, geaccepteerde
  regressies). Elke waarde in dit systeem heeft een meting of incident als herkomst; dat maakt
  audits en overdracht triviaal.
- **Bewaar wat je meting voedt, niet alleen wat je meting oplevert.** Dataminimalisatie wiste
  de geredigeerde batches na analyse — inclusief de zeldzame lekken waar het gate-bewijs van moet
  komen. Synthetisch meetmateriaal mag (en moet) een ander bewaarregime hebben dan cliënttekst.
- **Een trendbestand zonder noemers is geen bewijsmateriaal.** `trend.jsonl` droeg alleen
  verhoudingen; na de bewaartermijn zijn de summaries weg en is geen enkele pooling of
  herberekening meer mogelijk. Zet de tellers in de trendregel, niet alleen de ratio.
- **Trend begint pas bij een eerlijke metriek.** Cijfers van vóór de strikte definitie zijn
  geen geldige referentie; wij hebben de trendreeks bewust opnieuw laten beginnen.

## 5. Vertaling naar een opzet op grotere schaal

1. Zelfde gelaagdheid, maar server-side: manifest-koppeling met het bronsysteem, gevalideerde
   NL-recognizers, en GLiNER inline in het **verificatiepad** (±2 GB RAM per proces, CPU
   volstaat). LLM-detectie als periodieke offline meting, niet inline.
2. Routering als veiligheidsmodel: alleen geverifieerd-schone teksten naar het LLM; al het
   andere expliciet naar de menselijke route. De gate is een règel, geen best effort. Meet die
   gate ook als règel: per zaak, per laag, mét vals-positieven en mét het aantal waarnemingen dat
   de claim draagt — op een vast corpus dat aangroeit, niet op de nachtstroom.
3. Continu meten met geseede canary-campagnes door de productieroute, strikte metriek,
   trendbestand als FG/DPO-verantwoording. Meetdata-export synthetic-only by default.
4. Regressiepoort in CI met een domein-specifiek golden corpus; uitbreiden bij elk incident
   (elke productiebevinding wordt een gegate marker).
5. Reken op domeinspecifieke verrassingen (polisnummers, notatievarianten, URL-encoding) —
   plan de eerste weken als meet-en-dicht-cyclus, niet als afgeronde oplevering.
