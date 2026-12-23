# Namen achter een labelregel

Gebouwd op 03-12-2026: de herscan uit §4 staat in `app/label_rescan.py`, met unittests in
`tests/test_label_rescan.py` en de guardtests in `tests/test_labelregel_namen.py`. Het
canary-sjabloon (§7) zit in set v6. De over-redactie uit §6 is apart ontworpen en gebouwd in
[regelgrens-overredactie-ontwerp.md](regelgrens-overredactie-ontwerp.md). Wie hieraan bouwt leest
eerst [CLAUDE.md](../CLAUDE.md).

## 1. Meetaanleiding

Shadowlab vond een gemiste naam in een brief met een bijlage volgens de zorginformatiebouwstenen
(BgZ). Daarin staat per bouwsteen een blokje van de vorm

```
Besproken met:
<…>: <datum>
Verificatie door: <voornaam> <tussenvoegsel> <achternaam>
Kunstmatige beademing ja
```

De volledige naam van de zorgmedewerker achter `Verificatie door:` bleef ongeredigeerd.
De gliner- en ollama-laag van shadowlab vonden hem achteraf (score 1.00 bij gliner); de redactor
zelf leverde geen span. Initialen en achternamen in hoofdletters
vallen buiten dit document (§6).

Zo'n record is als geheel quasi-herleidbaar: zorgverlenernamen, een datum en medische gegevens bij
elkaar. Het lek is dus niet alleen een naam van een derde; het is een sleutel naar de patiënt.

## 2. Diagnose

Gereproduceerd op synthetische tekst met dezelfde versies als `requirements.txt`: spaCy 3.7.5,
`nl_core_news_lg` 3.7.0, presidio-analyzer 2.2.357, en de code uit `app/` zoals die op
03-12-2026 stond.

**Het regeleinde is niet de oorzaak.** De eerste verdenking was de `\n` direct achter de naam; in
het record stond die er telkens. Met een spatie op die plek blijft de naam net zo goed staan
(`test_regeleinde_is_niet_de_oorzaak`).

**spaCy ziet de naam wel, maar niet als persoon.** In een labelregel geeft het model de naam een
ander label dan PERSON. Presidio's spaCy-recognizer negeert de meeste van die labels
(`WORK_OF_ART`, `ORG`, `LAW`, `LANGUAGE` …) en maakt van `LOC`/`GPE` een LOCATION. Drie
varianten, alle drie gemeten:

| mechanisme | voorbeeld (verzonnen) | gevolg |
|---|---|---|
| hele naam krijgt een genegeerd label | `ORG 'Kalka Smit'`, `WORK_OF_ART 'Zalka Smit'` | volledig lek |
| alleen de voornaam krijgt een label, de achternaam niets | `LANGUAGE 'Zalka'` bij `Zalka Hoekstra` | volledig lek |
| voornaam fout gelabeld, achternaam PERSON | `LANGUAGE 'Ilka'`, `PERSON 'Zwiersen'` | voornaam lekt |

**Een titel ervoor verandert het beeld.** Met `mw.` blijft het gat bestaan: spaCy maakt van `mw`
een PERSON en laat `Nova Hoekstra` erachter liggen. Met `dr.` of `drs.` vindt spaCy de naam wél,
maar de span loopt dan door in de volgende regel (§6). Gemeten 03-12-2026, zelfde versies.

Dat verschilt van `test_briefhoofd_namen.py`, waar spaCy op `Betreft: W.V. Williamson` níets
vond. Hier is er een span, maar hij valt weg op het label (`test_spacy_ziet_een_ander_label`).

**Omvang.** Twintig verzonnen namen per context, regeleinde erachter:

| context | gemist |
|---|---|
| `Verificatie door: <naam>` | 3/20 |
| `Uitgevoerd door: <naam>` | 2/20 |
| `Behandelaar: <naam>` | 2/20 |
| lopende zin met dezelfde namen | 1/20 |

