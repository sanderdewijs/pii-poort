"""Runner: manifest integrity, request_id join, dry-run, auth, failure modes."""

from __future__ import annotations

import json
import random
from pathlib import Path

import httpx
import pytest

from shadowlab.canary.runner import MANIFEST_VERSION, CanaryRunner
from shadowlab.config import ShadowlabConfig


@pytest.fixture
def config(tmp_path: Path) -> ShadowlabConfig:
    return ShadowlabConfig(
        endpoint="http://testserver",
        token="test-token-123",
        vault_id="shadowlab-test",
        source="shadowlab-canary",
        manifest_dir=tmp_path / "manifests",
        export_dir=tmp_path / "export",
        inbox_dir=tmp_path / "inbox",
        findings_dir=tmp_path / "findings",
        report_dir=tmp_path / "reports",
        fixtures_dir=tmp_path / "fixtures",
        review_dir=tmp_path / "review",
    )


def make_client(handler) -> httpx.Client:
    return httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url="http://testserver",
        headers={"X-PII-Token": "test-token-123"},
    )


def read_manifest(manifest_dir: Path) -> list[dict]:
    files = list(manifest_dir.glob("canary-manifest-*.jsonl"))
    assert len(files) == 1
    return [json.loads(line) for line in files[0].read_text().splitlines()]


class TestRun:
    def test_manifest_joins_on_request_id(self, config: ShadowlabConfig) -> None:
        seen_requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_requests.append(request)
            return httpx.Response(
                200,
                json={
                    "redacted_text": "…",
                    "spans": [],
                    "vault_id": "shadowlab-test",
                    "request_id": f"req_{len(seen_requests):04d}",
                },
            )

        runner = CanaryRunner(config, client=make_client(handler), rng=random.Random(1))
        entries = runner.run(5)

        assert len(seen_requests) == 5
        manifest = read_manifest(config.manifest_dir)
        assert [e["request_id"] for e in manifest] == [f"req_{i:04d}" for i in range(1, 6)]
        assert entries == manifest

        for entry in manifest:
            assert entry["manifest_version"] == MANIFEST_VERSION
            assert entry["vault_id"] == "shadowlab-test"
            assert entry["difficulty"] in {"plain", "embedded", "mangled", "rommel"}
            assert entry["injections"], "every canary must inject at least one value"
            for inj in entry["injections"]:
                # ``role`` kwam erbij in v4 en is additief: buiten de rommel-
                # groep staat er ``None``. De sleutelverzameling staat hier hard
                # omdat de analyse op deze vorm joint.
                # De veldenset staat hier vast omdat de analyse erop joint en
                # een stil weggevallen veld daar een lege meting oplevert.
                # ``expect``/``expect_rest`` kwamen er in v5 bij: niet elke
                # injectie hoort meer wég te gaan (datum-operator-ontwerp.md
                # §5). Manifesten van vóór v5 dragen ze niet en gelden als
                # "weg", het oude gedrag.
                assert set(inj) == {
                    "type", "canonical", "surface", "start", "role",
                    "expect", "expect_rest",
                }

    def test_sends_text_vault_and_source(self, config: ShadowlabConfig) -> None:
        bodies: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.headers["X-PII-Token"] == "test-token-123"
            assert request.url.path == "/v1/pseudonymize"
            bodies.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={"redacted_text": "", "spans": [], "vault_id": "v", "request_id": "req_x"},
            )

        CanaryRunner(config, client=make_client(handler), rng=random.Random(2)).run(3)

        for body in bodies:
            assert body["vault_id"] == "shadowlab-test"
            assert body["context"] == {"source": "shadowlab-canary"}
            assert body["text"]

    def test_surfaces_literally_in_sent_text(self, config: ShadowlabConfig) -> None:
        """The manifest surface must appear in what the service received —
        that string is what leak matching searches for later."""
        bodies: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            bodies.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={"redacted_text": "", "spans": [], "vault_id": "v", "request_id": "req_x"},
            )

        runner = CanaryRunner(config, client=make_client(handler), rng=random.Random(3))
        entries = runner.run(20)

        for body, entry in zip(bodies, entries, strict=True):
            for inj in entry["injections"]:
                start, surface = inj["start"], inj["surface"]
                assert body["text"][start : start + len(surface)] == surface

    def test_dry_run_never_calls_service(self, config: ShadowlabConfig) -> None:
        def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
            raise AssertionError("dry-run must not touch the service")

        runner = CanaryRunner(config, client=make_client(handler), rng=random.Random(4))
        entries = runner.run(4, dry_run=True)

        manifest = read_manifest(config.manifest_dir)
        assert len(manifest) == 4
        assert all(e["request_id"] is None for e in manifest)
        assert entries == manifest

    def test_service_error_raises(self, config: ShadowlabConfig) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"detail": "Invalid or missing X-PII-Token."})

        runner = CanaryRunner(config, client=make_client(handler), rng=random.Random(5))
        with pytest.raises(RuntimeError, match="401"):
            runner.run(1)

    def test_manifest_appends_across_runs(self, config: ShadowlabConfig) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"redacted_text": "", "spans": [], "vault_id": "v", "request_id": "req_x"},
            )

        runner = CanaryRunner(config, client=make_client(handler), rng=random.Random(6))
        runner.run(2)
        runner.run(3)
        assert len(read_manifest(config.manifest_dir)) == 5


def test_manifest_carries_the_template_set_generation(config) -> None:
    """Een recallbreuk door een gewijzigde sjabloonset moet herkenbaar zijn.

    De runner kiest met ``rng.choice(TEMPLATES)``, dus zodra die lijst groeit
    levert dezelfde seed andere teksten én andere waarden. Zonder dit veld is
    de resulterende knik in de trendlijn niet te onderscheiden van een
    regressie in de redactor.
    """
    import json

    from shadowlab.canary.runner import CanaryRunner
    from shadowlab.canary.templates import TEMPLATE_SET_VERSION

    runner = CanaryRunner(config, rng=random.Random(1))
    runner.run(2, dry_run=True)

    manifest = next(config.manifest_dir.glob("canary-manifest-*.jsonl"))
    entries = [json.loads(line) for line in manifest.read_text().splitlines() if line.strip()]

    assert entries
    assert all(e["template_set"] == TEMPLATE_SET_VERSION for e in entries)
