import json
import re
from pathlib import Path

from panel_control_server.core import passphrase

ROOT = Path(__file__).parent.parent
WORDS = (ROOT / "panel_control_server/core/wordlist.txt").read_text().split()


def test_wordlist():
    assert len(WORDS) == 674
    assert all(re.fullmatch("[a-z]{3,7}", w) for w in WORDS)
    assert len(set(WORDS)) == 674
    assert len({w[:3] for w in WORDS}) == 674


def test_generate():
    p = passphrase.generate()
    parts = p.split("-")
    assert len(parts) == 4 and all(x in WORDS for x in parts)


def test_normalize_vectors():
    vectors = json.loads((ROOT / "contract/fixtures/passphrase-normalization.json").read_text())
    for v in vectors:
        assert passphrase.normalize(v["input"]) == v["normalized"]


def test_matches():
    stored = "maple-orbit-tiger-quilt"
    assert passphrase.matches(stored, " MAPLE orbit-Tiger quilt\n")
    assert not passphrase.matches(stored, "maple-orbit-tiger")
    stored = "maple-orbit-tiger-quilt-ember"  # 5-word passphrases from before contract v1.2.0 keep working
    assert passphrase.matches(stored, " MAPLE orbit-Tiger quilt ember\n")
    assert not passphrase.matches(stored, "maple-orbit-tiger-quilt")
    assert not passphrase.matches(stored, "")


def test_matches_hardening():
    stored = "maple-orbit-tiger-quilt-ember"
    assert not passphrase.matches(stored, "maple\udcffx")  # lone surrogate from a raw 0xFF byte
    assert not passphrase.matches("", "")
    assert not passphrase.matches(stored, None)
    assert not passphrase.matches(stored, "maple\u00a0orbit\u2003tiger quilt ember")  # only [ \t\r\n-]
