# Hoe een taalmodel kiest — de machinerie onder decide()

Achtergrond, geen ontwerp. Dit document legt uit wat er mechanisch gebeurt als `decide()` een vraag
stelt: wat een token is, wat er uit een taalmodel komt, wat softmax doet, en waarom dat verklaart
dat een gescoorde beslissing honderd keer sneller is dan een gegenereerde.

> **Stand: 21 september 2026.** Geschreven omdat `docs/decide-ontwerp.md` deze begrippen gebruikt
> zonder ze uit te leggen. Alle meetwaarden hieronder komen uit echte runs van
> `scripts/decide_smoke.py` tegen `llama-server` build 10964 met Qwen3-4B Q4_K_M.

## 1. Tokens: het model leest brokken

Geen letters, geen woorden. Brokken.

```
  "de wederpartij betwist"
        │
        ▼  tokenizer
  ["de"] ["weder"] ["partij"] [" bet"] ["wist"]
    3941    52180     31074     17262    12995
```

Elk brokje heeft een vast nummer. Het vocabulaire van Qwen3 telt er ongeveer 150.000.

Dat je dit weet is niet academisch. In stap 3 van het rookscript wordt gecontroleerd dat `A` t/m `F`
elk precies **één** brokje zijn — bij dit model de nummers 32 t/m 37, netjes aaneengesloten. Waarom
dat moet, staat in §4.

## 2. Wat er uit het model komt is geen antwoord, maar een oordeel over alles

Dit is het stuk dat het vaakst niet klikt.

Je geeft het model een reeks tokens. Het doet **één** berekening — één forward pass — en wat eruit
komt is geen gekozen woord. Het is een lijst van 150.000 getallen: één per brokje in het
vocabulaire.

```
        prompt
          │
          ▼
    ┌───────────┐
    │   model   │   één berekening
    └───────────┘
          │
          ▼
   ┌──────────────┐  ← "logits": hoe graag ik dít brokje
   │ "A"    18.4  │     als volgende zou zetten
   │ "B"     2.7  │
   │ "C"     1.9  │
   │ …            │
   │ "Label" 12.1 │
   │ "kaas" -4.3  │
   │ …            │
   │ (150.000     │
   │  regels)     │
   └──────────────┘
```

Het model **kiest niet**. Het geeft een volledig oordeel over álle mogelijkheden tegelijk, elke keer
opnieuw. Kiezen is iets wat de server daarna doet, en dat is een aparte handeling.

Die getallen — logits — zijn rauw. Ze kunnen negatief zijn, ze tellen nergens toe op. Je kunt ze
onderling vergelijken, maar je kunt ze niet lezen als kans.

## 3. Softmax: van rauwe getallen naar kansen

Softmax is de rekenstap die dat wél doet. Twee handelingen, meer niet.

Neem drie opties met logits 8,2 / 5,5 / 4,8.

| | logit | stap 1: e^logit | stap 2: delen door de som |
|---|---|---|---|
| A | 8,2 | 3641 | 3641 / 4007 = **0,91** |
| B | 5,5 | 245 | 245 / 4007 = **0,06** |
| C | 4,8 | 121 | 121 / 4007 = **0,03** |
| | | som = 4007 | som = 1,00 |

**Stap 1 maakt alles positief en vergroot verschillen enorm uit.** Een logit die 2 hoger ligt wordt
ruim 7 keer zo groot. Een logit die 10 hoger ligt wordt 22.000 keer zo groot.

**Stap 2 deelt door het totaal**, zodat alles samen op 1,00 uitkomt. Pas nu mag je het kansen
noemen.

De naam komt van *soft maximum*: in plaats van hard de hoogste aanwijzen en de rest op nul zetten,
krijgt de winnaar het leeuwendeel en de rest kruimels.

### 3.1 Waarom modellen zo stellig klinken

Die uitvergroting in stap 1 verklaart iets dat je in de praktijk ziet. In de eerste echte run gaf
het model `CLIENT` een kans van 1,000 en alle andere rollen 0,000.

Dat betekent **niet** dat het model intern overweldigend zeker was. Een bescheiden voorsprong in
logits wordt door die e-macht een verpletterende voorsprong in kans. Softmax overdrijft van nature.

Dat is precies waarom kalibratie nodig is (`decide-ontwerp.md` §6): het getal dat eruit rolt moet
eerst tegen gelabelde data gelegd worden voordat je het een betrouwbaarheid mag noemen.

### 3.2 Softmax is altijd relatief aan de verzameling

De eigenschap waar het hele ontwerp om draait.

Neem hetzelfde voorbeeld, maar laat optie C weg:

| | e^logit | delen door de som |
|---|---|---|
| A | 3641 | 3641 / 3886 = **0,94** |
| B | 245 | 245 / 3886 = **0,06** |
| | som = 3886 | |

A ging van 0,91 naar 0,94 **zonder dat er iets aan A veranderde**. Alleen de noemer werd anders.

Twee gevolgen die overal in de code terugkomen:

- De labelverzameling zit in de **kalibratiesleutel** (§7 van het ontwerp). Eén label erbij en elke
  eerder gefitte drempel is stil ongeldig geworden.
- Er moet een **ontsnappingswaarde** zijn. Die 1,00 wordt hoe dan ook verdeeld over wat jij
  aanbiedt; past er niets, dan krijgt de minst slechte optie met volle overtuiging de hele massa.

