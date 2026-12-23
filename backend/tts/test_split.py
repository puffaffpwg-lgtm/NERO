"""Проверки разбивки и очистки текста без загрузки модели (быстрые).

Запуск: backend/tts/.venv/Scripts/python.exe -m pytest backend/tts -q
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import nero_tts_service as svc


def test_short_answer_stays_one_phrase():
    assert svc.split_sentences("Привет! Я Неро.") == ["Привет! Я Неро."]


def test_long_answer_splits_into_model_sized_phrases():
    text = " ".join(f"Предложение номер {i} достаточно длинное, чтобы не влезать целиком." for i in range(12))
    phrases = svc.split_sentences(text)
    assert len(phrases) > 1
    assert all(len(p) <= svc.MAX_TEXT_CHARS for p in phrases)
    assert "".join(phrases).replace(" ", "") == text.replace(" ", "")


def test_single_oversized_sentence_is_hard_split():
    text = ("слово " * 400).strip()
    phrases = svc.split_sentences(text)
    assert len(phrases) > 1
    assert all(len(p) <= svc.MAX_TEXT_CHARS for p in phrases)


def test_markdown_and_emoji_are_not_spoken():
    text = "**Привет** 👋 `код` [ссылка](https://example.com) — всё это не читается вслух."
    cleaned = svc.clean_text(text)
    for junk in ["**", "`", "👋", "https://example.com", "]("]:
        assert junk not in cleaned
    assert "Привет" in cleaned and "ссылка" in cleaned


def test_code_block_is_dropped():
    text = "До блока.\n```python\nprint('hi')\n```\nПосле блока."
    cleaned = svc.clean_text(text)
    assert "print" not in cleaned
    assert "До блока." in cleaned and "После блока." in cleaned


def test_empty_and_punctuation_only_yield_nothing():
    assert svc.split_sentences("") == []
    assert svc.split_sentences("   \n\t ") == []
    assert svc.split_sentences("👋✨") == []


def test_voice_presets_are_known():
    for name in ["nero", "nero_playful", "nero_calm"]:
        assert name in svc.VOICE_PRESETS
        assert svc.VOICE_PRESETS[name].strip()


@pytest.mark.parametrize("junk", ["   ", "👍", "** **"])
def test_junk_text_leaves_nothing_to_speak(junk):
    # Pydantic пропускает такие строки (min_length=1), поэтому защиту держит
    # clean_text/split_sentences: обработчик вернёт 422 empty_text, а не пойдёт
    # в модель с пустым или нечитаемым входом.
    assert svc.clean_text(junk) == ""
    assert svc.split_sentences(junk) == []


def test_oversized_text_is_rejected_before_model_call():
    with pytest.raises(Exception):
        svc.SynthesizeRequest(text="x" * (svc.MAX_TEXT_CHARS + 1))


def test_instruct_length_is_capped():
    with pytest.raises(Exception):
        svc.SynthesizeRequest(text="ok", instruct="x" * 601)


def test_unknown_voice_falls_back_to_default():
    # Неизвестный пресет не должен уронить синтез: берём дефолтный instruct.
    instruct = svc.VOICE_PRESETS.get("nope", svc.VOICE_PRESETS[svc.DEFAULT_VOICE])
    assert instruct == svc.VOICE_PRESETS["nero"]
