# pii-poort

*[English](README.md)*

**Laat een taalmodel meewerken aan Nederlandse dossiers zonder dat het de echte namen ziet, en meet
wat er toch doorheen glipt.**

https://github.com/user-attachments/assets/37fdcb28-7e1f-4e36-ab36-b8a9723ae97d

*Zie in één minuut hoe het werkt. De film toont de volledige opstelling: de vierde
lamp, Context, en de tweede controle gebruiken allebei GLiNER, en dat is optioneel. Twijfelgevallen
naar een mens sturen en de nachtelijke proef draaien regel je zelf, in je eigen applicatie en planning.*

pii-poort is een kleine service die je zelf draait. Hij vervangt persoonsgegevens in Nederlandse
tekst door tokens, jij stuurt het resultaat naar een taalmodel, en in het antwoord zet hij de echte
waarden terug.

```text
jouw tekst     Sanne Jansen (BSN 999990111) belde over haar polis.
het model ziet <PERSON_bb3d77> (BSN <NL_BSN_dfa508>) belde over haar polis.
het model zegt Beste <PERSON_bb3d77>, uw polis loopt door.
jij krijgt     Beste Sanne Jansen, uw polis loopt door.
```

De tokens hangen af van je eigen sleutel, dus bij jou zien ze er anders uit.

Wat erin zit:

- **Nederlandse detectie in lagen.** BSN, IBAN, adressen, telefoon-, polis- en KvK-nummers op patroon
  en controlegetal, namen met een taalmodel. Gegevens die jouw applicatie al kent gaan voor en winnen
  altijd.
- **Omkeerbaar.** Dezelfde waarde krijgt binnen één dossier altijd hetzelfde token, dus het model ziet
  één persoon in plaats van drie. De echte waarden blijven in een versleutelde kluis op jouw machine.
- **Een tweede blik.** `/v1/verify` controleert geredigeerde tekst met een andere detector dan degene
  die redigeerde.
- **Een meetinstrument.** Shadowlab stuurt verzonnen namen en nummers door de service en telt wat
  eruit lekt.

## Wat dit niet doet

- **Het anonimiseert niet.** Dit is pseudonimiseren. De uitvoer blijft een persoonsgegeven onder de
  AVG, omdat jij het kunt terugdraaien en omdat de context iemand ook zonder naam kan aanwijzen.
- **Het vindt niet alles.** Detectie is nooit volledig. Een gemiste naam komt bij het model terecht.
- **Het beslist niet voor je.** Of je deze tekst naar deze aanbieder mag sturen is je eigen
  beoordeling, meestal een DPIA. Dit project is geen juridisch advies.

## Snel beginnen

Je hebt Docker nodig. De eerste keer bouwen duurt een paar minuten en haalt het Nederlandse taalmodel
op.

```bash
git clone https://github.com/sanderdewijs/pii-poort.git
cd pii-poort
```

<!-- quickstart -->
```bash
# Twee geheimen. Bewaar de master key goed: zonder die sleutel is de kluis onleesbaar.
printf 'PII_TOKEN=%s\nPII_MASTER_KEY=%s\n' "$(openssl rand -hex 32)" "$(openssl rand -base64 32)" > .env

# De container draait als gebruiker 1000 en moet hier kunnen schrijven.
mkdir -p data
if [ "$(uname)" = Linux ]; then sudo chown 1000:1000 data; fi

docker compose up --build --wait
```

Vervang de persoonsgegevens in een zin:

<!-- quickstart -->
```bash
source .env
curl -s http://127.0.0.1:8000/v1/pseudonymize \
  -H "X-PII-Token: $PII_TOKEN" -H "Content-Type: application/json" \
  -d '{"text": "Sanne Jansen (BSN 999990111) belde over haar polis.", "vault_id": "demo"}' \
  | tee answer.json
```

Doe alsof een model het token in een antwoord gebruikt, en vertaal het terug:

