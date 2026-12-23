# Voorbeelduitrol

Eén server, de service achter localhost, en een nachtelijke meting. Dit is een voorbeeld, geen
kant-en-klare beheeromgeving: wat jouw organisatie vraagt aan logging, toegang en back-ups staat er
niet in.

## 1. Service

Volg de quickstart uit de [README](../README.nl.md) op de server. Daarna:

- **Bereikbaarheid.** De poort staat op `127.0.0.1:8000`. Houd dat zo. Draait je applicatie in een
  andere container, zet hem dan in hetzelfde Docker-netwerk en gebruik `http://pii-poort:8000`.
- **Rechten.** `chmod 600 .env`. Wie `PII_TOKEN` heeft, kan elk token uit elk dossier terugvertalen.
- **Datums.** Kies bewust: `REDACT_DATE_TIME=true` vervangt ook elk jaartal.
- **Controle vooraf.** `curl http://127.0.0.1:8000/readyz` laadt het taalmodel en test de kluis. Doe
  dit na elke herstart, anders wacht de eerste gebruiker daarop.

## 2. Back-up

De kluis is `data/vault.db`. De service schrijft er doorlopend in, dus kopieer hem niet met `cp`:

```bash
docker compose exec -T pii-poort python -c \
  "import sqlite3; sqlite3.connect('/data/vault.db').execute(\"VACUUM INTO '/data/backup.db'\")"
```

Verplaats `data/backup.db` daarna naar je back-upplek; het commando weigert een bestaand bestand.
Bewaar `PII_MASTER_KEY` ergens anders dan de back-up. Zonder sleutel is de kluis onleesbaar, en met
allebei op één plek is hij niet beschermd.

## 3. Bewaartermijn

De service ruimt niet uit zichzelf op. Plan dit dagelijks in:

```bash
docker compose exec -T pii-poort python -m app.opruimen
```

Na opruimen zijn oude tokens niet meer terug te vertalen. Stel `VAULT_RETENTION_DAYS` daarom langer in
dan je antwoorden bewaart. Back-ups vallen buiten dit commando.

## 4. Nachtelijke meting

Zet `SHADOW_LOG_ENABLED=true` in `.env` en herstart. **Vanaf dat moment bewaart de service de
geredigeerde tekst van elk verzoek, inclusief alles wat gemist is.** Dat is versleuteld, maar het zijn
persoonsgegevens.

Shadowlab zit niet in het image. Draai het vanuit de repo, met de map erin gekoppeld:

```bash
shadowlab() {
  docker compose run --rm -T -v "$PWD:/work" -w /work \
    -e PII_ENDPOINT=http://pii-poort:8000 pii-poort python -m shadowlab "$@"
}

shadowlab canary --count 45                  # 1. verzonnen berichten door de echte service
shadowlab export --source shadowlab-canary   # 2. daarna pas exporteren
```

De volgorde ligt vast: de export pakt alleen wat op dat moment in het shadow log staat.

Wil je ook echt verkeer steekproefsgewijs bekijken, dan komt daar `shadowlab sample --source
<jouw-bron>` bij. Die uitvoer bevat echte tekst met gemiste gegevens. Regel eerst waar die mag staan
en wie hem mag lezen.

Analyseren en rapporteren kan op dezelfde server of op een aparte machine:

```bash
shadowlab analyze \
  --batch data/shadowlab/export/source-shadowlab-canary/shadow-batch-*.jsonl \
  --manifest data/shadowlab/canary-manifest-*.jsonl
shadowlab report
shadowlab prune                              # wist rapporten ouder dan 30 dagen
```

Zie [naslag.md](naslag.md#shadowlab) voor de overige opties en
[shadowlab-ontwerp.md](shadowlab-ontwerp.md) voor het waarom.

## 5. Bijwerken

Een nieuwe versie kan andere dingen redigeren dan de vorige. Draai daarom vóór en na een update
dezelfde meting (`shadowlab canary --count 300 --seed 101`) en noteer de uitrol in
`shadowlab/deploys.jsonl`. Het formaat staat in `shadowlab/deploys.voorbeeld.jsonl`; dat register
hoort bij je eigen installatie en staat in `.gitignore`.
