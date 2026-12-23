"""Verdict-grootboek: oordelen zonder persoonsgegevens, append-only.

Aanleiding: residual_count is een teller zonder betekenis zolang niemand
vastlegt of een vondst een écht lek was of vals alarm. Dit bestand is
permanent en deelbaar met een DPO, dus de tests bewaken vooral wat er
níet in mag: snippets, brontekst, cijferreeksen in notes.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from shadowlab.__main__ import main
from shadowlab.config import ShadowlabConfig
from shadowlab.review import (
    append_verdict,
    heuristic_agreement,
    latest_verdicts,
    load_verdicts,
    pending_items,
    precision_summary,
    sort_review_queue,
    verdict_key,
    verdicts_path,
)


def _verdict(**overrides: object) -> dict:
    row: dict = {
        "batch_id": "shadow-batch-20260816T100000Z",
        "request_id": "req-1",
        "target": "residual",
        "span": [10, 20],
        "type": "PERSON",
        "layers": ["presidio"],
        "recognizer": None,
        "score": 0.9,
        "verdict": "lek",
        "category": None,
        "predicted_fp_reason": None,
        "reviewer": "beoordelaar",
        "reviewed_at": "2026-08-16T12:00:00+00:00",
        "note": None,
    }
    row.update(overrides)
    return row


def _finding(**overrides: object) -> dict:
    row: dict = {
        "request_id": "req-1",
        "layer": "presidio",
        "type": "PERSON",
        "start": 10,
        "end": 20,
        "snippet": "context »naam« context",
        "score": 0.9,
        "canary": False,
    }
    row.update(overrides)
    return row


def _hit_finding(request_id: str, hit: str, **overrides: object) -> dict:
    """Finding waarvan de span precies ``hit`` uit de snippet snijdt.

    Tien tekens prefix, dezelfde straal als de analyselaag. De tekst is
    verzonnen; de span wijst niet naar de context eromheen.
    """
    prefix = "x" * 10
    snippet = f"{prefix}{hit} yyyyyyyyyy"
    return _finding(
        request_id=request_id,
        start=len(prefix),
        end=len(prefix) + len(hit),
        snippet=snippet,
        **overrides,
    )


def _queue_item(
    request_id: str,
    hit: str,
    *,
    reason: str | None = None,
    span: list | None = None,
    snippet: str | None = None,
    score: float = 0.1,
) -> dict:
    """Item zoals de wachtrij hem aan ``sort_review_queue`` geeft, met verzonnen tekst."""
    prefix = "x" * 10
    if snippet is None:
        snippet = f"{prefix}{hit} yyyyyyyyyy"
    if span is None:
        span = [len(prefix), len(prefix) + len(hit)]
    return {
        "batch_id": "shadow-batch-test",
        "request_id": request_id,
        "target": "residual",
        "type": "PERSON",
        "span": span,
        "snippet": snippet,
        "predicted_fp_reason": reason,
        "score": score,
        "layers": ["presidio"],
    }


def _ids(items: list[dict]) -> list[str]:
    return [item["request_id"] for item in items]


def _write_batch(
    findings_dir: Path,
    batch_id: str,
    findings: list[dict],
    *,
    stream: str = "productie",
) -> None:
    findings_dir.mkdir(parents=True, exist_ok=True)
    (findings_dir / f"summary-{batch_id}.json").write_text(
        json.dumps({"batch_id": batch_id, "stream": stream}),
        encoding="utf-8",
    )
    (findings_dir / f"findings-{batch_id}.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in findings),
        encoding="utf-8",
    )


# ----------------------------------------------------------------- grootboek


def test_a_revised_verdict_displaces_the_old_one_without_erasing_it(
    tmp_path: Path,
) -> None:
    """Bewijsmateriaal hoort te blijven staan; een herziening is een nieuwe regel."""
    path = verdicts_path(tmp_path)
    first = append_verdict(path, _verdict(verdict="vals_alarm"))
    second = append_verdict(
        path,
        _verdict(verdict="lek", reviewed_at="2026-08-16T13:00:00+00:00"),
    )

    rows = load_verdicts(path)
    assert len(rows) == 2
    assert rows[0]["verdict"] == "vals_alarm"
    assert rows[1]["verdict"] == "lek"
    latest = latest_verdicts(rows)
    assert latest[verdict_key(first)]["verdict"] == "lek"
    assert latest[verdict_key(second)] is rows[1]


def test_later_file_order_wins_when_timestamps_tie(tmp_path: Path) -> None:
    """Twee toetsaanslagen in dezelfde seconde: de latere regel is de herziening."""
    path = verdicts_path(tmp_path)
    append_verdict(path, _verdict(verdict="onduidelijk"))
    append_verdict(path, _verdict(verdict="lek"))

    latest = latest_verdicts(load_verdicts(path))
    assert latest[verdict_key(_verdict())]["verdict"] == "lek"


def test_pending_items_drop_findings_that_already_have_a_verdict() -> None:
    findings = [_finding(), _finding(request_id="req-2", start=40, end=50)]
    judged = [_verdict()]

    pending = pending_items(findings, judged, batch_id="shadow-batch-20260816T100000Z")

    assert [item["request_id"] for item in pending] == ["req-2"]


def test_pending_items_drop_masked_noise_double_redaction() -> None:
    # Een span die volledig uit een ###-masker bestaat is al geredigeerd en
    # bevat geen PII; een NER-laag flagt de reeks opnieuw. Dubbele redactie,
    # geen lek -> niet in de wachtrij.
    masked = _finding(
        request_id="req-mask",
        kind="redaction",
        type="DATE_TIME",
        start=10,
        end=20,
        snippet="0123456789##########tail",
    )
    real = _finding(
        request_id="req-real",
        start=10,
        end=20,
        snippet="0123456789Jan Jansentail",
    )

    pending = pending_items([masked, real], [], batch_id="b1")

    assert [item["request_id"] for item in pending] == ["req-real"]


def test_pending_items_keep_partial_redaction_that_still_leaks() -> None:
    # 'mevrouw ###### Zwiers': de achternaam lekt over het masker heen. De
    # <3-drempel houdt dit item bewust in de wachtrij.
    partial = _finding(
        request_id="req-partial",
        kind="redaction",
        type="PERSON",
        start=10,
        end=23,
        snippet="0123456789###### Zwierstail",
    )

    pending = pending_items([partial], [], batch_id="b1")

    assert [item["request_id"] for item in pending] == ["req-partial"]


def test_two_layers_on_the_same_span_are_one_pending_item() -> None:
    """Het oordeel gaat over de plek, niet over de laag die hem zag."""
    findings = [
        _finding(layer="presidio", score=0.7),
        _finding(layer="ollama", score=0.4),
    ]

    pending = pending_items(findings, [], batch_id="b1")

    assert len(pending) == 1
    assert pending[0]["layers"] == ["ollama", "presidio"]


def test_record_schoon_closes_every_open_item_of_that_record() -> None:
    """De noemer die er niet was: dit record is gezien en er zat niets echts bij."""
    findings = [
        _finding(start=10, end=20),
        _finding(start=40, end=50, type="NL_BSN"),
        _finding(request_id="req-2", start=1, end=4),
    ]
    clean = [
        _verdict(
            target="record",
            span=None,
            type=None,
            layers=[],
            verdict="record_schoon",
        )
    ]

    pending = pending_items(
        findings, clean, batch_id="shadow-batch-20260816T100000Z"
    )

    assert [item["request_id"] for item in pending] == ["req-2"]


def test_canary_findings_never_enter_the_queue() -> None:
    """Canary's hebben al ground truth; die beoordelen is theater."""
    findings = [
        _finding(kind="redactor_miss", start=1, end=8),
        _finding(kind="redactor_partial", start=9, end=16),
        _finding(canary=True, start=20, end=30),
        _finding(request_id="req-prod", start=40, end=50),
    ]

    pending = pending_items(findings, [], batch_id="b1")

    assert [item["request_id"] for item in pending] == ["req-prod"]


