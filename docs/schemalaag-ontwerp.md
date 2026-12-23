# Schemalaag voor gestructureerde payloads — contract

Ontwerp voor een vierde detectielaag: de verzender declareert per veld in een JSON-payload wat de
redactor met dat veld moet doen. Bedoeld voor gestructureerde metadata die een RAG-index in gaat.

> **Stand: 10 augustus 2026. Dit is een contract, geen beschrijving.** Er is nog geen regel code voor
> deze laag en er is nog geen verzendende partij. Alles hieronder is een afspraak vooraf. Zodra de
> laag gebouwd wordt, moet dit document dezelfde behandeling krijgen als
> `docs/shadowlab-ontwerp.md`: een guardtest die faalt als de code eraan voorbij loopt (zie §13).

## 1. Aanleiding

Twee dingen kwamen samen.

**De redactor krijgt vandaag geen JSON te zien.** Bij het onderzoek naar de canary-missers van
9 augustus bleek dat de aangesloten applicaties uitsluitend vrije-tekstvelden sturen: een
casusbeschrijving, medische voorgeschiedenis en medicatie. Alle bekeken snippets uit de
productiesteekproef waren proza: geen JSON, geen `key=value`, geen stacktraces. De
`embedded_*`-canary's in `shadowlab/canary/templates.py` modelleren dus een integratie die niet
bestaat.

**Er is wel een concrete casus voor die integratie.** Hoe kan gestructureerde metadata uit
rechtsbijstandsdossiers een RAG in, met PII-redactie erbij? De kern van dit ontwerp: sommige keys
hebben een waarde die altijd PII is, sommige hebben tekstwaarden die PII kunnen bevatten, en sommige
zijn aantoonbaar PII-vrij en mogen direct gebruikt worden.

Dit document legt alleen het contract vast. Er is geen voorbeeldpayload beschikbaar, dus het contract
moet klein genoeg zijn om zonder die data goed te zijn — en het is nu juist het contract dat een
verzendende partij nodig heeft om te kunnen beginnen.

## 2. Uitgangspunten

1. **Een positiedeclaratie is sterker dan elke detectie.** Weet de verzender dat een bepaald pad in
   de payload een BSN bevat, dan is dat geen kansrekening meer. Op gedeclareerde velden is de recall
   100% per constructie.
2. **Het schema is een precisielaag, geen veiligheidsgrens.** Wat niet gedeclareerd is, gaat door de
   bestaande pijplijn. Een onvolledig schema kost nauwkeurigheid, nooit een lek. Zie §5.
3. **Fail closed op elke twijfel.** Kan een veld niet betrouwbaar worden ontleed of teruggemapt, dan
   wordt het integraal geredigeerd in plaats van gedeeltelijk of niet.
4. **Deze laag vervangt het manifest niet.** Zie §3; ze werken op verschillende assen en de
   schemalaag heeft het manifest zelfs nodig om bruikbare uitvoer te geven (§9).
5. **`text` blijft de eenheid van de API.** Dit is een nieuwe spanbron, geen nieuw API-paradigma
   (§10).

## 3. Waarom dit een aparte laag is

De redactor kent al een declaratielaag — het manifest (`app/manifest.py`). De verleiding is om dit
daarin te proppen. Dat zou een fout zijn, want ze declareren iets anders:

| | Manifest | Schema |
|---|---|---|
| Declareert | een **waarde** ("deze string is PII") | een **positie** ("wat hier staat is PII") |
| Vindt via | tekstmatching over de hele tekst | padresolutie in de payload |
| Vereist | dat de beller de waarde al kent | niets — de waarde mag onbekend zijn |
| Recall | zo goed als de aliassen die zijn meegegeven | 100% op het gedeclareerde pad |
| Werkt op | vrije tekst | gestructureerde payloads |

Twee assen die elkaar niet overlappen. Het manifest blijft precies zo nuttig als het nu is: het is de
enige manier om een naam te vangen die *ergens in een verhaal* opduikt. De schemalaag kan dat niet,
want die kent alleen paden.

## 4. De drie disposities

