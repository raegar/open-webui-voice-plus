"""The Game Master at run time: passes, table talk, scheduling and locking.

Everything the runtime imports lazily (tables, chats, the model call) is replaced by
in-memory fakes through sys.modules, so these run without a database or a provider.
"""

import asyncio
import copy
import json
import sys
from types import SimpleNamespace

import pytest

from open_webui.utils import game_master as gm

# u1 -> a1 -> u2 -> a2 -> u3 -> a3
#             u2 -> a2b   (a regenerated reply)
MESSAGES = {
    "u1": {"id": "u1", "parentId": None, "role": "user", "content": "Alex knocks."},
    "a1": {"id": "a1", "parentId": "u1", "role": "assistant", "content": "Sam opens the door."},
    "u2": {"id": "u2", "parentId": "a1", "role": "user", "content": "Alex steps in."},
    "a2": {"id": "a2", "parentId": "u2", "role": "assistant", "content": "Marek looks up."},
    "a2b": {"id": "a2b", "parentId": "u2", "role": "assistant", "content": "Marek stands."},
    "u3": {"id": "u3", "parentId": "a2", "role": "user", "content": "Alex sits down."},
    "a3": {"id": "a3", "parentId": "u3", "role": "assistant", "content": "Sam pours the tea."},
}

ENTERING = {"npcs": [{"id": "n1", "name": "Marek", "status": "entering", "card": "the nephew"}]}


def plan_reply(note="Sam: hold firm.", **plan):
    content = (
        "<gm_reasoning>ok</gm_reasoning><gm_plan>"
        + json.dumps({"note": note, **plan})
        + "</gm_plan>"
    )
    return {"choices": [{"message": {"content": content}}], "usage": {"total_tokens": 7}}


def prose_reply(text="Sam is wavering."):
    return {"choices": [{"message": {"content": text}}]}


class FakeTable:
    """Stands in for the GameMaster table: one session, entries kept in a list."""

    def __init__(self):
        self.session = SimpleNamespace(
            enabled=True,
            config={
                "agenda": "",
                "intensity": "firm",
                "player_character_id": "",
                "cadence": 1,
                "auto_portraits": False,
                "model": "",
            },
        )
        self.entries, self.portraits, self._clock = [], {}, 1000

    def get_session(self, user_id, chat_id):
        return self.session

    def add_entry(self, user_id, chat_id, **f):
        self._clock += 1
        entry = SimpleNamespace(
            id=f"e{len(self.entries) + 1}",
            chat_id=chat_id,
            message_id=f.get("message_id") or "",
            kind=f.get("kind", "turn"),
            prior_id=f.get("prior_id") or "",
            user_message=f.get("user_message", ""),
            gm_reply=f.get("gm_reply", ""),
            reasoning=f.get("reasoning", ""),
            model_reasoning=f.get("model_reasoning", ""),
            observations=f.get("observations") or [],
            patch=f.get("patch") or {},
            # Through JSON, as the real table stores it.
            state=json.loads(json.dumps(f["state"])) if f.get("state") is not None else None,
            note=f.get("note", ""),
            model=f.get("model", ""),
            tokens=f.get("tokens", 0),
            duration_ms=f.get("duration_ms", 0),
            error=f.get("error", ""),
            created_at=self._clock,
        )
        self.entries.append(entry)
        return entry

    def get_entry(self, user_id, entry_id):
        return next((e for e in self.entries if e.id == entry_id), None)

    def get_entry_index(self, user_id, chat_id):
        return [
            {
                "id": e.id,
                "message_id": e.message_id,
                "created_at": e.created_at,
                "error": e.error,
                "has_state": e.state is not None,
                "kind": e.kind,
            }
            for e in self.entries
        ]

    def get_table_talk(self, user_id, chat_id, limit=8):
        return [e for e in self.entries if e.kind == "table_talk" and e.gm_reply][-limit:]

    def get_portraits(self, user_id, chat_id):
        return list(self.portraits.values())

    def get_portrait(self, user_id, chat_id, npc_id):
        return self.portraits.get(npc_id)

    def set_portrait(self, user_id, chat_id, npc_id, **fields):
        row = self.portraits.setdefault(npc_id, SimpleNamespace(npc_id=npc_id))
        for key, value in fields.items():
            setattr(row, key, value)
        return row