## 4. Waarom letters, en niet de rolnamen zelf

Nu is de vraag te beantwoorden.

We willen per antwoordoptie **één getal aflezen van één positie** in die vector van 150.000.

`WEDERPARTIJ` is meerdere brokken. Een optie van drie brokken heeft geen enkel getal — die heeft er
drie, op drie opeenvolgende posities, en om ze te vergelijken moet je de hele reeks doorrekenen.
Dan gaat lengte meewegen: een kort antwoord wint van een lang antwoord om redenen die niets met de
inhoud te maken hebben.

Eén letter is gegarandeerd één brokje. Zes letters zijn zes posities in dezelfde vector, direct
vergelijkbaar.

> **De letters helpen het model niet.** Het leest gewoon `A = de cliënt: de partij namens wie de
> zaak of de vraag speelt` — de volledige betekenis staat er in normale woorden. Het hoeft niets af
> te korten of te onthouden.
>
> Het is een meerkeuzevraag op papier: de vraag staat er voluit, de antwoorden staan er voluit, en
> jij zet een kruisje bij A. Dat kruisje is er niet om jou te helpen denken, maar zodat de scanner
> één markering per regel kan lezen.

Let op het verschil met `<CLIENT_3ac093>` in de redactor. Dát is wél een naam vervangen door een
korte handle, zodat een extern model de relatie kan volgen zonder de echte naam te zien. Twee
verschillende mechanismen die allebei toevallig met verkorten te maken hebben.

## 5. Logprobs: wat de server werkelijk teruggeeft

Niet kansen, maar logaritmes van kansen. Omdat kansen absurd klein worden (0,000000000001) en
logaritmes leesbaar blijven. `log(1) = 0`, dus een logprob vlak bij nul betekent vrijwel zeker.

Uit een echte run, met de omrekening erbij:

| token | logprob | e^logprob = kans |
|---|---|---|
| `A` | −0,00000107 | 0,999999 |
| `Label` | −13,78 | 0,00000103 |
| `Ant` | −18,70 | 0,0000000076 |

Dat `Label` en `Ant` er überhaupt staan is de waarneming waar `decide-ontwerp.md` §8.1 op berust:
de teruggegeven lijst is een top-k over het **hele** vocabulaire, niet een verdeling die tot onze
zes labels beperkt is. Vandaar dat de adapter zelf normaliseert, en `label_mass` rapporteert —
hoeveel van de massa er vóór die normalisatie op de labels lag.

## 6. De lus: waarom genereren duur is

```
GENERATIE                                    SCORING
─────────────────────────────                ─────────────────────────────
prompt          ──► [model] ──► vector       prompt ──► [model] ──► vector
                       │                                              │
                       ▼ kies "Het"                                   ▼
prompt + "Het"  ──► [model] ──► vector                    lees 6 posities
                       │                                        │
                       ▼ kies " is"                             ▼
prompt + "Het is" ► [model] ──► vector                        klaar
                       │
                       ▼ …tot een stoptoken

50 tokens antwoord = 50 berekeningen        elk antwoord = 1 berekening
```

Daar zit het verschil. Niet in een slimmer model, niet in een andere architectuur, maar in het
niet uitvoeren van de lus.

En daar zit ook de harde grens: scoring kan alleen kiezen uit wat je vooraf kent. Een naam vinden in
vrije tekst betekent dat je het antwoord niet vooraf kent — er is dan geen verzameling om over te
normaliseren. Dat is geen implementatiedetail, dat is wiskunde.

## 7. De prefixcache

Tijdens één forward pass bouwt het model per token tussenresultaten op. Begint de volgende prompt
met exact dezelfde brokken, dan is dat werk nog geldig.

```
call 1:  [═══════ dossierchunk, ~3000 tokens ═══════][ vraag over Jan  ]
call 2:  [═══════ dossierchunk, ~3000 tokens ═══════][ vraag over Piet ]
         └────────── hergebruikt, ~0 ms ─────────────┘└─── nieuw ──────┘
```

Gemeten (`decide-ontwerp.md` §8.3): 2294 ms koud, 149 ms warm. Vijf vragen over één chunk kosten
daardoor ~2,9 s in plaats van ~11,5 s.

Het heet **prefix**cache omdat het alleen vanaf het begin werkt. Eén brokje anders halverwege en
alles daarna is ongeldig — de tussenresultaten hangen immers af van wat ervóór stond. Dat is de
reden dat de state vooraan in het promptsjabloon moet staan, en dat `decide/schema.py` dat afdwingt.

## 8. Waar dit in de code terugkomt

| Begrip hierboven | Waar |
|---|---|
| één brokje per label | `decide/schema.py`, de eis uit `decide-ontwerp.md` §5 |
| top-k over het hele vocabulaire | `decide/backend.py`, `_first_position_probs` |
| zelf normaliseren + `label_mass` | `decide/backend.py`, `_label_distribution` |
| verzameling bepaalt de noemer | `labelset_hash` in de kalibratiesleutel, §7 |
| ontsnappingswaarde | `default` in elk schema, afgedwongen bij het laden |
| prefixcache | `cache_prompt: true`, en de volgorde-eis in `_validate_template` |