def test_a_redaction_finding_is_queued_as_the_other_direction() -> None:
    """Over-redactie heeft een eigen target; meeliften op residual zou de kant omdraaien."""
    findings = [
        {
            "kind": "redaction",
            "request_id": "req-1",
            "type": "PERSON",
            "layer": "ner",
            "recognizer": "SpacyRecognizer",
            "score": 0.8,
            "token_start": 4,
            "token_end": 16,
            "snippet": "weggehaald",
            "canary": False,
        }
    ]

    pending = pending_items(findings, [], batch_id="b1")

    assert len(pending) == 1
    assert pending[0]["target"] == "redaction"
    assert pending[0]["span"] == [4, 16]
    assert pending[0]["recognizer"] == "SpacyRecognizer"


def test_precision_is_none_when_the_denominator_is_zero() -> None:
    rows = [
        _verdict(verdict="onduidelijk"),
        _verdict(
            request_id="req-2",
            type="NL_BSN",
            verdict="onduidelijk",
            reviewed_at="2026-08-16T12:01:00+00:00",
        ),
    ]

    summary = precision_summary(rows)

    assert summary["by_type"] == {}
    assert summary["totals"]["onduidelijk"] == 2
    assert summary["totals"]["lek"] == 0
    assert summary["over_redaction"]["rate"] is None