| Dispositie | Betekenis | Gedrag |
|---|---|---|
| `redact` | de waarde ís de PII | hele veldwaarde wordt één token; de analyzer draait niet op dit veld |
| `scan` | vrije tekst die PII kán bevatten | veldwaarde gaat los door de analyzer, spans landen in de ruwe tekst |
| `pass` | aantoonbaar PII-vrij | spans die volledig binnen dit veld vallen worden onderdrukt |

`pass` onderdrukt spans en botst daarmee met "lagen zijn additief" (`CLAUDE.md`). Hij mag pas gebouwd
worden met een eigen meting, een begrenzing en een test dat er niets extra lekt.

Bij `redact` hoort een `type` uit de entiteiten die de analyzer kent (`PERSON`, `NL_BSN`, `ADDRESS`,
`EMAIL_ADDRESS`, `NL_PHONE`, `NL_IBAN`, `POLIS`, …; de bron is
`AnalyzerEngine.get_supported_entities()`, niet een handgeschreven lijst). Het type bepaalt het
tokenvoorvoegsel en dus wat een downstream-LLM te zien krijgt.

**`pass` geldt alleen op het exact gedeclareerde pad en erft niet over op onderliggende keys.** Zou
het wel overerven, dan exempteert `$.metadata` stilzwijgend een hele subtree — inclusief velden die
er later bij komen. Een expliciete subtree-syntax is een open punt (§15), geen v1.

## 5. Wat er gebeurt met een niet-gedeclareerde key

**Die wordt gescand**, precies zoals vrije tekst nu.

Dit is de belangrijkste beslissing in dit document, en de reden is schemadrift. Er komt een veld bij
in de bron, niemand werkt de annotatie bij. Was de default `pass` geweest, dan lekt dat veld ongemerkt
de index in. En een RAG-index krijg je slecht schoon: de PII zit dan al in chunks, embeddings, caches
en waarschijnlijk in een paar afgeleide kopieën.

Hieruit volgt uitgangspunt 2, dat expliciet genoemd moet worden omdat een lezer het makkelijk
andersom leest: **het schema is een precisielaag, geen veiligheidsgrens.** Wie het contract leest als
"wat niet in het schema staat wordt niet beschermd" leest het verkeerd. De bescherming komt van de
bestaande lagen; het schema maakt die alleen scherper en goedkoper.

## 6. `pass` is de enige dispositie met asymmetrisch risico

Het loont om de drie faalgevallen naast elkaar te zetten:

| Verkeerde declaratie | Kosten |
|---|---|
| `redact` op een veld dat geen PII is | bruikbaarheid — het veld wordt onleesbaar voor de RAG |
| `scan` op een veld dat geen PII bevat | rekentijd |
| `pass` op een veld dat wél PII bevat | **een datalek** |

`pass` is de enige die ongeredigeerde uitvoer produceert op grond van een declaratie. Daaruit volgen
drie regels:

1. Nooit de default (§5).
2. Nooit overerfbaar op een subtree (§4).
3. Per request geteld in de respons (§11), zodat achteraf auditeerbaar is hoeveel er is doorgelaten
   en waar.

## 7. `pass` is tegelijk het facettencontract voor de RAG

Dit is de kant die de laag voor een externe architect waardevol maakt, en het is meer dan een
optimalisatie: het schema zegt niet alleen wat geredigeerd moet worden, maar ook **welke keys veilig
als filterbare metadata in de vectorstore mogen** — zaaksoort, status, datumbereik, rechtsgebied.
Dat zijn precies de facetten waar je later op wilt filteren, en ze moeten hun oorspronkelijke waarde
houden om bruikbaar te zijn.

Het laat ook zien waarom die keuze bij de verzender hoort en niet bij de redactor. Neem
`rechtsgebied: "Amsterdam"`. Een NER-laag ziet een plaatsnaam en poetst hem weg; als facet is hij
juist waardevol en niet-persoonlijk. Alleen de eigenaar van het dossiermodel weet dat het hier om een
rechtbanklocatie gaat en niet om waar iemand woont. De redactor kan dat onderscheid principieel niet
maken, en zonder `pass` zou hij het veld terecht maar onbruikbaar redigeren.

## 8. Twee formaten, één compileerstap

