"""``shadowlab_toon_lekken.py`` toont de tekst wél — dat is zijn taak.

Het spiegelbeeld van ``test_decide_review_kenmerken.py``: dezelfde nep-fixture
met dezelfde canary, maar hier de eis dat de canary er juist wél uit komt, met
de metadata (batchdatum uit de bestandsnaam, lagen, notitie) erbij. Zo kan
niemand per ongeluk beide scripts "veilig" maken door de tekst overal weg te
laten, en blijft vastliggen welk script wat mag.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import shadowlab_toon_lekken as toon  # noqa: E402

from tests.test_decide_review_kenmerken import CANARY, _schrijf_nep_shadowlab  # noqa: E402


def _fixture(tmp_path: Path) -> Path:
    base = tmp_path / "shadowlab"
    _schrijf_nep_shadowlab(base)
    # Bestandsnaam met batchtijdstempel, zoals de echte batches heten.
    (base / "findings" / "2026-09-01.jsonl").rename(
        base / "findings" / "findings-shadow-batch-20260901T181500Z.jsonl"
    )
    return base


def test_toont_de_lekken_binnen_scope_met_tekst(tmp_path: Path, capsys) -> None:
    base = _fixture(tmp_path)
    assert toon.main(["--shadowlab", str(base)]) == 0
    uit = capsys.readouterr().out
    assert "2 geselecteerd (verdict=lek, scope=redactie)" in uit
    assert CANARY in uit, "dit script hoort de tekst juist te tonen"
    assert f"notitie over {CANARY}" in uit
    assert "2026-09-01 18:15" in uit
    assert "«" in uit and "»" in uit
    assert "req-1" in uit and "req-4" in uit
    assert "req-5" not in uit  # DATE_TIME valt buiten de redactiescope


def test_scope_alle_en_verdictfilter(tmp_path: Path, capsys) -> None:
    base = _fixture(tmp_path)
    assert toon.main(["--shadowlab", str(base), "--scope", "alle"]) == 0
    assert "3 geselecteerd" in capsys.readouterr().out
    assert toon.main(["--shadowlab", str(base), "--verdict", "vals_alarm", "--type", "PERSON"]) == 0
    uit = capsys.readouterr().out
    assert "1 geselecteerd" in uit
    assert "categorie briefwending" in uit
    assert toon.main(["--shadowlab", str(base), "--request-id", "req-4"]) == 0
    uit = capsys.readouterr().out
    assert "1 geselecteerd" in uit and "PERSON_a4f2c1" in uit