@pytest.fixture
def env(monkeypatch):
    table = FakeTable()
    messages = copy.deepcopy(MESSAGES)
    calls, replies, events = [], [], []

    async def generate_chat_completion(
        request, form_data, user, bypass_filter=False, bypass_system_prompt=False
    ):
        calls.append(
            {
                "form": form_data,
                "bypass_filter": bypass_filter,
                "bypass_system_prompt": bypass_system_prompt,
            }
        )
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if callable(reply):
            return await reply()
        return reply

    def get_message_list(messages_map, message_id):
        chain, current = [], message_id
        while current and current in messages_map:
            chain.insert(0, messages_map[current])
            current = messages_map[current].get("parentId")
        return chain

    async def emitter(event):
        events.append(event)

    chat = SimpleNamespace(chat={"history": {"messages": messages, "currentId": "a2"}})
    stubs = {
        "open_webui.models.game_master": SimpleNamespace(GameMaster=table),
        "open_webui.models.chats": SimpleNamespace(
            Chats=SimpleNamespace(
                get_chat_by_id_and_user_id=lambda chat_id, user_id: chat,
                get_messages_map_by_chat_id=lambda chat_id: messages,
            )
        ),
        "open_webui.models.video_characters": SimpleNamespace(
            VideoCharacters=SimpleNamespace(get_for_chat=lambda *_: [])
        ),
        "open_webui.utils.chat": SimpleNamespace(generate_chat_completion=generate_chat_completion),
        "open_webui.utils.chat_instructions": SimpleNamespace(
            get_stored_chat_instructions=lambda chat: ""
        ),
        "open_webui.utils.misc": SimpleNamespace(get_message_list=get_message_list),
    }
    for name, module in stubs.items():
        monkeypatch.setitem(sys.modules, name, module)
    # Module state outlives a test, and a lock belongs to the loop that first waited on it.
    for registry in (gm._locks, gm._running, gm._tasks):
        registry.clear()
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(MODELS={"m": {"id": "m", "owned_by": "openai"}}))
    )
    return SimpleNamespace(
        table=table,
        messages=messages,
        calls=calls,
        replies=replies,
        events=events,
        emitter=emitter,
        request=request,
        user=SimpleNamespace(id="user"),
    )


def run_pass(env, message_id, **kwargs):
    return asyncio.run(gm.run_gm_pass(env.request, env.user, "chat", message_id, "m", **kwargs))


def prompt_state(call):
    """The plan the GM was shown in one call."""
    text = call["form"]["messages"][1]["content"]
    start = text.index("## Your current plan\n") + len("## Your current plan\n")
    return json.JSONDecoder().raw_decode(text[start:])[0]


def statuses(env):
    return [event["data"]["status"] for event in env.events if event["type"] == "chat:gm"]


# --- one planning pass ------------------------------------------------------------


def test_a_turn_pass_builds_on_the_entry_above_the_reply_and_stores_the_plan(env):
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state={"premise": "p"}, note="old")
    env.replies.append(plan_reply(update={"threads": [{"id": "t1", "title": "the ledger"}]}))

    entry = run_pass(env, "a2", event_emitter=env.emitter)

    assert (entry.kind, entry.prior_id, entry.message_id) == ("turn", "e1", "a2")
    assert entry.note == "Sam: hold firm." and entry.tokens == 7 and entry.model == "m"
    assert entry.state["premise"] == "p" and entry.state["threads"][0]["id"] == "t1"
    assert entry.patch["changes"] == [{"text": "New thread: the ledger (seeded)", "spoiler": False}]
    assert statuses(env) == ["running", "done"]
    assert gm.is_running("chat") is False


def test_every_call_skips_filters_and_the_models_own_system_prompt(env):
    # The memory pipeline must never store the GM's plans, and the GM plays no persona.
    env.replies += [prose_reply(), plan_reply()]
    run_pass(env, "a1")
    assert len(env.calls) == 2
    for call in env.calls:
        assert call["bypass_filter"] is True and call["bypass_system_prompt"] is True
        assert call["form"]["model"] == "m" and call["form"]["stream"] is False
        assert call["form"]["max_completion_tokens"] == gm.MAX_TOKENS
        assert call["form"]["metadata"] == {"task": "game_master", "chat_id": "chat"}


def test_the_first_pass_of_a_chat_is_session_zero_whatever_it_was_asked_as(env):
    env.replies.append(plan_reply())
    entry = run_pass(env, "a1")
    assert (entry.kind, entry.prior_id) == ("setup", "")
    assert "session zero" in env.calls[0]["form"]["messages"][1]["content"]


def test_a_regenerated_reply_starts_from_the_same_plan_as_its_sibling(env):
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state={"premise": "p"}, note="old")
    env.replies += [plan_reply(note="first take"), plan_reply(note="second take")]
    first = run_pass(env, "a2")
    second = run_pass(env, "a2b")
    assert first.prior_id == second.prior_id == "e1"
    assert "first take" not in env.calls[1]["form"]["messages"][1]["content"]