Er zijn twee lezers met tegengestelde belangen: een architect die het schema onderhoudt wil een
notatie die hij kent en die meelift op bestaande validatie; de redactor wil iets doms en snels.

**Authoring — geldig JSON Schema met vendor-extensie `x-pii`:**

```json
{
  "type": "object",
  "properties": {
    "client": {
      "type": "object",
      "properties": {
        "bsn":  { "type": "string", "x-pii": { "disposition": "redact", "type": "NL_BSN" } },
        "naam": { "type": "string", "x-pii": { "disposition": "redact", "type": "PERSON" } }
      }
    },
    "dossier": {
      "type": "object",
      "properties": {
        "omschrijving": { "type": "string", "x-pii": { "disposition": "scan" } },
        "zaaksoort":    { "type": "string", "x-pii": { "disposition": "pass" } }
      }
    }
  }
}
```

**Wire — platte, opgeloste padkaart:**

```json
{
  "version": 1,
  "fields": {
    "$.client.bsn":               { "disposition": "redact", "type": "NL_BSN" },
    "$.client.naam":              { "disposition": "redact", "type": "PERSON" },
    "$.wederpartij.naam":         { "disposition": "redact", "type": "PERSON" },
    "$.dossier.omschrijving":     { "disposition": "scan" },
    "$.correspondentie[*].tekst": { "disposition": "scan" },
    "$.dossier.zaaksoort":        { "disposition": "pass" },
    "$.dossier.status":           { "disposition": "pass" }
  }
}
```

**De verzender compileert het eerste naar het tweede.** Zo hoeft de redactor nooit `$ref`, `allOf`,
`oneOf` of conditionele subschema's te resolven — precies waar zo'n laag traag en broos wordt, en
waar de aanvalsoppervlakte zit (`$ref` naar een externe URL is een verzoek om ellende). De redactor
accepteert alleen de vlakke vorm en kent daarmee maar twee constructies: een letterlijke key en `[*]`
voor elk element van een array.

De compileerstap hoort thuis aan de verzendkant omdat het schema daar al leeft. Bijkomend voordeel:
wie geen JSON Schema heeft, schrijft de padkaart gewoon met de hand.

## 9. Zelfvullend manifest

De schemalaag heeft het manifest nodig, anders levert hij onsamenhangende uitvoer.

Stel `$.client.naam` bevat `"J. de Boer"` en de omschrijving verderop noemt "de Boer". Zonder
koppeling krijgen die twee verschillende tokens en ziet een downstream-LLM twee vreemden — precies
het probleem dat `app/manifest.py` bestaat op te lossen.

**Contractregel: waarden uit `redact`-velden gaan als manifest-alias mee naar de `scan`-velden van
dezelfde payload.** Zo vangt `client.naam = "J. de Boer"` ook de losse "de Boer" verderop.

Dat alleen is echter **niet genoeg voor gelijke tokens**, en dat is de valkuil in deze paragraaf. Het
token is `HMAC(vault_key, "TYPE:vault_value")` (`Vault.make_token` in `app/vault.py`), dus het
entiteitstype zit ín de hash. Dezelfde persoon onder twee types levert twee tokens op:

```
PERSON : Esmee Sterrenburg  ->  <PERSON_347ca3>
CLIENT : Esmee Sterrenburg  ->  <CLIENT_3ac093>
```

**De schema-hit moet daarom zowel de `canonical` als het `entity_type` van een overlappende
manifestentry overnemen** — niet alleen de canonical. Doet hij dat niet, dan produceert precies de
koppeling die coherentie moest garanderen alsnog twee vreemden.

Dat is meer dan een detail, want het manifest kan **rollen** uitdrukken waar het schema alleen
PII-types kent. `KnownEntity.type` is vrije tekst (`app/schemas.py`) en `build_entries` normaliseert
hem alleen naar hoofdletters (`app/manifest.py`), dus een beller mag vandaag al `CLIENT`, `DOCTOR` of
`WEDERPARTIJ` sturen. Dat werkt end-to-end, inclusief herstel:

```
Mevrouw Sterrenburg meldde zich bij dr. Veenhuizen. S. Sterrenburg had eerder contact met Veenhuizen.
  ->  <CLIENT_3ac093> meldde zich bij <DOCTOR_2399a7>. <CLIENT_3ac093> had eerder contact met <DOCTOR_2399a7>.
```