Kleine aantallen, maar de richting is consistent: de labelregel verdubbelt tot verdrievoudigt het
gemiste aandeel. Ongebruikelijke voornamen zijn het gevoeligst; gangbare Nederlandse namen gingen
in elke context goed.

## 3. Waarom niet herlabelen

De voor de hand liggende reparatie is: neem spaCy-spans met een genegeerd label toch mee als
PERSON. Dat is fout, om twee redenen.

1. **De spans lopen door over regels.** In dezelfde meting leverde spaCy onder meer
   `ORG 'Odin Veenhuizen\nOpname op intensive care ja\nBeleid op: reanimatie ja\n'`.
   Herlabelen naar PERSON zou de
   naam redigeren én de medische regels eronder — precies de informatie waarvoor de tekst wordt
   verwerkt.
2. **Het dekt de tweede variant niet.** Waar spaCy alleen de voornaam labelt, bestaat er geen
   span op de achternaam om te herlabelen.

Wat wél overal klopt, is de positie: het label kondigt een naam aan en de regel eindigt waar de
naam eindigt. De reparatie is daarom positioneel, net als `name_extend`, en kijkt niet naar wat
spaCy ervan vond.

## 4. Contract

Een nieuwe herscan, `app/label_rescan.py`, aangeroepen vanuit `analyze_text()`.

- **Schakelaar.** `PII_LABEL_RESCAN_ENABLED`, standaard aan, met resolverfunctie zoals
  `name_extend_enabled()`.
- **Trigger.** Een label uit een gesloten lijst aan het begin van een regel (na eventuele
  witruimte), hoofdletterongevoelig, gevolgd door `:`. Startlijst: `verificatie door`,
  `uitgevoerd door`, `vastgelegd door`, `gecontroleerd door`, `ondertekend door`, `behandelaar`,
  `behandelend arts`, `aanvrager`, `verwijzer`. De lijst is een constante met een docstring die
  per label zegt waar hij gemeten is.
- **Waarde.** Vanaf de eerste niet-witruimte na de dubbele punt tot het eerste van: regeleinde,
  `,`, `;`, `(`, einde tekst. **Nooit over een regeleinde heen** — daarin verschilt deze herscan
  bewust van `name_extend`.
- **Titel.** Een aanspreekvorm of titel aan het begin van de waarde wordt overgeslagen en valt
  buiten de span: `dr.`, `drs.`, `mr.`, `ir.`, `prof.`, `mw.`, `mevr.`, `dhr.`, hoofdletterongevoelig,
  met of zonder punt. Daarna begint de naamvormcontrole. De lijst is een constante in
  `label_rescan.py`.
- **Naamvorm.** De waarde wordt alleen een span als hij eruitziet als een naam: optionele
  initialen, dan één tot drie woorden met een hoofdletter, met tussenvoegsels uit
  `ARTICLE_PARTICLES` ertussen. `NAME_STOPWORDS` en `CAPS_DENYLIST` worden hergebruikt, niet
  gekopieerd: staat het eerste woord erin (`Huisarts`, `Afdeling`), dan geen span. Een waarde in
  kleine letters (`patiënt en echtgenoot`) is geen naam.
- **Specialismerem.** Gemeten: `Dermatologie`, `Laboratorium Klinische Chemie`, `Spoedeisende
  Hulp` en `Polikliniek Interne` krijgen nu geen span, maar halen de naamvormregel wel. Daarom
  een tweede rem, alleen in deze herscan: geen span als een woord van de waarde eindigt op
  `-logie`, `-kunde`, `-chirurgie` of `-therapie`, of voorkomt in een korte eigen lijst
  (`laboratorium`, `spoedeisende`, `poli`, `interne`, `intensive`, en artsen bij naam:
  `kinderarts`, `oogarts`, `tandarts`, `bedrijfsarts`, `verpleeghuisarts`). Een woord met
  koppeltekens dat op `arts` eindigt (`Maag-darm-leverarts`) telt ook. Een kaal achtervoegsel
  `-arts` niet: dat raakt echte achternamen (`Aarts`, `Zwarts`, `Gerarts`), en dan blijft precies
  zo'n naam staan. Bewust niet in `NAME_STOPWORDS`: die lijst stuurt ook `name_extend`, en een
  toevoeging daar laat die laag op andere plekken minder redigeren. Dat is een eigen meting waard.
  Raakt de rem toch een echte naam, dan blijft die staan zoals nu: de laag redigeert in het
  slechtste geval niet méér, maar het gat blijft daar open. De unittests leggen daarom ook vast dat
  `Aarts`, `Zwarts` en `Gerarts` achter een label wél een span krijgen.