def test_a_turn_pass_records_that_whoever_was_entering_has_arrived(env):
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state=ENTERING, note="hold")
    env.replies.append(plan_reply(scene={"location": "the hall", "npc_ids": ["n1"]}))
    entry = run_pass(env, "a2")
    assert prompt_state(env.calls[0])["npcs"][0]["status"] == "on_stage"
    assert entry.state["npcs"][0]["status"] == "on_stage"
    assert {"text": "Marek: arriving → on stage", "spoiler": False} in entry.patch["changes"]


def test_a_consult_on_the_same_message_leaves_an_entrance_pending(env):
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state=ENTERING, note="hold")
    env.replies.append(plan_reply(scene={"location": "the hall", "npc_ids": []}))
    run_pass(env, "a1", kind="consult")
    assert prompt_state(env.calls[0])["npcs"][0]["status"] == "entering"


def test_an_explicit_prior_is_used_and_an_empty_one_starts_afresh(env):
    env.table.add_entry("user", "chat", message_id="", kind="setup", state={"premise": "root"}, note="a")
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state={"premise": "later"}, note="b")
    env.replies += [plan_reply(), plan_reply(opening="Rain on the roof.")]

    reroll = run_pass(env, "a1", kind="reroll", prior_override="e1", rejected_note="b")
    assert reroll.prior_id == "e1" and prompt_state(env.calls[0]) == {"premise": "root"}
    assert "The direction they rejected:\nb" in env.calls[0]["form"]["messages"][1]["content"]

    fresh = run_pass(env, None, kind="setup", prior_override=None)
    assert (fresh.prior_id, fresh.message_id) == ("", "")
    assert "## Your current plan" not in env.calls[1]["form"]["messages"][1]["content"]


def test_the_gm_being_off_means_no_call_and_no_entry(env):
    env.table.session.enabled = False
    assert run_pass(env, "a1") is None
    assert gm.schedule_gm_pass(env.request, env.user, "chat", "a1", "m") is False
    assert env.calls == [] and env.table.entries == []
    assert gm.is_running("chat") is False


# --- an entrance already written has happened, whatever became of its turn pass -----


def test_notes_stop_requiring_an_entrance_once_a_reply_was_written(env):
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state=ENTERING, note="hold")
    assert "Required in this reply" in gm.get_director_notes("user", "chat", "u2")
    # a2's own turn pass failed or is still running: the entry on a1 is still nearest.
    notes = gm.get_director_notes("user", "chat", "u3")
    assert "Required in this reply" not in notes
    assert "NPCs in the scene, played by you:\n- Marek: the nephew." in notes
    assert env.table.entries[0].state["npcs"][0]["status"] == "entering"


def test_a_failed_turn_pass_does_not_bring_the_entrance_back(env):
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state=ENTERING, note="hold")
    env.replies.append(RuntimeError("boom"))
    assert run_pass(env, "a2") is None
    assert "Required in this reply" not in gm.get_director_notes("user", "chat", "u3")
    # Regenerating a2 answers u2 again, where the entrance is still to come.
    assert "Required in this reply" in gm.get_director_notes("user", "chat", "u2")


def test_notes_are_unchanged_when_the_gm_is_off_or_has_no_entry(env):
    assert gm.get_director_notes("user", "chat", "u2") is None
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state=ENTERING, note="hold")
    env.table.session.enabled = False
    assert gm.get_director_notes("user", "chat", "u2") is None


def test_a_reroll_of_a_turn_pass_sees_the_arrival_its_reply_wrote(env):
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state=ENTERING, note="hold")
    env.replies.append(plan_reply(scene={"location": "the hall", "npc_ids": ["n1"]}))
    first = run_pass(env, "a2")
    env.replies.append(plan_reply(note="another way", scene={"location": "the hall", "npc_ids": ["n1"]}))
    run_pass(env, "a2", kind="reroll", prior_override=first.prior_id, rejected_note=first.note)
    assert [prompt_state(c)["npcs"][0]["status"] for c in env.calls] == ["on_stage", "on_stage"]


def test_a_consult_after_a_failed_turn_pass_sees_the_arrival(env):
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state=ENTERING, note="hold")
    env.replies.append(plan_reply(scene={"location": "the hall", "npc_ids": ["n1"]}))
    entry = run_pass(env, "a2", kind="consult")
    assert prompt_state(env.calls[0])["npcs"][0]["status"] == "on_stage"
    # The change log still reads from the plan as it was stored.
    assert {"text": "Marek: arriving → on stage", "spoiler": False} in entry.patch["changes"]