def test_masked_artefacts_do_not_count_as_over_redaction() -> None:
    """Een ###-masker dat opnieuw als entiteit gelezen wordt is geen redactiebeslissing."""
    rows = [
        _verdict(
            target="redaction",
            verdict="vals_alarm",
            category="al-gemaskeerde ###-reeks",
            span=[0, 10],
        ),
        _verdict(
            target="redaction",
            verdict="vals_alarm",
            category="familie-/relatiewoord",
            span=[20, 25],
        ),
        _verdict(target="redaction", verdict="lek", span=[30, 40]),
    ]

    over = precision_summary(rows)["over_redaction"]

    assert over["artefact"] == 1
    assert over["vals_alarm"] == 1
    assert over["rate"] == 0.5


def test_precision_is_lek_over_decided_items_only() -> None:
    rows = [
        _verdict(verdict="lek"),
        _verdict(
            request_id="req-2",
            span=[30, 40],
            verdict="vals_alarm",
            reviewed_at="2026-08-16T12:01:00+00:00",
        ),
        _verdict(
            request_id="req-3",
            span=[50, 60],
            verdict="onduidelijk",
            reviewed_at="2026-08-16T12:02:00+00:00",
        ),
    ]

    summary = precision_summary(rows)

    assert summary["by_type"]["PERSON"]["precision"] == 0.5
    assert summary["by_layer"]["presidio"]["precision"] == 0.5


def test_heuristic_agreement_counts_leaks_the_filter_hid() -> None:
    """Het belangrijkste getal: hoe vaak de heuristiek een écht lek wegfilterde."""
    rows = [
        _verdict(
            predicted_fp_reason="familie-/relatiewoord",
            verdict="vals_alarm",
        ),
        _verdict(
            request_id="req-2",
            span=[30, 40],
            predicted_fp_reason="briefwending",
            verdict="lek",
            reviewed_at="2026-08-16T12:01:00+00:00",
        ),
        _verdict(
            request_id="req-3",
            span=[50, 60],
            predicted_fp_reason=None,
            verdict="lek",
            reviewed_at="2026-08-16T12:02:00+00:00",
        ),
    ]

    agreement = heuristic_agreement(rows)

    assert agreement["predicted_fp"] == 2
    assert agreement["confirmed_fp"] == 1
    assert agreement["hidden_leak"] == 1
    assert agreement["hidden_leak_rate"] == 0.5


def test_a_note_with_a_long_digit_run_is_refused(tmp_path: Path) -> None:
    """Een BSN in een permanente, deelbare file ondermijnt waarom het grootboek bestaat."""
    path = verdicts_path(tmp_path)

    with pytest.raises(ValueError, match="zes of meer cijfers"):
        append_verdict(path, _verdict(note="lijkt op 1234567"))

    assert load_verdicts(path) == []


def test_a_note_is_capped_at_two_hundred_characters(tmp_path: Path) -> None:
    path = verdicts_path(tmp_path)
    written = append_verdict(path, _verdict(note="x" * 250))

    assert written["note"] is not None
    assert len(written["note"]) == 200


def test_a_verdict_never_contains_a_snippet(tmp_path: Path) -> None:
    path = verdicts_path(tmp_path)

    with pytest.raises(ValueError, match="brontekst"):
        append_verdict(path, _verdict(snippet="Jan Jansen uit Utrecht"))

    assert load_verdicts(path) == []


def test_append_never_rewrites_earlier_lines(tmp_path: Path) -> None:
    path = verdicts_path(tmp_path)
    append_verdict(path, _verdict(note="eerste"))
    first_bytes = path.read_bytes()
    append_verdict(
        path,
        _verdict(verdict="vals_alarm", reviewed_at="2026-08-16T13:00:00+00:00"),
    )

    assert path.read_bytes().startswith(first_bytes)


# --------------------------------------------------------------------- CLI