Zou het schema hier winnen met zijn generieke `PERSON`, dan gooi je die rolinformatie weg — en juist
die maakt de uitvoer voor een downstream-LLM leesbaar. Vandaar de rolverdeling in §12.

Dit maakt het manifest voor gestructureerde payloads **zelfvullend**: waar de lijst bekende
entiteiten nu met de hand per applicatie wordt opgebouwd, leidt de redactor het af uit de payload
zelf. Dat is meteen het bewijs dat de twee lagen elkaar aanvullen in plaats van overlappen.

## 10. Offsets

`text` blijft de eenheid van de API. De beller stuurt de geserialiseerde JSON als `text` en krijgt
spans terug in de coördinaten van díe ruwe tekst. Vault, shadow-log, `/v1/depseudonymize` en
`/v1/verify` blijven daardoor ongewijzigd — dit is een nieuwe spanbron in `select_spans`, geen nieuw
API-paradigma.

Het scherpe randje zit bij `scan`. De analyzer draait op de *geparste* waarde, maar de span moet in
de *ruwe* tekst landen, en escapes maken die twee verschillend lang: een ontsnapt aanhalingsteken
telt in de bron voor twee tekens en in de waarde voor één, een unicode-escape voor zes tegen één. De
lengtebehoudende-kopie-truc uit `caps_rescan` en `urldecode_rescan` gaat hier dus niet op.

**Contractregel: kan een offset niet betrouwbaar worden teruggemapt, dan wordt de hele veldwaarde
geredigeerd.** Bevat een `scan`-veld geen escapes — het overgrote deel van de gevallen — dan is de
mapping een constante verschuiving en verandert er niets. Bevat het ze wel, dan is de uitkomst
minder bruikbaar maar nooit onveilig. Nooit gokken op een offset.

## 11. Faalmodi en observability

De duurste fout in dit systeem is de stille (zie `CLAUDE.md`). Deze laag
kent er twee, en beide moeten luid zijn.

**Een gedeclareerd pad dat niet in de payload voorkomt.** Dat betekent dat het schema en de bron uit
elkaar zijn gelopen, en het volgende veld dat verschuift is er misschien wel één met PII. Terug in de
respons, en luid loggen.

**Een veld dat fail-closed integraal is geredigeerd** (§10). Onschuldig voor de veiligheid, maar het
verklaart waarom de RAG-uitvoer op die plek onbruikbaar is; zonder telling zoekt iemand zich daar
later suf.

Voorstel voor de respons, naast de bestaande velden:

```json
{
  "schema_report": {
    "declared": 7,
    "matched": 6,
    "unmatched_paths": ["$.wederpartij.naam"],
    "passed": 2,
    "fallback_whole_field": 0
  }
}
```

Beide tellingen horen op termijn in shadowlab, zodat schemadrift *gemeten* wordt in plaats van
beoordeeld — dezelfde beweging als bij de rest van dit meetinstrument: tel wat er níet gebeurt.

## 12. Plek in de laagprioriteit

Tegenover `regex` en `ner` gedraagt `schema` zich als het manifest: beide zijn declaraties van de
beller en winnen van alles wat ontdekt is. De bestaande regel dat een verliezende kandidaat wordt
*bijgesneden* in plaats van weggegooid blijft ongewijzigd gelden.

Tussen `schema` en `manifest` onderling werkt een vlakke prioriteit echter **niet**, want ze zijn
sterk op verschillende dingen. Ze resolven daarom op twee assen:

| As | Wie wint | Waarom |
|---|---|---|
| **Omvang** — welke bytes | `schema` | het pad kent de veldgrens exact; een alias kan een deel van de waarde raken en de rest laten staan |
| **Identiteit** — `entity_type` + `canonical`, dus het token | `manifest` | het manifest kent rollen (`CLIENT`, `DOCTOR`), het schema alleen PII-types |