def test_table_talk_settles_an_entrance_already_written(env):
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state=ENTERING, note="hold")

    async def scenario():
        env.replies += [
            prose_reply("Understood."),
            plan_reply(scene={"location": "the hall", "npc_ids": ["n1"]}),
        ]
        entry = await gm.run_table_talk(env.request, env.user, "chat", "a2", "m", "tone it down")
        await asyncio.gather(*list(gm._tasks))
        return entry

    talk = asyncio.run(scenario())
    assert talk.gm_reply == "Understood." and talk.state["npcs"][0]["status"] == "on_stage"
    assert [e.kind for e in env.table.entries] == ["turn", "table_talk", "talk_plan"]
    assert env.table.entries[0].state["npcs"][0]["status"] == "entering"


def test_table_talk_before_the_entrance_leaves_it_pending(env):
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state=ENTERING, note="hold")
    env.replies.append(prose_reply("Understood."))

    async def scenario():
        entry = await gm.run_table_talk(env.request, env.user, "chat", "a1", "m", "who is coming?")
        for task in list(gm._tasks):
            task.cancel()
        await asyncio.gather(*list(gm._tasks), return_exceptions=True)
        return entry

    assert asyncio.run(scenario()).state["npcs"][0]["status"] == "entering"


# --- a campaign begun on an earlier version -----------------------------------------


def test_a_pass_builds_on_a_plan_stored_by_an_earlier_version(env):
    # No scene, arc or timestamps; names and ids kept as the model sent them.
    old = {
        "premise": "A debt comes due.",
        "npcs": [
            {"id": "n1", "name": "Marek", "status": "entering", "card": "the nephew", "knows": "s1"},
            {"id": "2", "name": "the clerk", "status": "planned"},
        ],
        "secrets": [{"id": "s1", "text": "Sam has the key", "known_by": "Sam"}],
        "player_directives": ["No spiders"],
    }
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state=old, note="hold")
    assert "Required in this reply" in gm.get_director_notes("user", "chat", "u2")

    env.replies.append(plan_reply(
        scene={"location": "the hall", "npc_ids": ["n1"]},
        update={"npcs": [{"id": 2, "want": "a tip"}], "secrets": [{"id": "s1", "known_by": ["Sam", "Marek"]}]},
    ))
    entry = run_pass(env, "a2")

    assert entry.error == "" and len(env.calls) == 1
    assert [(n["id"], n["status"]) for n in entry.state["npcs"]] == [("n1", "on_stage"), ("2", "planned")]
    assert entry.state["npcs"][1]["want"] == "a tip" and entry.state["npcs"][0]["knows"] == ["s1"]
    assert entry.state["secrets"][0]["known_by"] == ["Sam", "Marek"]
    assert entry.state["premise"] == old["premise"]
    assert entry.state["player_directives"] == ["No spiders"]
    assert {"text": "Secret now known by Sam, Marek: Sam has the key", "spoiler": True} in entry.patch["changes"]
    # The stored entry it built on is untouched.
    assert env.table.entries[0].state == old


# --- cadence ------------------------------------------------------------------------


def test_cadence_two_skips_the_first_reply_and_runs_on_the_second(env):
    env.table.session.config["cadence"] = 2
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state={"premise": "p"}, note="old")

    assert run_pass(env, "a2") is None
    assert env.calls == [] and len(env.table.entries) == 1

    env.replies.append(plan_reply())
    entry = run_pass(env, "a3")
    assert (entry.message_id, entry.prior_id) == ("a3", "e1")


def test_cadence_never_skips_the_pass_that_records_an_arrival(env):
    env.table.session.config["cadence"] = 2
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state=ENTERING, note="hold")
    env.replies.append(plan_reply(scene={"location": "the hall", "npc_ids": ["n1"]}))
    entry = run_pass(env, "a2")
    assert entry is not None and entry.state["npcs"][0]["status"] == "on_stage"


# --- replies without a usable plan --------------------------------------------------


def test_a_planless_reply_gets_exactly_one_repair_call(env):
    env.replies += [prose_reply(), plan_reply()]
    entry = run_pass(env, "a1")
    assert len(env.calls) == 2 and entry.note == "Sam: hold firm."
    repair = env.calls[1]["form"]["messages"]
    assert repair[:2] == env.calls[0]["form"]["messages"]
    assert repair[2] == {"role": "assistant", "content": "Sam is wavering."}
    assert repair[3] == {"role": "user", "content": gm.REPAIR_PROMPT}


def test_a_reply_that_was_all_thinking_gets_a_repair_that_follows_the_thinking(env):
    thoughts = "x" * 7000 + " Sam should hold firm."
    env.replies += [
        {"choices": [{"message": {"content": None, "reasoning": thoughts}}]},
        plan_reply(),
    ]
    entry = run_pass(env, "a1")
    assistant = env.calls[1]["form"]["messages"][-2]
    assert assistant == {"role": "assistant", "content": thoughts[-6000:]}
    assert entry.note == "Sam: hold firm." and entry.model_reasoning == thoughts


