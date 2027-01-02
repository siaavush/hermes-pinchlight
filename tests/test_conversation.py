import asyncio

import pytest

from helpers import PNG, NewerBackend, Rig, read, until
from pinchlight import conversation
from pinchlight.conversation import Approval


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


def ask_approval(rig, name, *, wait=True, **changes):
    """As Hermes does: it starts waiting, then sends the card."""
    if wait:
        rig.talk.on_wait(name, "key", f"rm {name}")
    options = {"approvable": True, "ours": True, **changes}
    rig.talk.on_approval(Approval("key", "thread", "Deletes files", f"rm {name}", id=name, **options))


async def tap(rig, name, choice="once"):
    await rig.talk.handle({"type": "approval", "id": name, "choice": choice})


def shown(rig):
    return rig.socket.of("approval")[-1]


async def test_approval_answers_only_the_request_on_the_display(rig):
    await rig.talk.ask("delete it")
    ask_approval(rig, "a")
    assert shown(rig)["command"] == "rm a" and shown(rig)["blocked"] is None
    for name, choice in (("b", "once"), (None, "once"), ("a", "always"), ("a", None)):
        await tap(rig, name, choice)
    assert rig.gateway.commands == []
    await tap(rig, "a")
    await tap(rig, "a")
    assert rig.gateway.commands == ["/approve"]


async def test_nothing_can_be_approved_while_several_requests_wait(rig):
    await rig.talk.ask("delete it")
    ask_approval(rig, "a")
    ask_approval(rig, "b")
    assert shown(rig)["id"] == "a" and "2 requests are waiting" in shown(rig)["blocked"]
    await tap(rig, "a")
    assert rig.gateway.commands == []
    rig.talk.on_wait_over("a")  # It expired, so only the other one is left.
    assert rig.socket.of("approval_over")[-1]["id"] == "a"
    assert shown(rig)["id"] == "b" and shown(rig)["blocked"] is None
    await tap(rig, "a")
    assert rig.gateway.commands == []
    await tap(rig, "b")
    assert rig.gateway.commands == ["/approve"]


async def test_denying_refuses_every_waiting_request(rig):
    await rig.talk.ask("delete it")
    ask_approval(rig, "a")
    ask_approval(rig, "b")
    await tap(rig, "a", "deny")
    await tap(rig, "b")
    assert rig.gateway.commands == ["/deny all"]


async def test_a_request_hermes_has_not_shown_yet_blocks_approval(rig):
    await rig.talk.ask("delete it")
    ask_approval(rig, "a")
    rig.talk.on_wait("unseen", "key", "rm unseen")
    await tap(rig, "a")
    rig.talk.on_wait_over("a")
    rig.talk.on_approval(Approval("key", "thread", "", "rm other", approvable=True, ours=True, id="late"))
    await tap(rig, "a")
    assert rig.gateway.commands == []


async def test_requests_that_cannot_be_approved(rig):
    await rig.talk.ask("delete it")
    ask_approval(rig, "long", approvable=False)
    assert "too long" in shown(rig)["blocked"]
    await tap(rig, "long")
    rig.talk.on_wait_over("long")
    ask_approval(rig, "unknown", wait=False)
    assert "no longer clear" in shown(rig)["blocked"]
    await tap(rig, "unknown")
    assert rig.gateway.commands == []


async def test_approvals_end_with_their_turn_but_another_chats_stays(rig):
    await rig.talk.ask("delete it")
    ask_approval(rig, "mine")
    rig.talk.on_wait("other", "another key", "rm other")
    rig.talk.on_approval(Approval("another key", "x", "", "rm other", approvable=True, ours=False, id="other"))
    rig.talk.on_wait_over("mine")
    await rig.answer("Done.")
    await asyncio.sleep(0)
    assert rig.socket.sent[-1]["id"] == "other"
    await tap(rig, "other")
    assert rig.gateway.commands == ["/approve"]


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


async def test_long_turn_keeps_saying_it_is_still_working(tmp_path, monkeypatch):
    monkeypatch.setattr(conversation, "REMIND_SECONDS", 0.05)
    monkeypatch.setattr(conversation, "REMIND_LATER_SECONDS", 30)
    rig = Rig(tmp_path, cue_seconds=0.01)
    await rig.talk.ask("gate?")
    rig.talk.on_tool_started("t1", "browser_exec", "")
    assert rig.socket.of("status")[-1]["label"] == "Browsing"
    await asyncio.sleep(0.5)
    cues = rig.socket.of("speak")
    assert len(cues) == 4 and all(cue["cue"] for cue in cues)
    for cue in cues:
        await rig.speech.audio(cue["audio"])
    # The line is made once and kept.
    assert rig.backend.spoken == ["One moment, browsing.", "Still working on it."]
    await rig.answer("Gate B31.")
    assert "cue" not in rig.socket.of("final")[-1]


async def test_no_reminder_once_finished_or_while_the_wearer_must_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(conversation, "REMIND_SECONDS", 0.05)
    rig = Rig(tmp_path, cue_seconds=10)
    await rig.talk.ask("book it")
    rig.talk.on_question("Which day?")
    await asyncio.sleep(0.12)
    assert not rig.socket.of("speak")
    await rig.talk.ask("Friday")
    rig.talk.on_final("Booked.")
    await rig.talk.on_finished(rig.gateway.asked[0].id, "success")
    assert not rig.talk.busy
    await asyncio.sleep(0.12)
    assert not any(clip.get("cue") for clip in rig.socket.of("speak"))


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


