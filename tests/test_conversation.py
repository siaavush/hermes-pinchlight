import asyncio

import pytest

from helpers import PNG, NewerBackend, Rig, read, until
from pinchlight import conversation


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


async def test_streams_text_and_speaks_each_sentence_once(rig):
    await rig.talk.ask("weather?")
    rig.talk.on_delta("t1", "It is sunny. ")
    assert rig.said() == ["It is sunny."]
    rig.talk.on_delta("t1", "Take a hat")
    rig.talk.on_final("It is sunny. Take a hat")
    await rig.talk.on_finished(rig.gateway.asked[0].id, "success")
    assert rig.said() == ["It is sunny.", "Take a hat"]
    final = rig.socket.of("final")[0]
    assert final["text"] == "It is sunny. Take a hat" and final["audio"] is None
    assert [m["start"] for m in rig.socket.of("speak")] == [0, 13]
    assert not rig.talk.busy


async def test_answer_that_never_streamed_is_spoken_whole(rig):
    await rig.talk.ask("hi")
    rig.talk.on_final("One. Two.")
    await rig.talk.on_finished(rig.gateway.asked[0].id, "success")
    assert rig.said() == ["One.", "Two."]


async def test_later_sentences_are_spoken_together(rig):
    await rig.talk.ask("hi")
    rig.talk.on_delta("t1", "One. Two. Three. ")
    assert rig.said() == ["One."]
    rig.talk.on_final("One. Two. Three. Four.")
    rig.talk.on_delta("t1", "Four.")
    await rig.talk.on_finished(rig.gateway.asked[0].id, "success")
    assert rig.said() == ["One.", "Two. Three. Four."]
    alone, together = rig.socket.of("speak")
    assert (alone["start"], "parts" in alone) == (0, False)
    assert (together["start"], together["parts"]) == (5, [0, 5, 12])


async def test_each_clip_knows_what_was_said_before(tmp_path):
    rig = Rig(tmp_path, NewerBackend(tmp_path))
    await rig.talk.ask("hi")
    await rig.answer("One. Two. Three.")
    for clip in rig.socket.of("speak"):
        await read(await rig.speech.audio(clip["audio"]))
    assert rig.backend.spoken == ["One.", "Two. Three."] and rig.backend.hints == [None, "One."]


async def test_a_waiting_sentence_is_spoken_when_the_answer_pauses(rig, monkeypatch):
    monkeypatch.setattr("pinchlight.conversation.GROUP_SECONDS", 0.03)
    await rig.talk.ask("hi")
    rig.talk.on_delta("t1", "One. Two. ")
    await until(lambda: rig.said() == ["One.", "Two."])
    rig.talk.on_delta("t1", "Three. ")
    await rig.talk.stop()
    await asyncio.sleep(0.06)
    assert rig.said() == ["One.", "Two."]


async def test_the_first_sentence_after_a_tool_is_spoken_at_once(rig):
    await rig.talk.ask("mail?")
    rig.talk.on_delta("t1", "Let me check. ")
    rig.talk.on_tool_started("t1", "terminal", "notmuch")
    rig.talk.on_delta("t1", "No mail. ")
    assert rig.said() == ["Let me check.", "No mail."]


async def test_late_text_is_waited_for_and_not_repeated(rig):
    await rig.talk.ask("hi")
    rig.talk.on_delta("t1", "One. Tw")
    rig.talk.on_final("One. Two.")
    finishing = asyncio.create_task(rig.talk.on_finished(rig.gateway.asked[0].id, "success"))
    await asyncio.sleep(0.03)
    rig.talk.on_delta("t1", "o.")
    await finishing
    rig.talk.on_delta("t1", "late")
    assert rig.said() == ["One.", "Two."]
    assert "".join(m["text"] for m in rig.socket.of("delta")) == "One. Two."


async def test_note_before_a_tool_is_spoken_and_progress_shown(rig):
    await rig.talk.ask("mail?")
    rig.talk.on_delta("t1", "Let me check")
    rig.talk.on_tool_started("t1", "terminal", "notmuch search")
    assert rig.said() == ["Let me check"]
    assert rig.socket.of("status")[-1]["label"] == "Checking email"
    rig.talk.on_tool_finished("t1")
    await rig.answer("No mail.")
    assert rig.said() == ["Let me check", "No mail."]


async def test_new_question_stops_the_running_one(rig):
    await rig.talk.ask("first")
    rig.talk.on_delta("t1", "Partial")
    await rig.talk.ask("second")
    assert rig.gateway.commands == ["/stop"]
    rig.talk.on_delta("t1", "ghost")
    await rig.answer("Done.", turn="t2")
    assert rig.socket.of("final")[-1]["text"] == "Done."
    assert "ghost" not in [m["text"] for m in rig.socket.of("delta")]
    turns = rig.talk.hello(history=True)["turns"]
    assert [t["answer"] for t in turns] == ["Partial", "Done."]