def test_review_json_lists_only_open_production_items(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    findings_dir = tmp_path / "findings"
    review_dir = tmp_path / "review"
    _write_batch(
        findings_dir,
        "shadow-batch-20260816T100000Z",
        [
            _finding(),
            _finding(kind="redactor_miss", start=1, end=4),
            _finding(canary=True, start=70, end=80),
        ],
    )
    _write_batch(
        findings_dir,
        "shadow-batch-20260815T100000Z",
        [_finding(request_id="req-canary")],
        stream="canary",
    )
    append_verdict(
        verdicts_path(review_dir),
        _verdict(batch_id="shadow-batch-20260816T100000Z"),
    )

    assert (
        main(
            [
                "review",
                "--json",
                "--findings",
                str(findings_dir),
                "--review-dir",
                str(review_dir),
            ]
        )
        == 0
    )

    payload = json.loads(capsys.readouterr().out)
    assert payload == []


def test_review_json_newest_batch_first(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    findings_dir = tmp_path / "findings"
    review_dir = tmp_path / "review"
    _write_batch(
        findings_dir,
        "shadow-batch-20260810T100000Z",
        [_finding(request_id="req-old")],
    )
    _write_batch(
        findings_dir,
        "shadow-batch-20260816T100000Z",
        [_finding(request_id="req-new")],
    )

    assert (
        main(
            [
                "review",
                "--json",
                "--findings",
                str(findings_dir),
                "--review-dir",
                str(review_dir),
            ]
        )
        == 0
    )

    payload = json.loads(capsys.readouterr().out)
    assert [item["request_id"] for item in payload] == ["req-new", "req-old"]


def test_review_loop_writes_a_verdict_without_the_snippet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    findings_dir = tmp_path / "findings"
    review_dir = tmp_path / "review"
    _write_batch(findings_dir, "shadow-batch-20260816T100000Z", [_finding()])
    # Na `l` op een PERSON volgt de herleidbaarheid; `z` = naamdeel. Vroeger
    # stond hier `q`, wat stil `quasi` op een naamlek vastlegde.
    answers = iter(["l", "z", ""])  # Enter op de rolvraag = cliënt
    monkeypatch.setattr("builtins.input", lambda *_a: next(answers))

    assert (
        main(
            [
                "review",
                "--findings",
                str(findings_dir),
                "--review-dir",
                str(review_dir),
                "--reviewer",
                "beoordelaar",
            ]
        )
        == 0
    )

    rows = load_verdicts(verdicts_path(review_dir))
    assert len(rows) == 1
    assert rows[0]["verdict"] == "lek"
    assert rows[0]["herleidbaarheid"] == "zwak"
    assert rows[0]["reviewer"] == "beoordelaar"
    assert "snippet" not in rows[0]
    assert capsys.readouterr().out  # de snippet hoort wél op het scherm


def test_review_s_closes_the_rest_of_the_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    findings_dir = tmp_path / "findings"
    review_dir = tmp_path / "review"
    _write_batch(
        findings_dir,
        "shadow-batch-20260816T100000Z",
        [
            _finding(start=10, end=20),
            _finding(start=40, end=50),
            _finding(request_id="req-2", start=1, end=4),
        ],
    )
    answers = iter(["s", "q"])
    monkeypatch.setattr("builtins.input", lambda *_a: next(answers))

    assert (
        main(
            [
                "review",
                "--findings",
                str(findings_dir),
                "--review-dir",
                str(review_dir),
                "--reviewer",
                "beoordelaar",
            ]
        )
        == 0
    )

    rows = load_verdicts(verdicts_path(review_dir))
    assert len(rows) == 1
    assert rows[0]["verdict"] == "record_schoon"
    assert rows[0]["span"] is None

    leftover = json.loads(_run_json(findings_dir, review_dir))
    assert [item["request_id"] for item in leftover] == ["req-2"]


def _run_json(findings_dir: Path, review_dir: Path, *extra: str) -> str:
    from contextlib import redirect_stdout
    from io import StringIO

    buf = StringIO()
    with redirect_stdout(buf):
        main(
            [
                "review",
                "--json",
                "--findings",
                str(findings_dir),
                "--review-dir",
                str(review_dir),
                *extra,
            ]
        )
    return buf.getvalue()


def _printed_request_ids(out: str) -> list[str]:
    """Request-ids uit de interactieve itemkop, niet uit de menuregel."""
    ids: list[str] = []
    for line in out.splitlines():
        parts = line.split()
        if parts and parts[0][:1].isdigit() and "/" in parts[0]:
            ids.append(parts[2])
    return ids


def test_review_summary_prints_hidden_leaks(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    review_dir = tmp_path / "review"
    append_verdict(
        verdicts_path(review_dir),
        _verdict(predicted_fp_reason="diernaam", verdict="lek"),
    )

    assert (
        main(
            [
                "review",
                "--summary",
                "--findings",
                str(tmp_path / "findings"),
                "--review-dir",
                str(review_dir),
            ]
        )
        == 0
    )

    out = capsys.readouterr().out
    assert "verborgen lek" in out
    assert "1" in out


def test_review_dir_comes_from_its_own_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Eigen map, zodat prune het grootboek niet per ongeluk meeneemt."""
    monkeypatch.setenv("PII_TOKEN", "x")
    monkeypatch.setenv("SHADOWLAB_REVIEW_DIR", str(tmp_path / "review"))

    config = ShadowlabConfig.from_env()

    assert config.review_dir == tmp_path / "review"


def test_redaction_item_spells_out_what_the_keys_mean_there(capsys) -> None:
    """`l = lek` slaat nergens op bij een redactie.

    Dezelfde toetsen dragen bij een redactie de omgekeerde betekenis
    (terecht/onterecht weggehaald). Zonder dat er expliciet bij te zetten
    maakt de reviewer elke keer een vertaalslag, en dat levert vroeg of laat
    een verkeerd label op in een bestand dat bedoeld is als bewijsmateriaal.
    """
    from shadowlab.__main__ import _print_review_item

    item = {
        "batch_id": "b",
        "request_id": "r",
        "type": "PERSON",
        "target": "redaction",
        "recognizer": "SpacyRecognizer",
        "span": [0, 4],
        "snippet": "####rest",
        "layers": ["ner"],
        "score": 0.62,
    }
    _print_review_item(item, 1, 1, None)

    out = capsys.readouterr().out
    assert "terecht geredigeerd" in out
    assert "onterecht (over-redactie)" in out


def test_residual_item_keeps_the_plain_leak_wording(capsys) -> None:
    from shadowlab.__main__ import _print_review_item

    item = {
        "batch_id": "b",
        "request_id": "r",
        "type": "PERSON",
        "target": "residual",
        "span": [0, 4],
        "snippet": "Jan rest",
        "layers": ["presidio"],
        "score": 0.9,
    }
    _print_review_item(item, 1, 1, None)

    out = capsys.readouterr().out
    assert "over-redactie" not in out


def test_precision_splits_types_the_redactor_never_redacts() -> None:
    """LOCATION en DATE_TIME worden gedetecteerd maar bewust niet geredigeerd.

    Een reviewer die daar "lek" antwoordt bedoelt "ja, dat is echt een datum",
    geen gemiste redactie. Ongesplitst tilden die het kopcijfer op
    en leek DATE_TIME een betere laag dan PERSON, terwijl de twee getallen niet
    dezelfde vraag beantwoorden.
    """
    from shadowlab.review import precision_summary

    rows = [
        _verdict(request_id="a", span=[0, 4], type="PERSON", verdict="lek"),
        _verdict(request_id="b", span=[0, 4], type="PERSON", verdict="vals_alarm"),
        _verdict(request_id="c", span=[0, 4], type="DATE_TIME", verdict="lek"),
        _verdict(request_id="d", span=[0, 4], type="LOCATION", verdict="lek"),
    ]

    summary = precision_summary(rows)

    assert summary["in_scope"] == {"lek": 1, "vals_alarm": 1, "precision": 0.5}
    assert summary["out_of_scope"]["lek"] == 2
    assert summary["out_of_scope"]["precision"] == 1.0


def test_category_by_number_maps_the_menu_choice() -> None:
    """`v 12` moet dezelfde categorie opleveren als `c` gevolgd door 12."""
    from shadowlab.__main__ import _category_by_number
    from shadowlab.review import FP_CATEGORIES

    assert _category_by_number("12") == FP_CATEGORIES[11]
    assert _category_by_number("1") == FP_CATEGORIES[0]


def test_category_by_number_rejects_nonsense() -> None:
    """Liever geen categorie dan de verkeerde in een permanent grootboek."""
    from shadowlab.__main__ import _category_by_number

    assert _category_by_number("0") is None
    assert _category_by_number("99") is None
    assert _category_by_number("twaalf") is None


def test_the_one_rule_that_hid_a_leak_is_kept_out_of_the_filter() -> None:
    """Gemeten, niet aangenomen.

    Het enige echte lek dat het ruisfilter in de eerste reviewronde verborg,
    kwam van ``familie-/relatiewoord``. De andere categorieën
    verborgen er nul. Aanscherpen op één waarneming is gokken; hem uit de
    filterset houden is dat niet.
    """
    from shadowlab.review import FP_CATEGORIES, safe_filter_categories

    veilig = safe_filter_categories()

    assert "familie-/relatiewoord" not in veilig
    assert "ziektenaam/afkorting" in veilig
    assert len(veilig) == len(FP_CATEGORIES) - 1


# ----------------------------------------------------------- leesvolgorde


def test_sort_review_queue_drops_nothing() -> None:
    """Sleutels zijn sorteersleutels, geen filters (§5).

    Wat onderaan staat — een voorspelde ruisreden, een kleine-letter-einde,
    een onleesbare span — blijft in de wachtrij. De lijst vóór en ná is
    dezelfde verzameling objecten, en de invoer zelf wordt niet herschikt.
    """
    items = [
        _queue_item("naam", "Anne de Vries"),
        _queue_item("ruis", "paracetamol", reason="medicijn/supplement"),
        _queue_item("klein", "gewone woorden"),
        _queue_item("reden-en-hoofdletter", "Emma", reason="diernaam"),
        _queue_item("onleesbaar", "Vries", span=[0, 999]),
    ]
    before = _ids(items)
    identities = [id(item) for item in items]

    result = sort_review_queue(items)

    assert _ids(items) == before
    assert len(result) == len(items)
    assert sorted(id(item) for item in result) == sorted(identities)


def test_sort_review_queue_keeps_equal_keys_in_input_order() -> None:
    """Binnen een groep blijft de bestaande volgorde staan.

    De CLI levert nieuwste batch eerst; ``sorted`` met een key is stabiel,
    dus die volgorde overleeft. Een hogere detectorscore mag twee gelijke
    sleutels niet omgooien — die ordening deed het in de meting
    slechter dan schudden.
    """
    low = _queue_item("eerst", "Emma", score=0.1)
    high = _queue_item("tweede", "Emma", score=0.99)
    mid = _queue_item("derde", "Emma", score=0.5)

    assert _ids(sort_review_queue([low, high, mid])) == ["eerst", "tweede", "derde"]
    assert _ids(sort_review_queue([mid, high, low])) == ["derde", "tweede", "eerst"]


def test_lowercase_ending_is_judged_on_the_detected_text() -> None:
    """Regel 2 kijkt naar het laatste woord van de kandidaat, niet van de snippet.

    De snippet is een venster met context; die eindigt bijna nooit op de
    vondst. "Anne de Vries" eindigt op "Vries", ook met een komma erachter,
    en een tussenvoegsel telt alleen mee als het zélf het laatste woord is
    ("Anne de" eindigt op "de"). "Jean-pierre" eindigt op een
    kleine-letterwoord: het koppelteken breekt de run, net als ``X-x`` in de
    vorm-signatuur van de meting. Een cijferreeks begint niet met een
    hoofdletter en zakt mee. Een lege span en een span die buiten de snippet
    valt hebben geen leesbaar laatste woord; die promoveren we niet, ook
    niet als de snippet toevallig op "Vries" eindigt.
    """
    emma = _queue_item("emma", "Emma")
    emma_klein = _queue_item("emma-klein", "emma")
    # Snippet eindigt op VRIES, maar de span wijst naar "emma".
    valstrik = _queue_item(
        "valstrik",
        "emma",
        snippet="xxxxxxxxxxemma VRIES",
        span=[10, 14],
    )
    anne = _queue_item("anne", "Anne de Vries")
    komma = _queue_item("komma", "Anne de Vries,")
    alleen_de = _queue_item("alleen-de", "Anne de")
    koppel = _queue_item("koppel", "Jean-Pierre")
    koppel_klein = _queue_item("koppel-klein", "Jean-pierre")
    cijfers = _queue_item("cijfers", "0612345678")
    hoofdletters = _queue_item("hoofdletters", "EMMA")
    trema = _queue_item("trema", "Zoë Müller")
    naief = _queue_item("naief", "naïef")
    # Span van lengte nul: _hit_of leest "" en niet het "Vries" ernaast.
    leeg = _queue_item("leeg", "Vries", span=[10, 10])
    # Slice valt buiten de snippet. _hit_of zou het hele venster teruggeven;
    # dat eindigt hier op Vries, en dáár mag regel 2 niet op sorteren.
    onleesbaar = _queue_item(
        "onleesbaar",
        "Vries",
        snippet="xxxxxxxxxxVries",
        span=[0, 500],
    )

    assert _ids(sort_review_queue([valstrik, emma_klein, emma])) == [
        "emma",
        "valstrik",
        "emma-klein",
    ]
    assert _ids(sort_review_queue([alleen_de, komma, anne])) == [
        "komma",
        "anne",
        "alleen-de",
    ]
    assert _ids(sort_review_queue([koppel_klein, koppel])) == ["koppel", "koppel-klein"]
    assert _ids(sort_review_queue([cijfers, emma])) == ["emma", "cijfers"]
    assert _ids(sort_review_queue([emma_klein, hoofdletters])) == [
        "hoofdletters",
        "emma-klein",
    ]
    assert _ids(sort_review_queue([naief, trema])) == ["trema", "naief"]
    assert _ids(sort_review_queue([onleesbaar, leeg, emma])) == [
        "emma",
        "onleesbaar",
        "leeg",
    ]


def test_rule_1_outranks_rule_2_when_they_disagree() -> None:
    """Geen voorspelde reden gaat vóór een hoofdletter-einde mét reden.

    Samen brachten de regels het leeswerk terug tot ruwweg een kwart. De som in het
    kenmerkenscript legt de twee middengevallen op één hoop; de wachtrij
    gebruikt een tupel, zodat regel 1 bij een conflict wint. Een hoge
    detectorscore op het verliezende item verandert dat niet.
    """
    beide = _queue_item("beide", "Anne de Vries", reason=None, score=0.01)
    geen_reden = _queue_item("geen-reden", "gewone woorden", reason=None, score=0.2)
    wel_reden = _queue_item("wel-reden", "Emma", reason="diernaam", score=0.99)
    geen_van_beide = _queue_item(
        "geen-van-beide", "gewone woorden", reason="diernaam", score=0.99
    )

    assert _ids(
        sort_review_queue([geen_van_beide, wel_reden, geen_reden, beide])
    ) == ["beide", "geen-reden", "wel-reden", "geen-van-beide"]


def test_review_json_applies_the_reading_order_across_batches(
    tmp_path: Path,
) -> None:
    """``--json`` loopt door ``main`` en ziet dezelfde sleutel als de lus.

    De oudere batch draagt de hoofdletter zonder reden en komt vóór de
    nieuwere kleine-letterkandidaat: de sleutel wint van "nieuwste batch
    eerst". Twee hoofdletter-einden zonder reden houden wél de batchvolgorde,
    want hun sleutel is gelijk. "gewone woorden" (geen reden, kleine letters)
    komt vóór "UMC" (wel een reden, hoofdletters): regel 1 weegt zwaarder.

    ``test_review_json_newest_batch_first`` blijft zoals hij is. Die twee
    items hebben dezelfde sleutel, en stabiel sorteren laat nieuwste-batch-
    eerst dus staan.
    """
    findings_dir = tmp_path / "findings"
    review_dir = tmp_path / "review"
    _write_batch(
        findings_dir,
        "shadow-batch-20260810T100000Z",
        [_hit_finding("req-oud-anne", "Anne de Vries")],
    )
    _write_batch(
        findings_dir,
        "shadow-batch-20260816T100000Z",
        [
            _hit_finding("req-nieuw-emma", "Emma"),
            _hit_finding("req-nieuw-klein", "gewone woorden"),
            _hit_finding("req-nieuw-umc", "UMC"),
            _hit_finding("req-nieuw-moeder", "mijn moeder"),
        ],
    )

    payload = json.loads(_run_json(findings_dir, review_dir))

    assert [item["request_id"] for item in payload] == [
        "req-nieuw-emma",
        "req-oud-anne",
        "req-nieuw-klein",
        "req-nieuw-umc",
        "req-nieuw-moeder",
    ]
    assert payload[3]["predicted_fp_reason"] == "organisatie, geen persoon"
    assert payload[4]["predicted_fp_reason"] == "familie-/relatiewoord"
    assert payload[0]["predicted_fp_reason"] is None
    assert payload[2]["predicted_fp_reason"] is None


def test_review_interactive_loop_uses_the_json_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """De lus en ``--json`` delen één lijst, ná de sortering.

    Anders zou de reviewer een andere volgorde zien dan het script dat de
    wachtrij dumpt. De kop noemt de sleutel; "nieuwste batch eerst" is alleen
    nog de gelijke-sleutel-regel en mag niet als de hele ordening blijven staan.
    """
    findings_dir = tmp_path / "findings"
    review_dir = tmp_path / "review"
    _write_batch(
        findings_dir,
        "shadow-batch-20260816T100000Z",
        [
            _hit_finding("req-klein", "gewone woorden"),
            _hit_finding("req-anne", "Anne de Vries"),
        ],
    )
    expected = [
        item["request_id"] for item in json.loads(_run_json(findings_dir, review_dir))
    ]
    # Sinds de geleide flow vraagt de tool na een "v" (vals alarm) eerst een
    # categorie (Enter = geen) en dan de herleidbaarheid (Enter = suggestie).
    # Twee items → tweemaal die reeks. De test bewaakt de volgorde, niet de
    # stappen; de lege invoer neemt de standaard.
    answers = iter(["v", "", "", "v", "", ""])
    monkeypatch.setattr("builtins.input", lambda *_a: next(answers))

    assert (
        main(
            [
                "review",
                "--findings",
                str(findings_dir),
                "--review-dir",
                str(review_dir),
                "--reviewer",
                "beoordelaar",
            ]
        )
        == 0
    )

    out = capsys.readouterr().out
    assert _printed_request_ids(out) == expected == ["req-anne", "req-klein"]
    assert "eerst zonder voorspelde ruisreden" in out


def test_review_filter_still_hides_safe_categories_only(tmp_path: Path) -> None:
    """``--filter`` blijft verbergen; de sleutel haalt niets extra weg.

    "paracetamol" is een veilige voorspelling en verdwijnt. "mijn moeder" is
    de ene categorie die ooit een lek verborg en blijft, ook al eindigt hij
    op een kleine-letterwoord en staat hij daardoor onderaan. Zonder filter
    staan alle drie er nog, in leesvolgorde.
    """
    findings_dir = tmp_path / "findings"
    review_dir = tmp_path / "review"
    _write_batch(
        findings_dir,
        "shadow-batch-20260816T100000Z",
        [
            _hit_finding("req-pil", "paracetamol"),
            _hit_finding("req-moeder", "mijn moeder"),
            _hit_finding("req-anne", "Anne de Vries"),
        ],
    )

    plain = json.loads(_run_json(findings_dir, review_dir))
    filtered = json.loads(_run_json(findings_dir, review_dir, "--filter"))

    assert [item["request_id"] for item in plain] == [
        "req-anne",
        "req-pil",
        "req-moeder",
    ]
    assert [item["request_id"] for item in filtered] == ["req-anne", "req-moeder"]


def test_een_redactie_houdt_zijn_plek_in_de_leesvolgorde() -> None:
    """De sorteersleutel is op residuals gemeten en verschuift alleen die.

    ``_predict_fp`` geeft een redaction-item per definitie nooit een
    voorspelde reden ("artefact van de vorm"). Zonder uitzondering zou regel 1
    daardoor élke redactie boven élk residual mét reden zetten — een
    herschikking die nergens gemeten is, en die de over-redactievraag
    stilletjes naar voren haalt. De redactie blijft dus staan waar hij stond;
    de residuals eromheen worden onderling geordend.
    """
    redactie = {
        "target": "redaction", "snippet": "weggehaalde naam", "span": [0, 4],
        "predicted_fp_reason": None, "request_id": "req-redactie",
    }
    met_reden = {
        "target": "residual", "snippet": "Emma", "span": [0, 4],
        "predicted_fp_reason": "diernaam", "request_id": "req-reden",
    }
    zonder_reden = {
        "target": "residual", "snippet": "Vries", "span": [0, 5],
        "predicted_fp_reason": None, "request_id": "req-schoon",
    }

    volgorde = sort_review_queue([met_reden, redactie, zonder_reden])

    assert [i["request_id"] for i in volgorde] == ["req-schoon", "req-redactie", "req-reden"]
    assert volgorde[1] is redactie, "de redactie is van plek 2 verschoven"


def test_sorteren_verliest_geen_enkel_item_ook_niet_met_redacties() -> None:
    items = [
        {"target": "redaction", "snippet": "x", "span": [0, 1], "predicted_fp_reason": None},
        {"target": "residual", "snippet": "emma", "span": [0, 4], "predicted_fp_reason": "diernaam"},
        {"target": "residual", "snippet": "Vries", "span": [0, 5], "predicted_fp_reason": None},
        {"target": "residual", "snippet": "", "span": None, "predicted_fp_reason": None},
    ]

    volgorde = sort_review_queue(items)

    assert len(volgorde) == len(items)
    assert {id(i) for i in volgorde} == {id(i) for i in items}