def test_a_reply_with_nothing_in_it_still_gets_a_valid_repair_request(env):
    # No content and no reasoning returned: the assistant turn must not be empty.
    env.replies += [{"choices": [{"message": {"content": "  "}}]}, plan_reply()]
    assert run_pass(env, "a1").note == "Sam: hold firm."
    messages = env.calls[1]["form"]["messages"]
    assert messages[-2] == {"role": "assistant", "content": "(I wrote no plan.)"}
    assert messages[-1] == {"role": "user", "content": gm.REPAIR_PROMPT}


def test_two_planless_replies_are_journalled_as_a_failure(env):
    env.replies += [prose_reply(), prose_reply("Still thinking.")]
    assert run_pass(env, "a1", event_emitter=env.emitter) is None
    (entry,) = env.table.entries
    assert entry.state is None and "no complete readable plan" in entry.error
    assert entry.reasoning == "Sam is wavering." and len(env.calls) == 2
    assert statuses(env) == ["running", "error"]
    assert gm.is_running("chat") is False


def test_a_repair_that_is_no_better_does_not_replace_a_usable_first_plan(env):
    # An opening pass: the first plan is complete but forgot the opening card, and
    # the repair comes back unreadable.
    env.replies += [plan_reply(note="first"), prose_reply("Sorry.")]
    entry = run_pass(env, None, kind="setup")
    assert len(env.calls) == 2
    assert env.calls[1]["form"]["messages"][-1]["content"] == gm.REPAIR_PROMPT + gm.OPENING_REPAIR
    assert entry.note == "first" and "opening" not in entry.state


def test_a_repair_that_supplies_the_opening_card_wins(env):
    env.replies += [plan_reply(note="first"), plan_reply(note="second", opening="Rain on the roof.")]
    entry = run_pass(env, None, kind="setup")
    assert entry.note == "second" and entry.state["opening"] == "Rain on the roof."


def test_a_broken_change_log_does_not_cost_the_plan(env, monkeypatch):
    def boom(*_):
        raise TypeError("nope")

    monkeypatch.setattr(gm, "describe_changes", boom)
    env.replies.append(plan_reply())
    entry = run_pass(env, "a1")
    assert entry is not None and entry.note == "Sam: hold firm." and entry.patch["changes"] == []


def test_a_plan_with_numbers_that_are_not_json_is_stored_as_strict_json(env):
    # Python's reader accepts these; a browser reading the stored entry would not.
    content = (
        '<gm_plan>{"note": "Sam: hold firm.", "update": {"clocks": [{"id": "c1", '
        '"label": "patience", "filled": Infinity, "weight": NaN}]}}</gm_plan>'
    )
    env.replies.append(prose_reply(content))
    entry = run_pass(env, "a1")
    assert entry.state["clocks"] == [
        {"id": "c1", "label": "patience", "filled": 0, "weight": None, "size": 6}
    ]
    json.dumps([entry.state, entry.patch, entry.observations], allow_nan=False)


def test_observations_sent_as_one_string_are_one_observation(env):
    env.replies += [plan_reply(observations="cave: Sam agreed"), plan_reply(observations=["a", None, 5, " b "])]
    assert run_pass(env, "a1").observations == ["cave: Sam agreed"]
    assert run_pass(env, "a2").observations == ["a", "b"]


# --- failures and the running counter ----------------------------------------------


def test_a_provider_failure_is_journalled_and_frees_the_chat(env):
    env.replies.append(RuntimeError("boom"))
    assert run_pass(env, "a1", event_emitter=env.emitter) is None
    (entry,) = env.table.entries
    assert entry.error == "boom" and entry.state is None and entry.kind == "setup"
    assert statuses(env) == ["running", "error"]
    assert gm.is_running("chat") is False and not gm._lock("chat").locked()


def test_a_refused_call_is_journalled_in_words_the_player_can_read(env, monkeypatch):
    class Refused:
        status_code = 402
        body = b'{"error": {"message": "Insufficient credits", "code": 402}}'

    env.replies.append(Refused())
    assert run_pass(env, "a1") is None
    assert env.table.entries[-1].error == "GM model error (402): Insufficient credits"

    env.replies.append(Refused())
    entry, scheduled = run_talk(env, "a1", "hello?", monkeypatch)
    assert entry is None and scheduled == []
    assert env.table.entries[-1].error == "GM model error (402): Insufficient credits"
    assert gm.is_running("chat") is False


def test_a_pass_counted_by_the_scheduler_is_not_counted_twice(env):
    env.replies += [plan_reply(), plan_reply()]
    gm._running["chat"] = 1
    run_pass(env, "a1", counted=True)
    assert gm._running["chat"] == 0
    run_pass(env, "a2")
    assert gm._running["chat"] == 0


