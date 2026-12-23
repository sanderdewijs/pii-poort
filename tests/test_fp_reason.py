"""Guardtests voor de ruisredenen van het lokale inspectiescript.

De regels sorteren echte residual-kandidaten. Extra dekking is alleen nuttig
als persoonsnamen buiten de verruimde patronen blijven en de agreement-modus
uitsluitend tellingen toont.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from shadowlab.review import FP_CATEGORIES

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import shadowlab_inspect_misses as inspect_misses  # noqa: E402

SCRIPT = SCRIPTS / "shadowlab_inspect_misses.py"


@pytest.mark.parametrize(
    ("label", "reden"),
    [
        ("Mobiel:", "typewoord zonder waarde"),
        ("Tel", "typewoord zonder waarde"),
        ("Telefoonnr:", "typewoord zonder waarde"),
        ("e-mailadres cliënt", "typewoord zonder waarde"),
        ("Geb. datum", "typewoord zonder waarde"),
        ("cliënt: telefoonnummer", "typewoord zonder waarde"),
    ],
)
def test_typewoordvarianten_blijven_beperkt_tot_een_volledig_veldlabel(
    label: str, reden: str
) -> None:
    """Veel veldlabels weken alleen in afkorting, eigenaar of dubbele punt af."""
    assert inspect_misses.fp_reason(label, "PERSON") == reden


@pytest.mark.parametrize(
    "groet",
    ["Groet,", "Met vriendelijke groet", "Hartelijke groeten:"],
)
def test_vaste_groetformules_met_leesteken_worden_herkend(groet: str) -> None:
    """Een vaste slotformule is ruis, maar vrije tekst na een groetwoord niet."""
    assert inspect_misses.fp_reason(groet, "PERSON") == "groet of NL-werkwoord"


@pytest.mark.parametrize(
    "naam",
    [
        "Anne de Vries",
        "Youssef El Amrani",
        "PIET",
        "Élodie",
        "Ben,",
        "mijn man Piet",
    ],
)
def test_verruimde_regels_raken_geen_realistische_persoonsnamen(naam: str) -> None:
    """Ook namen met tussenvoegsel, hoofdletters of relatiecontext zijn geen labels.

    ``mijn man Piet`` raakt de bestaande relatiewoordregel wel. Daarom toetsen
    we hier rechtstreeks de twee verruimde patronen en niet hun gezamenlijke
    uitkomst via ``fp_reason()``.
    """
    flat = naam.lower()
    assert inspect_misses.RX_TYPEWOORD.match(flat) is None
    assert inspect_misses.RX_GROET.match(flat) is None
    if naam != "mijn man Piet":
        assert inspect_misses.fp_reason(naam, "PERSON") is None


@pytest.mark.parametrize(
    ("tekst", "type_naam", "verwacht"),
    [
        ("Geachte heer", "PERSON", "briefwending"),
        ("Telefoonnr:", "PERSON", "typewoord zonder waarde"),
        ("mijn moeder", "PERSON", "familie-/relatiewoord"),
        ("42-jarige", "PERSON", "leeftijdsomschrijving"),
        ("cardioloog", "PERSON", "beroep/rol"),
        ("Met vriendelijke groet", "PERSON", "groet of NL-werkwoord"),
        ("paracetamol", "PERSON", "medicijn/supplement"),
        ("teek", "PERSON", "diernaam"),
        ("ziekenhuis", "PERSON", "organisatie, geen persoon"),
        ("COPD", "PERSON", "ziektenaam/afkorting"),
        ("a", "PERSON", "te kort voor een naam"),
        ("########", "PERSON", "al-gemaskeerde ###-reeks"),
        ("12345678", "NL_BSN", "geen geldig BSN-formaat"),
        ("geen iban", "NL_IBAN", "geen geldig IBAN-formaat"),
    ],
)
def test_fp_reason_gebruikt_alleen_de_gedeelde_woordenschat(
    tekst: str, type_naam: str, verwacht: str
) -> None:
    """Review en inspectie mogen niet ongemerkt elk hun eigen categorieën krijgen."""
    reden = inspect_misses.fp_reason(tekst, type_naam)
    assert reden == verwacht
    assert reden in FP_CATEGORIES


def _schrijf_agreement_fixture(base: Path, canary: str) -> tuple[Path, Path]:
    """Schrijf drie fictieve findings en bijbehorende verdicts."""
    findings = base / "findings"
    review = base / "review"
    findings.mkdir(parents=True)
    review.mkdir(parents=True)
    batch_id = "shadow-batch-20990101T120000Z"
    (findings / f"summary-{batch_id}.json").write_text(
        json.dumps({"batch_id": batch_id, "stream": "productie"}),
        encoding="utf-8",
    )
    kandidaten = [
        ("req-label", "e-mailadres cliënt", "vals_alarm", "typewoord zonder waarde"),
        ("req-canary", canary, "lek", None),
        ("req-groet", "Groet,", "lek", None),
    ]
    with (findings / f"findings-{batch_id}.jsonl").open("w", encoding="utf-8") as fh:
        for request_id, kandidaat, _verdict, _category in kandidaten:
            fh.write(json.dumps({
                "request_id": request_id,
                "start": 0,
                "end": len(kandidaat),
                "type": "PERSON",
                "score": 0.7,
                "snippet": f"{kandidaat} context met {canary}",
                "canary": False,
            }, ensure_ascii=False) + "\n")
    with (review / "verdicts.jsonl").open("w", encoding="utf-8") as fh:
        for request_id, kandidaat, verdict, category in kandidaten:
            fh.write(json.dumps({
                "batch_id": batch_id,
                "request_id": request_id,
                "target": "residual",
                "span": [0, len(kandidaat)],
                "type": "PERSON",
                "verdict": verdict,
                "category": category,
                "reviewed_at": "2099-01-01T13:00:00+00:00",
                "note": f"notitie met {canary}",
            }, ensure_ascii=False) + "\n")
    return findings, review


def test_agreement_print_uitsluitend_aggregaten(tmp_path: Path, capsys) -> None:
    """Een canary in kandidaat, snippet en notitie mag nooit via de meting lekken."""
    canary = "ZEBRAPAD-QX-7731"
    findings, review = _schrijf_agreement_fixture(tmp_path, canary)

    rc = inspect_misses.main([
        "--findings", str(findings),
        "--review-dir", str(review),
        "--agreement",
    ])
    uitvoer = capsys.readouterr()

    assert rc == 0, uitvoer.out + uitvoer.err
    assert canary not in uitvoer.out
    assert canary not in uitvoer.err
    assert "e-mailadres cliënt" not in uitvoer.out
    assert "Groet," not in uitvoer.out
    assert "typewoord zonder waarde" in uitvoer.out
    assert "Bevestigde lekken met voorspelde reden: 1 van 2" in uitvoer.out


def test_script_draait_standalone_zonder_het_pakket() -> None:
    """Zonder venv en zonder ``shadowlab`` op ``sys.path`` moet dit script starten.

    De kop van het script belooft "draait volledig lokaal", en
    ``REDACTED_TYPES`` in ``shadowlab/review.py`` legt uit dat ``IN_SCOPE``
    bewust gedupliceerd is "omdat dat script standalone draait zonder de
    package". Op 22-09-2026 sneuvelde die eigenschap: een import van
    ``shadowlab.review`` boven in het bestand liet hem met een
    ModuleNotFoundError afbreken. De hele suite bleef groen, want pytest heeft
    de repo-root toch al op het pad — precies de stille variant. De import
    staat nu in ``print_agreement``; deze test houdt dat zo.
    """
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"],
        capture_output=True,
        text=True,
        check=False,
        cwd=tempfile.gettempdir(),
        env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
    )
    assert result.returncode == 0, result.stderr
    assert "--agreement" in result.stdout


def test_vormsectie_toont_signaturen_en_geen_inhoud(tmp_path: Path, capsys) -> None:
    """De vormsectie is de enige plek waar de meetmodus iets over de tekst zegt.

    Hij moet daar dus niets van prijsgeven: een signatuur draagt geen lengte
    en geen inhoud (``vorm_signatuur`` in ``decide_review_kenmerken.py`` heeft
    daar eigen tests voor). De sectie bestaat omdat de meting van 22-09-2026
    liet zien dat de verruimde patronen nul opleverden: de gemiste valse
    alarmen zijn kale losse woorden, geen veldlabels. En omdat de vorm ``Xx``
    zowel bij gemiste valse alarmen als bij bevestigde lekken voorkomt, is de
    vorm géén grond om iets weg te filteren — die overlap hoort zichtbaar te
    zijn in de uitdraai zelf.
    """
    canary = "Zr4kq Vondelbrugh"
    findings, review = _schrijf_agreement_fixture(tmp_path, canary)

    rc = inspect_misses.main([
        "--agreement", "--findings", str(findings), "--review-dir", str(review),
    ])
    uit = capsys.readouterr().out

    assert rc == 0, uit
    assert canary not in uit
    for woord in canary.split():
        assert woord not in uit
    assert "Bevestigde lekken met voorspelde reden:" in uit
