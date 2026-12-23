# pii-poort

*[Nederlands](README.nl.md)*

**Let a language model work on Dutch case files without showing it the real names, and measure what
still slips through.**

https://github.com/user-attachments/assets/6f3e6da5-7a12-405b-9d4a-4ccd589d9d9e



*See how it works in one minute. The film shows the full setup: the fourth lamp,
Context, and the second check both use GLiNER, which is optional. Sending doubtful texts to a person
and running the nightly test are up to your own application and schedule.*

pii-poort is a small service you run yourself. It replaces personal data in Dutch text with tokens,
you send the result to a language model, and it puts the original values back into the answer.

```text
your text      Sanne Jansen (BSN 999990111) belde over haar polis.
the model sees <PERSON_bb3d77> (BSN <NL_BSN_dfa508>) belde over haar polis.
the model says Beste <PERSON_bb3d77>, uw polis loopt door.
you get back   Beste Sanne Jansen, uw polis loopt door.
```

The tokens depend on your own key, so yours will look different.

What it combines:

- **Dutch detection in layers.** BSN, IBAN, addresses, phone, policy and company numbers by pattern
  and checksum, names by language model. Values your application already knows come first and always
  win.
- **Reversible.** The same value always gets the same token within one case, so the model sees one
  person instead of three. The originals stay in an encrypted vault on your machine.
- **A second opinion.** `/v1/verify` checks redacted text with a different detector than the one that
  redacted it.
- **A measuring instrument.** Shadowlab sends invented names and numbers through the service and
  counts what gets out.

## What it does not do

- **It does not anonymise.** This is pseudonymisation. The output is still personal data under the
  GDPR, because you can reverse it, and because context can identify someone without a name.
- **It does not find everything.** Detection is never complete. A missed name reaches the model.
- **It does not decide for you.** Whether you may send this text to this provider is your assessment,
  usually a DPIA. This project is not legal advice.

## Quickstart

You need Docker. The first build takes a few minutes and downloads the Dutch language model.

```bash
git clone https://github.com/sanderdewijs/pii-poort.git
cd pii-poort
```

<!-- quickstart -->
```bash
# Two secrets. Keep the master key safe: without it the vault cannot be read.
printf 'PII_TOKEN=%s\nPII_MASTER_KEY=%s\n' "$(openssl rand -hex 32)" "$(openssl rand -base64 32)" > .env

# The container runs as user 1000 and must be able to write here.
mkdir -p data
if [ "$(uname)" = Linux ]; then sudo chown 1000:1000 data; fi

docker compose up --build --wait
```

Replace the personal data in a sentence:

<!-- quickstart -->
```bash
source .env
curl -s http://127.0.0.1:8000/v1/pseudonymize \
  -H "X-PII-Token: $PII_TOKEN" -H "Content-Type: application/json" \
  -d '{"text": "Sanne Jansen (BSN 999990111) belde over haar polis.", "vault_id": "demo"}' \
  | tee answer.json
```

Pretend a model used the token in a reply, and translate it back:

<!-- quickstart -->
```bash
NAME=$(grep -o '<PERSON_[0-9a-f]*>' answer.json | head -1)
curl -s http://127.0.0.1:8000/v1/depseudonymize \
  -H "X-PII-Token: $PII_TOKEN" -H "Content-Type: application/json" \
  -d "{\"text\": \"Beste $NAME, uw polis loopt door.\", \"vault_id\": \"demo\"}"
```

`/v1/verify` needs GLiNER, which makes the image a good deal larger. Put `WITH_GLINER=true` in `.env`
and build again. All settings are in [`.env.example`](.env.example).

## How well does it work?

On 900 generated messages containing 1755 invented values, 1746 came out completely clean (99.5%).
All 9 leaks were names, out of 904: 5 whole and 4 partial.

| Kind | Values | Clean |
|---|---:|---:|
| Names | 904 | 895 |
| BSN | 252 | 252 |
| Policy numbers | 143 | 143 |
| Phone numbers | 137 | 137 |
| E-mail addresses | 108 | 108 |
| Addresses | 106 | 106 |
| IBAN | 105 | 105 |

**Read this as an upper bound.** The messages come from a fixed set of templates that the detection
was tuned on, with names from a limited list. Real text is messier. Measure on your own situation;
that is what shadowlab is for. The figures are from 23 December 2026, without GLiNER, and you can
[reproduce them](docs/naslag.md#de-cijfers-uit-de-readme-narekenen).

There is a cost in the other direction too: by default all dates are replaced, which can make a
timeline unreadable. Set `REDACT_DATE_TIME=false` if your use needs the dates.

## Alternatives

- [Deduce](https://github.com/vmenger/deduce) (GPL-3.0): a rule-based Python library for Dutch
  clinical text, with a published validation. A good choice if you want to de-identify medical notes
  and do not need the values back.
- [OpenAnonymiser](https://github.com/nenamagdalenaa/OpenAnonymiser) (EUPL-1.2): a Dutch API and web
  interface on Presidio that also handles PDF files.
- [Presidio](https://github.com/data-privacy-stack/presidio) (MIT): the framework underneath this
  project. Choose it directly if you want to build your own pipeline or need other languages.

Choose pii-poort if a model's answer has to come back with the real names in it, and if you want to
keep measuring what leaks.

## Documentation

The documentation is in Dutch.

- [Reference](docs/naslag.md): API, detection layers, settings, shadowlab
- [Example deployment](docs/uitrol-voorbeeld.md): server, backups, retention, nightly measurement
- [What we learned](docs/learnings-pii-redactie.md) about redacting Dutch text
- [Working rules and index of design documents](CLAUDE.md)

**Experimental:** `decide/` (choices by a local model) and `shadowlab/reid/` (a re-identification
measurement that is no longer being developed). The service does not use either.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). **Never paste real text in an issue or pull request.** Report
security problems privately, see [SECURITY.md](SECURITY.md).

## Licence

[Apache License 2.0](LICENSE); sources of the name lists are in [NOTICE](NOTICE). The models are not
in this repository and have their own licences: spaCy `nl_core_news_lg` is CC BY-SA 4.0, GLiNER
`urchade/gliner_multi_pii-v1` is Apache 2.0. A Docker image you build contains the spaCy model; keep
that in mind if you distribute the image.
