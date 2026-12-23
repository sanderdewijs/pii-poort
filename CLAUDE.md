# Werkafspraken in deze repo

FastAPI/Presidio-microservice die Nederlandse PII omkeerbaar pseudonymiseert, plus `shadowlab`: het
meetinstrument dat bijhoudt hoe goed hij dat in productie doet. Lees `docs/naslag.md` voor wat de service
kan; dit bestand gaat over hoe er in deze repo gewerkt wordt.

## Spec-driven, en dat is hier geen slogan

Elke niet-triviale uitbreiding begint met een ontwerpdocument in `docs/`, niet met code. Het
document legt het contract vast, benoemt expliciet wat het níet oplost, en eindigt met openstaande
punten. Pas daarna wordt er gebouwd.

**Bij elke afspraak die machinaal te controleren is hoort een guardtest.** De aanleiding staat in
`tests/test_docs_current.py`: een ontwerpdocument dat niemand afdwingt, drift, en op dat document
werd een uitrolplan gebaseerd dat 's nachts stil het verkeerde zou hebben gepubliceerd. Zie ook
`tests/test_decide_contract.py`. Wat een test niet kan controleren — of een diagram klopt — blijft
mensenwerk en wordt als zodanig benoemd.

Een document dat vooruitloopt op de code zegt dat in de kop ("dit is een ontwerp, geen
beschrijving"). Verander die kop pas als de code er is.

## Documentindex

| Document | Waarover |
|---|---|
| `docs/naslag.md` | API, detectielagen, instellingen, shadowlab in gebruik |
| `docs/uitrol-voorbeeld.md` | Draaien op een server: back-up, bewaartermijn, nachtelijke meting |
| `docs/schemalaag-ontwerp.md` | Gestructureerde payloads; rollen in het token (§9, §16.5) |
| `docs/annotatielaag-en-rag-keten.md` | Lokaal model als extra spanbron, en waar in een RAG-keten geredigeerd wordt |
| `docs/decide-ontwerp.md` | De `decide()`-laag: getypeerde, gekalibreerde keuzes uit een gesloten verzameling. Rolclassificatie is de eerste afnemer. Code in `decide/`, beslisschema's in `schemas/`, kalibraties komen in `calibration/` (nog niet gebouwd) |
| `docs/hoe-een-taalmodel-kiest.md` | Achtergrond: tokens, de kansvector, softmax, logprobs, de lus versus één pass, de prefixcache. Lees dit als de begrippen in `decide-ontwerp.md` niet vanzelfsprekend zijn |
| `docs/shadowlab-ontwerp.md` | Het meetinstrument, de CLI en de fasering |
| `docs/shadowlab-gate-ijkpunt.md` | Hoe de poort geijkt is |
| `shadowlab/deploys.py`, `shadowlab/deploys.voorbeeld.jsonl` | Het uitrolregister en `token_epoch`: waar een reeks niet doorloopt. Het echte register hoort bij een installatie, niet in deze repo |
| `docs/shadowlab-rapport-stromen.md` | Rapportage interpreteren |
| `docs/learnings-pii-redactie.md` | Gemeten lessen: §1.1 routering, §1.3 lagen, §1.4 onafhankelijke verificatie, §1.5 bijsnijden |
| `docs/herleidbaarheidsmeting-ontwerp.md` | Vraag B gemeten: een synthetische populatie met bekende `k`, en grok en codex als blinde meetlat via de CLI (§2.5, niet via de rescue-skills). `shadowlab reid`, `reid.jsonl` en het regime dat de redactor zelf meldt (§3.1) |
| `docs/datum-operator-ontwerp.md` | Datums reduceren tot jaar in plaats van tokeniseren (regime 1 van het datumbeleid); de geboortedatum blijft een token via het manifest. Vier keuzes in §2, tests vóór code in §4 |
| `docs/labelregel-namen-ontwerp.md` | Namen achter een labelregel (`Verificatie door: <naam>`): spaCy ziet ze wel maar labelt ze niet als PERSON. Diagnose, positionele herscan als contract, herscan in `app/label_rescan.py` (`PII_LABEL_RESCAN_ENABLED`). Guardtests in `tests/test_labelregel_namen.py` |
| `docs/regelgrens-overredactie-ontwerp.md` | Een naamspan die de regel eronder meeneemt (280/300 op het labelregel-canary, vooral via `name_extend`). Knip van NER-spans op een labelregel, als expliciete uitzondering op "lagen zijn additief" (§4). Gebouwd in `app/line_trim.py` (`PII_LINE_TRIM_ENABLED`); guardtests in `tests/test_regelgrens_overredactie.py` |
| `docs/samengestelde-namen-ontwerp.md` | De 13 PERSON-lekken van canary-batch 04-12 en een briefhoofdlek uit productie: drie mechanismen (§2), vier passes (§4). Gebouwd: linkse uitbreiding (`PII_NAME_EXTEND_LEFT_ENABLED`), veldherscan `app/field_rescan.py`, labels/aanspreekvorm in `app/label_rescan.py`, kleineletterherscan `app/lower_rescan.py`. De voornamenlijst (§9) staat in `app/resources/` en wordt ververst met `scripts/voornamen_verversen.py`: handmatig, gereviewd, met een regel in het uitrolregister, nooit als cron. Guardtests in `tests/test_samengestelde_namen.py` |
| `docs/verify-relatiewoord-filter-ontwerp.md` | Gebouwd, schakelaar standaard uit: GLiNER-vermoedens in `/v1/verify` die alleen uit voornaamwoord + relatiewoord bestaan ("mijn man") laten vallen, met buurtoets, schakelaar `PII_VERIFY_RELATION_FILTER_ENABLED` en teller `filtered`. Code in `app/relation_filter.py`; guardtests in `tests/test_verify_relatiewoord_filter.py`. Voorwaarde om aan te zetten: §7 punt 1 |

## Regels die uit meetfouten komen, niet uit smaak

- **Laag wint van score.** Bij overlap beslist eerst de laagprioriteit, daarna pas de score. Een
  vage lange NER-span mag nooit een precieze manifesttreffer opslokken. `_LAYER_PRIORITY` in
  `app/pseudonymizer.py` is de bron; de volgorde staat in `docs/naslag.md`
  (Detectielagen); `annotatielaag-en-rag-keten.md` §4.3 beschrijft de volgorde mét annotatielaag.
- **Verliezers worden bijgesneden, niet weggegooid** (`learnings` §1.5).
- **Nieuwe lagen zijn additief.** Een laag mag spans toevoegen, nooit onderdrukken. De worst case
  van een laag hoort "draagt niets bij" te zijn, nooit "redigeert minder"
  (`annotatielaag-en-rag-keten.md` uitgangspunt 2, `decide-ontwerp.md` §3.5 en §9.4).
  Eén uitzondering, met onderbouwing: `app/line_trim.py` knipt NER-spans op een labelregel af aan
  het regeleinde, omdat ze daar gemeten medische inhoud meenamen en geen persoonsgegevens
  (`regelgrens-overredactie-ontwerp.md` §4). Een volgende uitzondering vraagt een eigen meting,
  een begrenzing en een test dat er niets extra lekt; zonder die drie is het een regressie.
- **De duurste fout is de stille.** Een laag die uitvalt moet luid in de logs; een teller die
  stilletjes op nul blijft staan is erger dan een foutmelding (`learnings` §3.12).
  Bouw daarom geen terugval die een onvolledig resultaat presenteert als een volledig resultaat.
- **Fail open naar de pijplijn.** Uitval van een optionele laag levert nooit minder redactie op dan
  zonder die laag.
- **Een model herschrijft nooit de tekst en levert nooit offsets.** Waarden zijn letterlijke
  substrings; de redactor lokaliseert ze zelf met `find_matches` uit `app/manifest.py`. Een waarde
  die niet letterlijk in de tekst staat wordt weggegooid en geteld — dat is tegelijk de
  hallucinatiemeter en de verdediging tegen prompt-injectie (`annotatielaag-en-rag-keten.md` §4.1).
- **Verificatie gebeurt met een andere engine** dan detectie. Dezelfde engine aan beide kanten is
  een tautologie (`learnings` §1.4). Noteer welk model waar draait, zodat die claim toetsbaar
  blijft.
- **Een gok krijgt nooit de status van kennis.** `known_entities` betekent "de beller wéét het".
  Modelafleidingen horen in een eigen veld met een eigen laagnaam.
- **Bij een onmogelijk antwoord eerst de eigen parser verdenken.** Een top-k die tot 2e-06
  optelt kan geen softmax zijn; leg dan het ruwe serverantwoord naast wat de parser ervan maakt
  vóór je aan context, cache of model gaat sleutelen. Op 22-09-2026 kostte het overslaan van die
  stap drie verkeerde verdenkingen; de fout zat in `_collect` (`decide-ontwerp.md` §8.4).

## Taal

Ontwerpdocumenten in `docs/` en de docstrings van nieuwere tests zijn Nederlands — ze leggen uit
waaróm iets zo is, en die redenering is voor wie er later aan bouwt. Code, identifiers en API-velden
zijn Engels. Volg per bestand wat er al staat.

Schrijf zonder wolligheid. De bestaande documenten stellen dat het woord "waterdicht" er niet in
voorkomt; dat is de toon.

## Omgeving

- Python 3.12, virtualenv in `.venv/`. Testen: `.venv/bin/python -m pytest tests/`.
- Gated tests: `PII_GLINER_TESTS=1 pytest -m gliner`, `SHADOWLAB_OLLAMA_TESTS=1 pytest -m ollama`,
  `SHADOWLAB_REID_TESTS=1 pytest -m reid` (grok/codex-CLI als meetlat, kost een paar cent per run).
  Ze slaan schoon over als de afhankelijkheid of het model er niet is; houd dat zo.
- Ruff, regellengte 100 (`E501` staat uit, maar wikkel prozaregels in `docs/` zelf op ~100).
- Configuratie gaat via omgevingsvariabelen met een resolverfunctie en een `DEFAULT_`-constante
  ernaast, zoals `shadowlab_ollama_url()` in `shadowlab/analyze/layer_ollama.py`. Prefix `PII_` voor
  de service, `SHADOWLAB_` voor het meetinstrument. Nooit een waarde hardcoderen die per omgeving
  verschilt.
- Nieuwe optionele afhankelijkheden in een eigen `requirements-*.txt`, zoals
  `requirements-gliner.txt` en `requirements-decide.txt`. Die laatste noteert ook de
  `llama-server`-build, want die staat buiten pip en de responsvorm hangt ervan af.

## Data

Geen productiedata en geen `.env` in de repo, in commits of in tooling. Shadowlab-materiaal blijft
op de machine waar het hoort; werk lokaal met canaries en fixtures. De vault bevat echte
persoonsgegevens — `data/vault.db` is geen testbestand. De uitvoer van `shadowlab review` en van de
reviewscripts in `scripts/` is echte dossiertekst: nooit in een issue, pull request of AI-sessie.

## Commits

Niet committen tenzij erom gevraagd.