async def test_words_added_during_a_tool_go_to_the_running_turn(rig):
    await rig.talk.ask("flight?")
    rig.talk.on_tool_started("t1", "terminal", "x")
    await rig.talk.handle({"type": "ask", "text": "the one to Oslo", "add": True})
    assert [s.text for s in rig.gateway.steers] == ["the one to Oslo"] and rig.gateway.commands == []
    assert rig.socket.of("question")[-1] == {
        "type": "question",
        "text": "flight?\nthe one to Oslo",
        "new": False,
        "seq": rig.socket.of("question")[-1]["seq"],
    }
    await rig.answer("At ten.")
    assert rig.talk.hello(history=True)["turns"] == [{"question": "flight?\nthe one to Oslo", "answer": "At ten."}]


async def test_added_words_wait_for_the_first_sign_of_life(rig):
    await rig.talk.ask("flight?")
    await rig.talk.ask("Oslo", add=True)
    await rig.talk.ask("tomorrow", add=True)
    assert rig.gateway.steers == []
    rig.talk.on_tool_started("t1", "terminal", "x")
    await until(lambda: [s.text for s in rig.gateway.steers] == ["Oslo\ntomorrow"])


async def test_words_added_too_late_get_their_answer_after_the_first_one(rig):
    await rig.talk.ask("flight?")
    rig.talk.on_tool_started("t1", "terminal", "x")
    await rig.talk.ask("and hotel?", add=True)
    rig.talk.on_delta("t1", "At ten.")
    rig.talk.on_delta("helper", "ghost")
    rig.talk.on_final("At ten.")
    rig.talk.on_delta("t2", "The Grand.")
    rig.talk.on_delta("t1", "ghost")
    rig.talk.on_final("The Grand.")
    await rig.talk.on_finished(rig.gateway.asked[0].id, "success")
    assert rig.said() == ["At ten.", "The Grand."]
    assert "".join(m["text"] for m in rig.socket.of("delta")) == "At ten.\n\nThe Grand."
    assert rig.socket.of("final")[-1]["text"] == "At ten.\n\nThe Grand."
    assert rig.socket.of("speak")[-1]["start"] == 9


async def test_words_added_while_the_answer_is_written_start_a_new_question(rig):
    await rig.talk.ask("flight?")
    rig.talk.on_delta("t1", "At ten")
    await rig.talk.ask("and hotel?", add=True)
    assert rig.gateway.commands == ["/stop"] and rig.gateway.asked[-1].text == "and hotel?"
    assert rig.socket.of("question")[-1]["new"] is True


async def test_words_the_turn_never_took_become_the_next_question(rig):
    await rig.talk.ask("flight?")
    await rig.talk.ask("and hotel?", add=True)
    rig.talk.on_final("At ten.")
    await rig.talk.on_finished(rig.gateway.asked[0].id, "success")
    await until(lambda: len(rig.gateway.asked) == 2)
    assert rig.gateway.asked[1].text == "and hotel?" and rig.gateway.commands == []
    assert rig.talk.hello(history=True)["turns"] == [{"question": "flight?", "answer": "At ten."}]


async def test_a_turn_made_of_late_words_is_followed(rig):
    await rig.talk.ask("flight?")
    rig.talk.on_tool_started("t1", "terminal", "x")

    async def ends_meanwhile():
        rig.talk.on_final("At ten.")
        await rig.talk.on_finished(rig.gateway.asked[0].id, "success")
        steer = rig.gateway.steers[0]
        assert rig.talk.is_answering(steer.id)
        rig.talk.on_delta("t2", "The Grand.")
        rig.talk.on_final("The Grand.")

    rig.gateway.during_steer = ends_meanwhile
    await rig.talk.ask("and hotel?", add=True)
    assert [m["text"] for m in rig.socket.of("final")] == ["At ten.", "The Grand."]
    assert rig.socket.of("question")[-1]["text"] == "and hotel?" and not rig.talk.busy


async def test_late_words_hermes_starts_on_its_own_are_followed(rig):
    await rig.talk.ask("flight?")
    rig.talk.on_tool_started("t1", "terminal", "x")
    await rig.talk.ask("and hotel?", add=True)
    await rig.answer("At ten.")
    steer = rig.gateway.steers[0]
    rig.talk.on_started(steer.id)
    rig.talk.on_delta("t2", "The Grand.")
    rig.talk.on_final("The Grand.")
    await rig.talk.on_finished(steer.id, "success")
    assert rig.socket.of("final")[-1]["text"] == "The Grand." and not rig.talk.busy


async def test_saying_stop_while_adding_cancels(rig):
    await rig.talk.ask("flight?")
    rig.talk.on_tool_started("t1", "terminal", "x")
    await rig.talk.ask("stop", add=True)
    assert rig.gateway.commands == ["/stop"] and rig.gateway.steers == [] and not rig.talk.busy


async def test_opening_during_work_tells_what_it_does(rig):
    await rig.talk.ask("flight?")
    rig.talk.on_tool_started("t1", "terminal", "notmuch search")
    current = rig.talk.hello(history=True)["current"]
    assert current["label"] == "Checking email" and current["writing"] is False and current["question"] == "flight?"
    rig.talk.on_tool_finished("t1")
    rig.talk.on_delta("t1", "At")
    assert rig.talk.hello(history=True)["current"]["writing"] is True


async def test_opening_shows_the_waiting_approval(rig):
    ask_approval(rig, "a")
    before = len(rig.socket.of("approval"))
    rig.talk.opened()
    assert len(rig.socket.of("approval")) == before + 1