<!-- quickstart -->
```bash
NAME=$(grep -o '<PERSON_[0-9a-f]*>' answer.json | head -1)
curl -s http://127.0.0.1:8000/v1/depseudonymize \
  -H "X-PII-Token: $PII_TOKEN" -H "Content-Type: application/json" \
  -d "{\"text\": \"Beste $NAME, uw polis loopt door.\", \"vault_id\": \"demo\"}"
```

`/v1/verify` heeft GLiNER nodig, en dat maakt het image een stuk groter. Zet `WITH_GLINER=true` in
`.env` en bouw opnieuw. Alle instellingen staan in [`.env.example`](.env.example).

## Hoe goed werkt het?

Van 1755 verzonnen waarden in 900 gegenereerde berichten kwamen er 1746 volledig schoon uit (99,5%).
Alle 9 lekken waren namen, van de 904: 5 volledig en 4 gedeeltelijk.

| Soort | Waarden | Schoon |
|---|---:|---:|
| Namen | 904 | 895 |
| BSN | 252 | 252 |
| Polisnummers | 143 | 143 |
| Telefoonnummers | 137 | 137 |
| E-mailadressen | 108 | 108 |
| Adressen | 106 | 106 |
| IBAN | 105 | 105 |

**Lees dit als een bovengrens.** De berichten komen uit een vaste set sjablonen waarop de detectie is
afgesteld, met namen uit een beperkte lijst. Echte tekst is rommeliger. Meet het op je eigen situatie;
daar is shadowlab voor. De cijfers zijn van 23 december 2026, zonder GLiNER, en je kunt ze
[narekenen](docs/naslag.md#de-cijfers-uit-de-readme-narekenen).

Er is ook een prijs aan de andere kant: standaard worden alle datums vervangen, en dat kan een
tijdlijn onleesbaar maken. Zet `REDACT_DATE_TIME=false` als je de datums nodig hebt.

## Alternatieven

- [Deduce](https://github.com/vmenger/deduce) (GPL-3.0): een Python-bibliotheek met regels voor
  Nederlandse medische tekst, met een gepubliceerde validatie. Een goede keuze als je medische
  notities wilt de-identificeren en de waarden niet terug hoeft.
- [OpenAnonymiser](https://github.com/nenamagdalenaa/OpenAnonymiser) (EUPL-1.2): een Nederlandse API
  en webinterface op Presidio, die ook pdf-bestanden verwerkt.
- [Presidio](https://github.com/data-privacy-stack/presidio) (MIT): het raamwerk onder dit project.
  Kies dat rechtstreeks als je zelf een pijplijn wilt bouwen of andere talen nodig hebt.

Kies pii-poort als het antwoord van een model met de echte namen terug moet komen, en als je wilt
blijven meten wat er lekt.

## Documentatie

- [Naslag](docs/naslag.md): API, detectielagen, instellingen, shadowlab
- [Voorbeelduitrol](docs/uitrol-voorbeeld.md): server, back-ups, bewaartermijn, nachtelijke meting
- [Wat we leerden](docs/learnings-pii-redactie.md) over Nederlandse tekst redigeren
- [Werkafspraken en index van de ontwerpdocumenten](CLAUDE.md)

**Experimenteel:** `decide/` (keuzes door een lokaal model) en `shadowlab/reid/` (een
herleidbaarheidsmeting die niet verder wordt ontwikkeld). De service gebruikt geen van beide.

## Bijdragen

Zie [CONTRIBUTING.md](CONTRIBUTING.md). **Plak nooit echte teksten in een issue of pull request.**
Meld beveiligingsproblemen privé, zie [SECURITY.md](SECURITY.md).

## Licentie

[Apache License 2.0](LICENSE); de bronnen van de namenlijsten staan in [NOTICE](NOTICE). De modellen
zitten niet in deze repo en hebben hun eigen licentie: spaCy `nl_core_news_lg` is CC BY-SA 4.0, GLiNER
`urchade/gliner_multi_pii-v1` is Apache 2.0. Een Docker-image dat je zelf bouwt bevat het spaCy-model;
houd daar rekening mee als je het image verspreidt.
