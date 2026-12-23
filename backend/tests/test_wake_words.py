import json
from pathlib import Path

import pytest

from nero_backend.wake_words import after_wake

CASES = json.loads((Path(__file__).resolve().parents[2] / "tests" / "wakeWordCases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("transcript, expected", CASES, ids=[phrase for phrase, _ in CASES])
def test_direct_address(transcript, expected):
    assert after_wake(transcript) == expected