- **Laag en score.** Recognizernaam `LabelLineRescan`, opgenomen in `_NER_RECOGNIZERS`, dus
  NER-prioriteit. Score 0.85, gelijk aan de spaCy-recognizer, zodat bij overlap de langere span
  wint zoals nu al.
- **Volgorde.** Ná `extend_person_spans`. Liep hij ervoor, dan zou `name_extend` de nieuwe span
  alsnog uitbreiden tot in de volgende regel.
- **Additief.** De herscan voegt spans toe en onderdrukt niets. Zijn slechtste geval is "draagt
  niets bij".
- **Configuratie.** `PII_LABEL_RESCAN_ENABLED` komt overal waar de andere rescan-schakelaars staan:
  `docker-compose.yml`, `.env.example` en de tabel in `naslag.md`. Het reid-regime
  (`shadowlab/reid/redactie.py`) krijgt hem niet: die meting wordt niet verder ontwikkeld.

## 5. Tests

Allemaal in `tests/test_labelregel_namen.py`, met verzonnen namen die het gedrag van
`nl_core_news_lg` 3.7.0 betrouwbaar reproduceren.

| test | vóór de herscan | met de herscan |
|---|---|---|
| `test_basislijn_in_een_zin` | slaagt | slaagt |
| `test_naam_na_labelregel` (12 gevallen) | xfail | slaagt, merkteken eraf |
| `test_naam_met_titel_na_labelregel` (3 gevallen) | xfail | slaagt, merkteken eraf |
| `test_regeleinde_is_niet_de_oorzaak` | slaagt | slaagt |
| `test_spacy_ziet_een_ander_label` | slaagt | slaagt (het model verandert niet) |
| `test_geen_naam_achter_het_label` (27 gevallen) | slaagt | slaagt: de precisierem houdt |
| `test_volgende_regel_blijft_staan` (4 gevallen) | xfail | xfail; slaagt sinds de regelgrensknip (§6) |

Stand 03-12-2026 op de Mac: vóór de herscan 47 geslaagd en 19 xfail; erna sloegen precies de 15
gatgevallen om naar XPASS, en na het weghalen van hun merkteken: 62 geslaagd, 4 xfail. De volledige
suite: 1138 geslaagd, 4 xfail. Na de regelgrensknip later die dag: 1193 geslaagd, geen xfail.

De unittests van de herscan zelf komen in `tests/test_label_rescan.py`: nooit over een regeleinde,
titels, initialen, tussenvoegsels, labels buiten de lijst, waarden in kleine letters, de
specialismerem (en dat `Aarts`-achtige namen erdoor komen), de schakelaar, `LabelLineRescan` in `_NER_RECOGNIZERS`, en dat `NAME_STOPWORDS`
en `CAPS_DENYLIST` geïmporteerd zijn, niet gekopieerd.

`strict=True` betekent dat een gat dat dichtgaat de suite rood maakt op XPASS. Dat is de bedoeling:
dan gaat het merkteken eraf en wordt de test een gewone regressietest.

Een modelupdate kan de namen in `GAP_NAMES` ongevoelig maken. Dan slaat
`test_spacy_ziet_een_ander_label` om en moeten er nieuwe namen gezocht worden; de tests zeggen dat
in hun foutmelding.

## 6. Wat dit niet oplost