def test_two_scheduled_passes_run_in_order(env):
    async def scenario():
        gate = asyncio.Event()

        async def slow():
            await gate.wait()
            return plan_reply(note="first")

        env.replies += [slow, plan_reply(note="second")]
        assert gm.schedule_gm_pass(env.request, env.user, "chat", "a1", "m")
        assert gm.schedule_gm_pass(env.request, env.user, "chat", "a2", "m")
        # Running from the moment it is scheduled, before either task has started.
        assert gm.is_running("chat")
        await asyncio.sleep(0)
        gate.set()
        await asyncio.gather(*list(gm._tasks))

    asyncio.run(scenario())
    first, second = env.table.entries
    assert (first.note, second.note, second.prior_id) == ("first", "second", first.id)
    assert gm.is_running("chat") is False


def test_a_cancelled_pass_frees_the_chat(env):
    async def scenario():
        never = asyncio.Event()

        async def hang():
            await never.wait()

        env.replies.append(hang)
        gm.schedule_gm_pass(env.request, env.user, "chat", "a1", "m")
        await asyncio.sleep(0.05)
        held = gm._lock("chat").locked() and gm.is_running("chat")
        for task in list(gm._tasks):
            task.cancel()
        await asyncio.gather(*list(gm._tasks), return_exceptions=True)
        return held

    assert asyncio.run(scenario()) is True
    assert gm.is_running("chat") is False


# --- a model that never answers -----------------------------------------------------


async def hang():
    await asyncio.Event().wait()


def test_a_model_that_never_answers_times_out_and_frees_the_chat(env, monkeypatch):
    monkeypatch.setattr(gm, "GM_CALL_TIMEOUT_SECONDS", 0.05)
    env.replies += [hang, plan_reply()]

    assert run_pass(env, "a1", event_emitter=env.emitter) is None
    (failed,) = env.table.entries
    assert failed.error == "The GM's model did not answer within 0 seconds."
    assert failed.state is None and statuses(env) == ["running", "error"]
    assert gm.is_running("chat") is False and not gm._lock("chat").locked()
    # The chat is not stuck: the next reply's pass runs.
    assert run_pass(env, "a2").note == "Sam: hold firm."


def test_table_talk_that_never_gets_an_answer_times_out(env, monkeypatch):
    monkeypatch.setattr(gm, "TALK_CALL_TIMEOUT_SECONDS", 0.05)
    env.replies.append(hang)
    entry, scheduled = run_talk(env, "a1", "hello?", monkeypatch)
    assert entry is None and scheduled == []
    assert "did not answer within" in env.table.entries[-1].error
    assert gm.is_running("chat") is False and not gm._lock("chat").locked()


def test_a_timeout_further_down_the_stack_reports_the_time_actually_waited(env):
    env.replies.append(asyncio.TimeoutError())
    assert run_pass(env, "a1") is None
    assert env.table.entries[-1].error == "The GM's model did not answer within 0 seconds."


def test_the_limits_leave_room_for_a_slow_model_to_use_its_whole_budget():
    # About five tokens a second, with nothing cut off that is still working.
    assert gm.GM_CALL_TIMEOUT_SECONDS >= gm.MAX_TOKENS / 5
    assert gm.TALK_CALL_TIMEOUT_SECONDS >= gm.TALK_MAX_TOKENS / 5
    assert gm.PORTRAIT_PROMPT_TIMEOUT_SECONDS >= gm.PORTRAIT_PROMPT_TOKENS / 5


# --- the portrait prompt writer -----------------------------------------------------

NPC = {"id": "n1", "name": "Marek", "card": "the nephew", "look": "a man in a grey wool overcoat"}
WRITTEN = "A tall man in a grey wool overcoat stands in a doorway, rain on his shoulders, watchful and still."


def write_prompt(env, **kwargs):
    return asyncio.run(gm.write_portrait_prompt(env.request, env.user, "m", NPC, **kwargs))


def test_a_portrait_prompt_is_written_by_the_model_without_filters(env):
    env.replies.append(prose_reply(f"<think>plan</think>{WRITTEN}"))
    assert write_prompt(env, direction="more menacing") == WRITTEN
    (call,) = env.calls
    assert call["bypass_filter"] is True and call["bypass_system_prompt"] is True
    assert call["form"]["metadata"] == {"task": "game_master_portrait"}
    assert call["form"]["max_completion_tokens"] == gm.PORTRAIT_PROMPT_TOKENS
    assert "more menacing" in call["form"]["messages"][1]["content"]


