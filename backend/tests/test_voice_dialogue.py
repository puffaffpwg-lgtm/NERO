from nero_backend.voice_dialogue import DialogueSettings, VoiceDialogue, farewell, followup


def test_window_follows_playback_and_stays_with_speaker_server_and_channel():
    settings = DialogueSettings(enabled=True)
    session = VoiceDialogue()
    owner = (1, 100, 200)
    ticket = session.begin(owner)
    assert not session.available(owner, 50, settings)
    session.complete(ticket, 100, settings, {"user": "первый", "assistant": "ответ"})
    assert not session.available(owner, 99.9, settings)
    assert session.available(owner, 114.9, settings)
    assert not session.available(owner, 115, settings)
    for other in ((2, 100, 200), (1, 101, 200), (1, 100, 201)):
        assert not session.available(other, 110, settings)
    assert session.available((2, 100, 200), 110, DialogueSettings(enabled=True, speaker_only=False))
    assert not session.available((2, 100, 201), 110, DialogueSettings(enabled=True, speaker_only=False))
    next_ticket = session.begin(owner)
    session.complete(ticket, 130, settings)
    assert not session.available(owner, 130, settings)
    session.complete(next_ticket, 133, settings)
    assert session.available(owner, 147, settings)
    session.close()
    session.complete(next_ticket, 140, settings)
    assert not session.available(owner, 141, settings)
    assert session.context is None


def test_directed_followups_farewells_and_settings():
    assert followup("А дальше?") and followup("Да, расскажи ещё")
    assert not followup("А Саша, что думаешь?") and not followup("Ребята, пора уходить")
    assert farewell("Всё, спасибо!") and farewell("Закончили") and farewell("пока")
    assert not farewell("Пока что продолжай")
    assert DialogueSettings.parse("1,15,1,0") == DialogueSettings(enabled=True)
    assert DialogueSettings.parse("1,99,1,0") is None
