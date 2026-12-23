#!/usr/bin/env bash
# Voert de quickstart uit README.md letterlijk uit en controleert de uitkomst.
# Draait in CI. Lokaal alleen in een verse kloon: hij schrijft .env en start de container.
set -euo pipefail
cd "$(dirname "$0")/.."
[ ! -e .env ] || { echo "FOUT: .env bestaat al; draai dit in een verse kloon"; exit 2; }

werk="$(mktemp -d)"
trap 'docker compose logs --tail 50 || true; docker compose down -v || true; rm -rf "${werk:?}"' EXIT

awk '/^<!-- quickstart -->$/ {volgt=1; next}
     volgt && /^```bash$/ {in_blok=1; volgt=0; next}
     in_blok && /^```$/ {in_blok=0; next}
     in_blok' README.md > "$werk/quickstart.sh"
[ "$(grep -c 'curl' "$werk/quickstart.sh")" -eq 2 ] || { echo "FOUT: quickstart niet gevonden"; exit 2; }

bash -euo pipefail "$werk/quickstart.sh" | tee "$werk/uitvoer"

! grep -qE 'Jansen|111222333' answer.json || { echo "FOUT: gegevens niet vervangen"; exit 1; }
grep -q 'Beste Sanne Jansen, uw polis loopt door.' "$werk/uitvoer" || { echo "FOUT: niet terugvertaald"; exit 1; }
docker compose exec -T pii-poort python -m app.opruimen
echo "QUICKSTART WERKT"