async def test_latest_of_several_quick_questions_wins(rig):
    rig.gateway.confirm_stop = False
    await rig.talk.ask("first")
    second = asyncio.create_task(rig.talk.ask("second"))
    await until(lambda: rig.gateway.commands == ["/stop"])
    third = asyncio.create_task(rig.talk.ask("third"))
    await asyncio.sleep(0.02)
    await rig.talk.on_finished(rig.gateway.asked[0].id, "cancelled")
    await asyncio.gather(second, third)
    assert [q.text for q in rig.gateway.asked] == ["first", "third"]


async def test_stop_gives_up_waiting(rig, monkeypatch):
    monkeypatch.setattr(conversation, "STOP_SECONDS", 0.02)
    rig.gateway.confirm_stop = False
    await rig.talk.ask("first")
    await rig.talk.handle({"type": "stop"})
    assert rig.socket.of("status")[-1]["phase"] == "idle" and not rig.talk.busy


async def test_reset_and_repeat(rig):
    await rig.talk.ask("hi")
    await rig.answer("Hello. Again.")
    await rig.talk.ask("read it again")
    assert rig.socket.of("final")[-1]["repeat"] is True
    assert len(rig.gateway.asked) == 1
    before = rig.talk.session
    await rig.talk.ask("new conversation")
    assert rig.talk.session != before
    assert rig.socket.of("reset")[-1]["session"] == rig.talk.session
    await rig.talk.ask("read it again")
    assert len(rig.gateway.asked) == 2


async def test_idle_reset_survives_a_restart(tmp_path):
    first = Rig(tmp_path)
    await first.talk.ask("hi")
    await first.answer("Hello.")
    again = Rig(tmp_path)
    assert again.talk.session == first.talk.session and not again.talk.idle
    again.now = first.now + 1801
    assert again.talk.hello(history=True)["turns"] == []
    await again.talk.ask("hi")
    assert again.talk.session != first.talk.session
    assert again.socket.of("session")[0]["session"] == again.talk.session


async def test_photos(rig):
    await rig.talk.ask("", [PNG])
    assert rig.gateway.asked[0].photos and rig.gateway.asked[0].text == "What is in this photo?"
    await rig.talk.ask("look", ["https://x.y/a.png"])
    assert rig.socket.of("error") and len(rig.gateway.asked) == 1


async def test_approval_choices(rig):
    await rig.talk.ask("delete it")
    for choice in ("once", "session", "always", "deny", "anything else"):
        await rig.talk.handle({"type": "approval", "choice": choice})
    assert rig.gateway.commands == ["/approve", "/approve session", "/approve always", "/deny", "/deny"]


async def test_approval_without_a_running_turn_is_ignored(rig):
    await rig.talk.handle({"type": "approval", "choice": "once"})
    assert rig.gateway.commands == []


async def test_question_from_hermes_is_answered_in_the_same_turn(rig):
    await rig.talk.ask("book it")
    first = rig.gateway.asked[0]
    rig.talk.on_question("Which day?")
    assert not rig.talk.busy and rig.said() == ["Which day?"]
    await rig.talk.handle({"type": "stop"})
    await rig.talk.ask("Friday")
    assert rig.gateway.commands == []
    second = rig.gateway.asked[1]
    assert second.text == "Friday" and second.session == first.session and second.id != first.id
    rig.talk.on_final("Booked.")
    await rig.talk.on_finished(first.id, "success")
    assert rig.socket.of("final")[-1]["text"] == "Booked."
    assert [t["question"] for t in rig.talk.hello(history=True)["turns"]] == ["book it", "Friday"]


async def test_failures(rig):
    await rig.talk.ask("hi")
    await rig.talk.on_finished(rig.gateway.asked[0].id, "failure")
    assert rig.socket.of("error")[-1]["message"] == "Hermes could not finish."

    async def broken(*args):
        raise RuntimeError("down")

    rig.gateway.ask = broken
    await rig.talk.ask("hi")
    assert rig.socket.of("error")[-1]["message"] == "Hermes is unavailable." and not rig.talk.busy


async def test_slow_turn_says_what_it_is_doing_once(tmp_path):
    rig = Rig(tmp_path, cue_seconds=0.03)
    await rig.talk.ask("mail?")
    rig.talk.on_tool_started("t1", "terminal", "notmuch")
    await asyncio.sleep(0.08)
    rig.talk.on_tool_started("t1", "web_search", "")
    cues = rig.socket.of("speak")
    assert len(cues) == 1
    await rig.speech.audio(cues[0]["audio"])
    assert rig.backend.spoken == ["One moment, checking email."]


async def test_images_are_shown_and_not_spoken(rig):
    await rig.talk.ask("chart?")
    rig.talk.on_final("Here it is.")
    rig.talk.on_image("abc")
    await rig.talk.on_finished(rig.gateway.asked[0].id, "success")
    assert "MEDIA:/media/abc" in rig.socket.of("final")[0]["text"]
    assert rig.said() == ["Here it is."]


async def test_replay_of_an_older_turn_leaves_the_live_one_alone(rig):
    await rig.talk.ask("hi")
    await rig.talk.handle({"type": "replay", "id": 7, "text": "Old one. Old one."})
    replay = rig.socket.of("replay")[0]
    assert replay["id"] == 7 and [c["start"] for c in replay["clips"]] == [0, 9]
    assert rig.talk.busy
