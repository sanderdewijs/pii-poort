# Security

## Reporting a vulnerability

Please report privately, not in a public issue: open the **Security** tab of this repository and
choose **Report a vulnerability**. You will get a reply there.

Useful reports include: reading vault contents without the master key, bypassing `X-PII-Token`,
original values ending up in logs or responses where they do not belong, and tokens from one
`vault_id` being resolvable in another.

**Never include real personal data**, not even as proof. Reproduce the problem with invented values.

A name or number that the redactor misses is not a vulnerability but a known property of detection.
Report it with the *Missed redaction* issue template, using an invented value of the same shape.

## Supported versions

Only the latest release receives fixes.

## What the service assumes

- It listens on localhost or a private network. There is one shared token, no user accounts, no rate
  limiting and no TLS. Put a reverse proxy in front of it if it has to cross a network.
- `PII_MASTER_KEY` protects the vault. Whoever has both the key and `vault.db` has the original
  values. Keep them apart, and keep the key out of backups of the vault.
- Whoever has `PII_TOKEN` can translate tokens back for every `vault_id`. The service does not decide
  who may see which vault; the calling application does.
- The shadow log (`SHADOW_LOG_ENABLED`, off by default) stores redacted text, including everything the
  redactor missed. Treat it as personal data.