def test_a_portrait_is_drawn_from_the_template_when_the_writer_fails(env, monkeypatch):
    from open_webui.utils.videos.portrait import build_portrait_prompt

    template = build_portrait_prompt(NPC["look"])
    monkeypatch.setattr(gm, "PORTRAIT_PROMPT_TIMEOUT_SECONDS", 0.05)
    env.replies += [
        hang,
        RuntimeError("boom"),
        prose_reply("I can't help with that."),
        # Cut off while still thinking, at more than the length of a real prompt.
        prose_reply("<think>" + "The subject should be lit from the left. " * 5),
    ]
    assert [write_prompt(env) for _ in range(4)] == [template] * 4
    # No model to ask: the template, and no call.
    env.request.app.state.MODELS.clear()
    assert write_prompt(env) == template and len(env.calls) == 4


# --- a renamed NPC keeps their portrait ---------------------------------------------

STRANGER = {"npcs": [{"id": "n1", "name": "the hooded stranger", "status": "on_stage", "look": "grey coat"}]}


def portrait(env, **fields):
    row = {"name": "the hooded stranger", "status": "ready", "file_id": "f1", "source": "generated"}
    return env.table.set_portrait("user", "chat", "n1", **{**row, **fields})


def rename_pass(env, **npc):
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state=STRANGER, note="hold")
    env.replies.append(plan_reply(
        scene={"location": "the hall", "npc_ids": ["n1"]},
        update={"npcs": [{"id": "n1", "name": "Marek", **npc}]},
    ))
    return run_pass(env, "a2")


@pytest.mark.parametrize("source", ["generated", "uploaded"])
def test_a_renamed_npc_keeps_their_portrait(env, monkeypatch, source):
    env.table.session.config["auto_portraits"] = True
    queued = []

    async def queue(request, user, chat_id, npc, **kwargs):
        queued.append(npc["name"])
        return True

    monkeypatch.setattr(gm, "queue_npc_portrait", queue)
    row = portrait(env, source=source)
    assert rename_pass(env).state["npcs"][0]["name"] == "Marek"
    assert (row.name, row.file_id, row.source, row.status) == ("Marek", "f1", source, "ready")
    assert queued == []


def test_a_new_face_under_an_old_id_does_not_inherit_the_portrait(env):
    row = portrait(env)
    rename_pass(env, look="a scar, a red coat")
    assert row.name == "the hooded stranger"


def test_a_portrait_drawn_for_someone_else_with_that_id_is_left_alone(env):
    # Ids are reused across branches: this row belongs to another branch's n1.
    row = portrait(env, name="Sam")
    rename_pass(env)
    assert row.name == "Sam"


def test_a_failure_carrying_a_portrait_over_does_not_cost_the_plan(env, monkeypatch):
    portrait(env)

    def boom(*_):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(env.table, "get_portrait", boom)
    assert rename_pass(env).state["npcs"][0]["name"] == "Marek"


# --- the first reply and the opening ------------------------------------------------


def test_the_first_reply_does_not_wait_when_no_plan_is_being_made(env):
    asyncio.run(gm.wait_for_first_plan("user", "chat", env.emitter))
    assert env.events == []


def test_the_first_reply_waits_for_a_first_plan_under_way(env):
    async def scenario():
        gate = asyncio.Event()

        async def slow():
            await gate.wait()
            return plan_reply(opening="Rain on the roof.")

        env.replies.append(slow)
        gm.schedule_gm_pass(env.request, env.user, "chat", None, "m", kind="setup")
        await asyncio.sleep(0.01)
        waiter = asyncio.create_task(gm.wait_for_first_plan("user", "chat", env.emitter))
        await asyncio.sleep(0.01)
        still_waiting = not waiter.done()
        gate.set()
        await waiter
        await asyncio.gather(*list(gm._tasks))
        return still_waiting

    assert asyncio.run(scenario()) is True
    assert [e["data"]["done"] for e in env.events if e["type"] == "status"] == [False, True]
    assert env.table.entries[0].state is not None


def test_opening_a_story_returns_the_card_from_session_zero(env):
    env.table.add_entry(
        "user", "chat", message_id="", kind="setup", state={"opening": "Rain on the roof."}, note="go"
    )
    assert asyncio.run(gm.open_story(env.request, env.user, "chat", "m")) == "Rain on the roof."
    assert env.calls == []


def test_opening_a_story_plans_session_zero_when_there_is_none(env):
    env.messages.clear()
    env.replies.append(plan_reply(opening="Rain on the roof."))
    assert asyncio.run(gm.open_story(env.request, env.user, "chat", "m")) == "Rain on the roof."
    assert "You open it." in env.calls[0]["form"]["messages"][1]["content"]
    assert (env.table.entries[0].kind, env.table.entries[0].message_id) == ("setup", "")


# --- table talk ---------------------------------------------------------------------