- **Over-redactie over de regelgrens.** Een naam die wél gevonden wordt kan de volgende regel
  meenemen: via een spaCy-span die doorloopt, of doordat `name_extend` het hoofdletterwoord op de
  volgende regel erbij trekt (`Kunstmatige` staat niet in `NAME_STOPWORDS`). Dat maskeert
  medische inhoud. Met een titel ervoor gebeurt het ook: `dr. Zalka Hoekstra` gaf
  `Zalka Hoekstra\nKunstmatige beademing ja\nBeleid op` als één PERSON, twee regels diep. De
  herscan kan dat niet repareren: hij voegt alleen toe, en de langere span wint.
  **Gemeten op het canary-sjabloon (§7): de regel onder de naam verdween in 280 van 300
  trekkingen**, in 231 daarvan via `name_extend` (`Kunstmatige` erbij), in 49 via een spaCy-span
  over de regelgrens. Met `name_extend` uit zakt het naar 60/300. Dit is dus geen randgeval maar
  het gewone gedrag op deze vorm. Ontwerp: [regelgrens-overredactie-ontwerp.md](regelgrens-overredactie-ontwerp.md).
  `test_volgende_regel_blijft_staan` legt het vast, maar de reparatie raakt
  `name_extend` en de spaCy-spans en hoort in een eigen ontwerp: `name_extend` staat een
  regeleinde in de scheiding bewust toe (`Femke\nZwiersen`).
- **Namen die spaCy ook in lopende tekst mist.** Zie de 1/20 in §2. Dat is de algemene NER-zwakte,
  geen labelregelprobleem.
- **Initialen en achternamen in hoofdletters.** Die lopen via
  `initials_rescan` en `caps_rescan`; waarom die hier niet aansloegen is een aparte meting.
- **Labels die niet in de lijst staan.** De lijst is gesloten; een nieuw label is een nieuwe
  meting.

## 7. Shadowlab

Gebouwd op 03-12-2026. Set v5 had geen labelregel met een naam erachter
(`embedded_naam_achter_kopregel` zet de naam midden in een zin achter `Vraag 2:`). Sjabloonset v6
voegt `embedded_labelregel_verificatie` toe: label, optionele titel, naam, regeleinde, medische
regels. Label (de drie uit §2) en titel (`""`, `mw.`, `dr.`) zijn literals, geen injecties: één
sjabloon dekt de varianten zonder de trekking van de andere sjablonen te verdunnen. Guardtests in
`tests/shadowlab/test_labelregel_canary.py`.

Omdat sjabloon en herscan samen uitgaan (§8.3) is de vóór/na-vergelijking lokaal gedaan, 300
trekkingen uit dit sjabloon door `analyze_text()`:

| | naam (deels) gelekt | volgende regel meegemaskeerd |
|---|---|---|
| zonder herscan | 21/300 | 280/300 |
| met herscan | 0/300 | 280/300 |

De canary meet alleen de eerste kolom. De tweede staat in §6.

## 8. Openstaande punten

1. **Labellijst.** Begint gesloten. Komen er meer labels uit de reviewwachtrij, dan groeit hij;
   een open patroon (`<woord> door:`) is ruimer maar kan ook `Veroorzaakt door: Griep` pakken.
2. **Score.** 0.85 volgt de spaCy-recognizer. Of dat bij overlap met een doorlopende spaCy-span
   het gewenste resultaat geeft, moet de over-redactie-reparatie uit §6 uitwijzen.
3. **Volgorde van uitrol.** Besloten 03-12-2026: de herscan gaat direct, zonder op een
   nulmeting te wachten. Het lek is een sleutel naar de patiënt (§1). Gevolg: komt het
   canary-sjabloon (§7) later, dan meet de trend vanaf dat omslagpunt alleen de stand mét
   herscan; een vóór/na-vergelijking in de nachtelijke reeks is er dan niet.
4. **Specialismen achter `Behandelaar:`.** Gemeten en opgelost met de specialismerem in §4. Open
   blijft of dezelfde woorden ook in `NAME_STOPWORDS` horen; dat raakt `name_extend` en vraagt
   een eigen meting.