Concreet: veld `$.client.naam` met waarde `"Esmee Sterrenburg"`, gedeclareerd als
`redact`/`PERSON`, terwijl het manifest `Sterrenburg` kent als `CLIENT` met canonical
`Esmee Sterrenburg`. Uitkomst: één span over de **hele** veldwaarde (van het schema), met token
`<CLIENT_3ac093>` (van het manifest). Dezelfde persoon verderop in een `scan`-veld krijgt dan
hetzelfde token.

Randgevallen die het contract moet vastleggen:

- **Twee manifestentries overlappen hetzelfde veld met verschillende types.** De langste aliasmatch
  wint; bij gelijke lengte valt de redactor terug op het type uit het schema. Nooit willekeurig.
- **Een manifesttreffer binnen een `pass`-veld wordt niet onderdrukt.** Hier botsen "de beller zegt
  dat dit veilig is" en "de beller zegt dat deze string PII is". De positieve bewering wint, omdat
  `pass` de dispositie met asymmetrisch risico is (§6). Dit hoort een expliciete test te krijgen.

`pass` past sowieso niet in een prioriteitstabel: het is geen kandidaat maar een
onderdrukkingsgebied. Spans die volledig binnen een `pass`-veld vallen worden na de overlapresolutie
verwijderd. Een span die de grens van het veld overschrijdt wordt **niet** verwijderd — dat zou een
lek zijn dat als opruiming vermomd gaat.

## 13. Guardtest bij implementatie

Dit document mag niet het lot van `docs/shadowlab-ontwerp.md` ondergaan, dat vier subcommando's
noemde terwijl er zes waren en daarmee een uitrolplan de verkeerde kant op stuurde. Zodra de laag
gebouwd wordt hoort er een test bij in de stijl van `tests/test_docs_current.py` die machinaal
afdwingt wat afdwingbaar is: de dispositienamen uit §4 en de laagvolgorde uit §12 tegen
`_LAYER_PRIORITY`. Nu kan dat nog niet — er is geen code om tegen af te dwingen.

## 14. Wat dit niet oplost

**Vrije tekst blijft even moeilijk als vandaag.** De gestructureerde kant wordt volledig opgelost;
`scan`-velden niet. In rechtsbijstand zit het lastige geval juist daar: de wederpartij, diens
advocaat, getuigen, een werkgever. Die staan in de omschrijving, en alleen de partijen die
structureel bekend zijn komen via het manifest mee. Wie na deze laag denkt klaar te zijn, heeft het
makkelijke deel opgelost.

## 15. Open punten

1. **Subtree-dispositie.** `$.metadata.**` als expliciete syntax voor "alles hieronder". Bewust niet
   in v1 vanwege §6, maar het wordt gevraagd zodra iemand een groot object annoteert.
2. **Type-inferentie bij `redact` zonder `type`.** Mag de redactor het type raden met de regexlaag,
   of is `type` verplicht? Verplicht is veiliger en explicieter; raden is prettiger in gebruik.
3. **Non-string waarden.** Wat betekent `redact` op een getal, een boolean of een object? Voorstel:
   alleen strings en getallen, de rest is een 422.
4. **Herkomst van het schema.** Per request meesturen, of één keer registreren en per `schema_id`
   refereren? Per request is simpeler en stateless; registreren scheelt bandbreedte bij grote
   schema's en maakt versiebeheer expliciet.
5. **Verhouding tot `/v1/verify`.** Moet de verificatiescan de `pass`-velden overslaan, of ze juist
   extra hard controleren als steekproef op verkeerde `pass`-declaraties? Het tweede is
   aantrekkelijk: het maakt de gevaarlijkste dispositie meetbaar.

## 16. De ingestiekant: wat er met de payload in de RAG gebeurt

Dit contract gaat over redactie, maar de dispositie van een veld bepaalt óók wat er verderop mee moet
gebeuren. Dat is geen toeval en het is het sterkste argument voor de laag: één annotatie stuurt twee
beslissingen aan.

### 16.1 Je embedt geen gestructureerde JSON

De architectuur die de markt hiervoor gebruikt is hybride: de vector is één veld op een record, de
rest van het record blijft gewoon queryable. MongoDB Atlas Vector Search, Postgres met `pgvector`,
Qdrant, Weaviate en Elasticsearch doen allemaal dezelfde beweging — ze verschillen in hoe rijk de
filters zijn en of gefilterd wordt vóór of ná de ANN-stap, wat merkbaar is voor recall.