def run_talk(env, message_id, talk, monkeypatch):
    scheduled = []
    monkeypatch.setattr(
        gm, "schedule_gm_pass", lambda *args, **kwargs: scheduled.append((args, kwargs)) or True
    )
    entry = asyncio.run(gm.run_table_talk(env.request, env.user, "chat", message_id, "m", talk))
    return entry, scheduled


def test_table_talk_answers_then_schedules_the_plan_update(env, monkeypatch):
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state={"premise": "p"}, note="old")
    env.replies.append(prose_reply("<think>hm</think>Understood, I will ease off."))

    entry, scheduled = run_talk(env, "a2", "tone it down", monkeypatch)

    assert (entry.kind, entry.message_id, entry.prior_id) == ("table_talk", "a2", "e1")
    assert (entry.user_message, entry.gm_reply) == ("tone it down", "Understood, I will ease off.")
    # The answer changes nothing by itself: the plan and the direction carry over.
    assert entry.state == {"premise": "p"} and entry.note == "old"
    call = env.calls[0]
    assert call["form"]["messages"][-1] == {"role": "user", "content": "tone it down"}
    assert call["form"]["max_completion_tokens"] == gm.TALK_MAX_TOKENS
    assert call["form"]["metadata"] == {"task": "game_master", "chat_id": "chat"}
    assert call["bypass_filter"] is True and call["bypass_system_prompt"] is True
    ((args, kwargs),) = scheduled
    assert args[2:] == ("chat", "a2", "m")
    assert kwargs == {"kind": "talk_plan", "talk": "tone it down", "talk_reply": entry.gm_reply}
    assert gm.is_running("chat") is False


def test_earlier_table_talk_is_replayed_as_conversation(env, monkeypatch):
    env.table.add_entry(
        "user", "chat", message_id="a1", kind="table_talk", user_message="Where to?",
        gm_reply="Somewhere dark.", state={"premise": "p"},
    )
    env.replies.append(prose_reply("Soon."))
    run_talk(env, "a1", "When?", monkeypatch)
    assert env.calls[0]["form"]["messages"][1:] == [
        {"role": "user", "content": "Where to?"},
        {"role": "assistant", "content": "Somewhere dark."},
        {"role": "user", "content": "When?"},
    ]


def test_an_empty_table_talk_answer_is_an_error_and_updates_no_plan(env, monkeypatch):
    env.replies.append(prose_reply("<think>all thought, no answer</think>"))
    entry, scheduled = run_talk(env, "a1", "hello?", monkeypatch)
    assert entry is None and scheduled == []
    (failed,) = env.table.entries
    assert failed.error == "The GM gave an empty answer." and failed.user_message == "hello?"
    assert failed.state is None and gm.is_running("chat") is False


def test_a_table_talk_answer_cut_off_mid_thought_is_not_shown_as_the_answer(env, monkeypatch):
    env.replies.append(prose_reply("<think>The player wants less violence, so I should"))
    entry, scheduled = run_talk(env, "a1", "tone it down", monkeypatch)
    assert entry is None and scheduled == []
    assert env.table.entries[-1].error == "The GM gave an empty answer."
    assert env.table.entries[-1].gm_reply == ""


def test_a_provider_failure_at_the_table_is_journalled_and_frees_the_chat(env, monkeypatch):
    env.replies.append(RuntimeError("boom"))
    entry, scheduled = run_talk(env, "a1", "hello?", monkeypatch)
    assert entry is None and scheduled == []
    (failed,) = env.table.entries
    assert (failed.kind, failed.error, failed.user_message) == ("table_talk", "boom", "hello?")
    assert gm.is_running("chat") is False and not gm._lock("chat").locked()


def test_the_plan_update_after_table_talk_is_told_what_was_said(env):
    env.table.add_entry("user", "chat", message_id="a1", kind="turn", state={"premise": "p"}, note="old")

    async def scenario():
        env.replies += [
            prose_reply("Understood."),
            plan_reply(note="gentler", update={"player_directives": ["tone it down"]}),
        ]
        entry = await gm.run_table_talk(env.request, env.user, "chat", "a2", "m", "tone it down")
        await asyncio.gather(*list(gm._tasks))
        return entry

    talk = asyncio.run(scenario())
    assert [e.kind for e in env.table.entries] == ["turn", "table_talk", "talk_plan"]
    plan = env.table.entries[-1]
    assert (plan.prior_id, plan.message_id, plan.note) == (talk.id, "a2", "gentler")
    assert plan.state["player_directives"] == ["tone it down"]
    prompt = env.calls[1]["form"]["messages"][1]["content"]
    assert "## The player just said to you, out of character\ntone it down" in prompt
    assert "## You answered them\nUnderstood." in prompt
