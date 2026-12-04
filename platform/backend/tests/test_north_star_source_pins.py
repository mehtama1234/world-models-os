import hashlib
import importlib.util
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
VERIFIER_PATH = REPOSITORY_ROOT / "vision" / "verify_north_star_sources.py"
SPEC = importlib.util.spec_from_file_location("north_star_source_pins", VERIFIER_PATH)
assert SPEC and SPEC.loader
VERIFIER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFIER)


def _review_with_pin(tmp_path, relative_path, digest):
    review = tmp_path / "review.md"
    review.write_text(
        "# Review\n\n| Source | SHA-256 | Inspection scope |\n|---|---|---|\n"
        f"| `{relative_path}` | `{digest}` | `complete_source_read` |\n",
        encoding="utf-8",
    )
    return review


def test_local_source_pin_matches_current_bytes(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "source.md"
    source.write_bytes(b"reviewed source\n")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    review = _review_with_pin(tmp_path, "source.md", digest)

    assert VERIFIER.source_pin_violations(review, root) == []


def test_local_source_pin_reports_stale_digest(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "source.md").write_bytes(b"changed source\n")
    review = _review_with_pin(tmp_path, "source.md", "0" * 64)

    violations = VERIFIER.source_pin_violations(review, root)

    assert len(violations) == 1
    assert "stale SHA-256 for source.md" in violations[0]


def test_local_source_pin_rejects_repository_escape(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    review = _review_with_pin(tmp_path, "../outside.md", "0" * 64)

    violations = VERIFIER.source_pin_violations(review, root)

    assert len(violations) == 1
    assert "malformed or unsafe" in violations[0]


def test_local_source_pin_rejects_missing_file(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    review = _review_with_pin(tmp_path, "missing.md", "0" * 64)

    violations = VERIFIER.source_pin_violations(review, root)

    assert len(violations) == 1
    assert "does not exist" in violations[0]