Rauwe JSON door een embeddingmodel halen is een bekende anti-pattern:

1. Syntaxtokens en keynamen domineren de vector, dus alle records lijken op elkaar — precies de
   scheiding kwijt waarvoor je een vectorindex hebt.
2. Keynamen herhalen zich over het hele corpus, dus similarity wordt gedreven door het schema in
   plaats van door de inhoud.
3. Getallen en datums embedden slecht. `2019` en `2020` liggen vlak naast elkaar en zijn voor een
   query categorisch verschillend; bereiken zijn onmogelijk.
4. Exact-match semantiek — polisnummer, dossiernummer — is het tegenovergestelde van wat embeddings
   doen.

Vuistregel: **embeddings voor proza, filters voor feiten.** Zou het veld in een `WHERE`-clausule
passen, embed het dan niet.

### 16.2 Chunken per vrij-tekstveld, niet per document

Een JSON-record valt niet zinnig in stukken te knippen; een narratief veld wel. Eén dossier met drie
correspondentie-items wordt dus drie chunks, elk gestempeld met de metadata van het bovenliggende
dossier. Wil je bij het antwoord de bredere context, dan is *parent-document retrieval* de gangbare
aanpak: kleine chunks embedden, het hele dossier teruggeven.

### 16.3 De disposities zijn de ingestiebeslissing

| Dispositie | Rol in de RAG |
|---|---|
| `pass` | filterbare metadata / facet — nooit embedden, wel indexeren als attribuut |
| `scan` | dít wordt gechunkt en geëmbed, ná redactie |
| `redact` | wordt een token in de chunk; het pseudoniem is zelf bruikbaar als facet |

Dat `pass` en het facettencontract samenvallen is in §7 al uitgewerkt. De consequentie hier is dat
een verzender die dit schema goed invult, de ingestiepijplijn er gratis bij krijgt.

### 16.4 Tokens zijn in een RAG deels een voordeel

Een consistent pseudoniem is een **stabiele referent**. Een LLM kan over chunks heen coherent over
dezelfde partij redeneren, en je kunt op het token filteren om alles over één persoon op te halen
zonder de naam ooit op te slaan. Dat is een echte eigenschap, geen concessie — en het werkt alleen
als de tokens consistent zijn, wat precies de reden is dat §9 en §12 zo nauw luisteren.

### 16.5 De spanning: opake tokens kosten zoekkwaliteit

Hier staat iets tegenover, en dat moet expliciet op tafel. `<PERSON_347ca3>` is voor een
embeddingmodel betekenisloos. Een chunk vol opake hex verliest semantisch signaal:

```
Jan klaagde zijn werkgever aan wegens kennelijk onredelijk ontslag.
<PERSON_347ca3> klaagde <ORG_9d3b1f> aan wegens kennelijk onredelijk ontslag.
```

Die twee halen niet even goed op. Redactiekracht en retrieval staan hier tegenover elkaar, en het
gaat om een ontwerpkeuze die niemand terugdraait zodra een index eenmaal gevuld is.

Wat de spanning grotendeels wegneemt is iets dat **de redactor vandaag al kan**: rolgebaseerde
types. `KnownEntity.type` is vrije tekst en wordt alleen naar hoofdletters genormaliseerd, dus
`<CLIENT_3ac093>` en `<DOCTOR_2399a7>` zijn nu al mogelijk zonder één regel nieuwe code (§9). Een
rolprefix draagt betekenis die een generieke `PERSON` niet heeft, en leest voor mens én model
aanzienlijk beter. Het hexachtervoegsel blijft nodig om twee cliënten in één dossier te kunnen
onderscheiden.

Openstaande keuze voor de verzendende kant: is de rolwoordenlijst vrij, of hoort er een afgesproken
vocabulaire bij het schema (`CLIENT`, `WEDERPARTIJ`, `GEMACHTIGDE`, `RECHTER`, …)? Vrij is
flexibeler; een vocabulaire maakt de tokens over dossiers heen vergelijkbaar en dus bruikbaar als
facet. Voor een RAG neigt dat naar het tweede.
