from open_webui.utils.game_master import (
    apply_plan,
    build_gm_messages,
    find_state_entry_id,
    parse_gm_reply,
    render_director_notes,
    resolve_gm_model,
)

# A small branching chat:
#   u1 -> a1 -> u2 -> a2
#               u2 -> a2b   (a regenerated reply)
MESSAGES = {
    "u1": {"id": "u1", "parentId": None, "role": "user"},
    "a1": {"id": "a1", "parentId": "u1", "role": "assistant"},
    "u2": {"id": "u2", "parentId": "a1", "role": "user"},
    "a2": {"id": "a2", "parentId": "u2", "role": "assistant"},
    "a2b": {"id": "a2b", "parentId": "u2", "role": "assistant"},
}


def entry(id, message_id, created_at, has_state=True, error=""):
    return {
        "id": id,
        "message_id": message_id,
        "created_at": created_at,
        "has_state": has_state,
        "error": error,
    }


def test_reply_uses_the_nearest_earlier_pass_on_its_branch():
    index = [entry("root", "", 1), entry("e1", "a1", 2), entry("e2", "a2", 3)]
    # Replying to u2 (whichever branch) uses the pass made after a1.
    assert find_state_entry_id(index, MESSAGES, "u2") == "e1"
    # A pass redoing a2b starts from a1's state, not from its sibling a2.
    assert find_state_entry_id(index, MESSAGES, "a2b", inclusive=False) == "e1"
    # And a2's own entry is what applies after a2.
    assert find_state_entry_id(index, MESSAGES, "a2") == "e2"


def test_root_entry_covers_a_chat_before_any_turn_pass():
    index = [entry("root", "", 1)]
    assert find_state_entry_id(index, MESSAGES, "u1") == "root"
    assert find_state_entry_id(index, MESSAGES, None) == "root"
    # Nothing sits strictly above the root.
    assert find_state_entry_id(index, MESSAGES, None, inclusive=False) is None


def test_failed_passes_are_skipped_and_the_newest_success_wins():
    index = [
        entry("old", "a1", 1),
        entry("reroll", "a1", 5),
        entry("failed", "a1", 9, has_state=False, error="timeout"),
    ]
    assert find_state_entry_id(index, MESSAGES, "u2") == "reroll"


def test_no_entries_means_no_state():
    assert find_state_entry_id([], MESSAGES, "a2") is None


def test_plan_is_a_patch_that_keeps_what_it_leaves_out():
    state = {
        "premise": "A debt comes due.",
        "characters": {
            "Sam": {
                "want": "get out of the city",
                "stance": {"leaving together": {"position": "no", "price": "the truth"}},
            }
        },
        "threads": [{"id": "t1", "title": "the ledger", "status": "rising"}],
    }
    plan = {
        "update": {
            "characters": {"Sam": {"fear": "being found", "stance": {"the key": {"position": "hide it"}}}},
            "threads": [{"id": "t1", "status": "climax"}, {"title": "a rival"}],
        }
    }

    result = apply_plan(state, plan)

    assert result["premise"] == "A debt comes due."
    sam = result["characters"]["Sam"]
    assert sam["want"] == "get out of the city"
    assert sam["fear"] == "being found"
    assert sam["stance"]["leaving together"]["price"] == "the truth"
    assert sam["stance"]["the key"]["position"] == "hide it"
    assert result["threads"][0] == {"id": "t1", "title": "the ledger", "status": "climax"}
    assert result["threads"][1] == {"title": "a rival", "id": "t2"}
    # The input is never mutated.
    assert state["threads"][0]["status"] == "rising"


def test_plan_removals_and_null_stances():
    state = {
        "characters": {"Sam": {"stance": {"a": {"position": "x"}, "b": {"position": "y"}}}},
        "npcs": [{"id": "n1", "name": "Marek"}, {"id": "n2", "name": "Ivo"}],
        "player_directives": ["no violence against animals"],
    }
    plan = {
        "update": {"characters": {"Sam": {"stance": {"a": None}}}},
        "remove": {"npcs": ["n2"], "player_directives": ["no violence against animals"]},
    }

    result = apply_plan(state, plan)

    assert result["characters"]["Sam"]["stance"] == {"b": {"position": "y"}}
    assert [n["id"] for n in result["npcs"]] == ["n1"]
    assert "player_directives" not in result


def test_clocks_and_npc_statuses_are_kept_in_range():
    plan = {
        "update": {
            "clocks": [{"id": "c1", "label": "patience", "filled": 9, "size": 6}],
            "npcs": [{"id": "n1", "name": "Marek", "status": "lurking"}],
            "tension": {"current": 14, "target": "6"},
        }
    }
    result = apply_plan(None, plan)
    assert result["clocks"][0]["filled"] == 6
    assert result["npcs"][0]["status"] == "planned"
    assert result["tension"] == {"current": 10, "target": 6}


def test_directives_accumulate_without_duplicates():
    result = apply_plan(
        {"player_directives": ["keep it light"]},
        {"update": {"player_directives": ["keep it light", "no spiders"]}},
    )
    assert result["player_directives"] == ["keep it light", "no spiders"]


def test_parse_reads_tagged_reasoning_and_plan():
    raw = (
        "<gm_reasoning>\nSam gave in too easily.\n</gm_reasoning>\n"
        '<gm_plan>\n{"observations": ["cave: Sam"], "note": "Sam: pull back.",}\n</gm_plan>'
    )
    reasoning, plan = parse_gm_reply(raw)
    assert reasoning == "Sam gave in too easily."
    assert plan["note"] == "Sam: pull back."
    assert plan["observations"] == ["cave: Sam"]


def test_parse_falls_back_to_a_fenced_block():
    raw = 'Thinking it over.\n```json\n{"note": "Hold your ground.", "update": {}}\n```'
    reasoning, plan = parse_gm_reply(raw)
    assert reasoning == "Thinking it over."
    assert plan["note"] == "Hold your ground."


def test_parse_rejects_a_reply_without_a_plan():
    reasoning, plan = parse_gm_reply("I would rather not.")
    assert plan is None
    assert reasoning == "I would rather not."


def test_notes_carry_on_stage_npc_cards_only():
    state = {
        "npcs": [
            {"id": "n1", "name": "Marek", "status": "on_stage", "card": "the landlord's nephew",
             "want": "the ledger", "voice": "formal", "look": "grey wool overcoat"},
            {"id": "n2", "name": "Ivo", "status": "planned", "card": "a buyer"},
        ]
    }
    notes = render_director_notes("Sam: hold your ground.", state)
    assert notes.startswith("<director_notes>")
    assert notes.endswith("</director_notes>")
    assert "Sam: hold your ground." in notes
    assert "NPCs in the scene, played by you:\n- Marek: the landlord's nephew." in notes
    assert "Looks: grey wool overcoat." in notes
    assert "Ivo" not in notes


def test_no_notes_when_the_gm_has_nothing_to_say():
    assert render_director_notes("", {"npcs": []}) is None


def test_gm_messages_mark_the_player_and_state_the_task():
    messages = build_gm_messages(
        characters=[
            {"id": "c1", "name": "Sam", "description": "A courier.", "kind": "character"},
            {"id": "c2", "name": "Alex", "description": "The player.", "kind": "character",
             "state": "soaked through"},
            {"id": "l1", "name": "Harbour", "description": "Cold and loud.", "kind": "location"},
        ],
        player_character_id="c2",
        config={"intensity": "ruthless", "agenda": "a slow betrayal"},
        chat_instructions="Keep it PG-13.",
        state=None,
        last_note="",
        conversation=[
            {"role": "user", "content": "Let's go to your place."},
            {"role": "assistant", "content": "<think>hmm</think>Sam shrugs."},
        ],
    )
    system, user = messages[0]["content"], messages[1]["content"]
    assert "Ruthless." in system
    assert "Alex [PLAYER" in user
    assert "Sam [PLAYER" not in user
    assert "currently: soaked through" in user
    assert "- Harbour: Cold and loud." in user
    assert "a slow betrayal" in user
    assert "Keep it PG-13." in user
    assert "[Player (Alex)]\nLet's go to your place." in user
    assert "[Story]\nSam shrugs." in user
    assert "hmm" not in user
    assert "session zero" in user


def test_gm_uses_the_base_model_behind_a_persona():
    models = {
        "rp-persona": {"info": {"base_model_id": "@preset/rp"}},
        "@preset/rp": {},
    }
    assert resolve_gm_model(models, "rp-persona") == "@preset/rp"
    assert resolve_gm_model(models, "@preset/rp") == "@preset/rp"
    # A base model that is no longer registered falls back to the chat's own id.
    assert resolve_gm_model({"x": {"info": {"base_model_id": "gone"}}}, "x") == "x"


def test_gm_model_picked_in_settings_overrides_the_chat_model():
    models = {
        "rp-persona": {"info": {"base_model_id": "@preset/rp"}},
        "@preset/rp": {},
        "cheap": {},
        "cheap-persona": {"info": {"base_model_id": "cheap"}},
    }
    # Blank keeps the current behaviour.
    assert resolve_gm_model(models, "rp-persona", "") == "@preset/rp"
    assert resolve_gm_model(models, "rp-persona", "cheap") == "cheap"
    # A picked persona is stripped like the chat's own.
    assert resolve_gm_model(models, "rp-persona", "cheap-persona") == "cheap"
    # A picked model that has since gone falls back to the chat's model.
    assert resolve_gm_model(models, "rp-persona", "removed") == "@preset/rp"



# --- Stages 2-6 ---------------------------------------------------------------

from open_webui.utils.game_master import (  # noqa: E402
    count_replies_since,
    describe_changes,
    npcs_needing_portraits,
    scene_npcs,
)


def test_changes_read_as_lines_with_spoilers_flagged():
    before = {
        "characters": {"Sam": {"stance": {"leaving": {"position": "maybe"}}}},
        "clocks": [{"id": "c1", "label": "patience", "filled": 3, "size": 6}],
        "npcs": [{"id": "n1", "name": "Marek", "status": "planned", "card": "a nephew"}],
    }
    after = {
        "characters": {
            "Sam": {"fear": "being found", "stance": {"leaving": {"position": "no", "price": "the truth"}}}
        },
        "clocks": [{"id": "c1", "label": "patience", "filled": 6, "size": 6, "on_full": "police"}],
        "npcs": [
            {"id": "n1", "name": "Marek", "status": "on_stage", "card": "a nephew"},
            {"id": "n2", "name": "Ivo", "status": "planned", "card": "a buyer"},
        ],
        "secrets": [{"id": "s1", "text": "Sam has the key", "known_by": ["Sam"]}],
        "threads": [{"id": "t1", "title": "the buyer", "status": "seeded", "gm_only": True}],
        "player_requests": [{"id": "r1", "text": "a rival", "status": "planned"}],
    }
    lines = {line["text"]: line["spoiler"] for line in describe_changes(before, after)}

    assert lines["Sam on leaving: maybe → no (moves only if: the truth)"] is False
    assert lines["Sam fears: being found"] is True
    assert lines["patience: 3 → 6 of 6"] is False
    assert lines["patience is full: police"] is False
    assert lines["Marek: planned → on stage"] is False
    assert lines["New NPC waiting in the wings: Ivo: a buyer"] is True
    assert lines["Secret: Sam has the key"] is True
    assert lines["New thread: the buyer (seeded)"] is True
    assert lines["Your request: a rival (planned)"] is False


def test_no_changes_no_lines():
    state = {"clocks": [{"id": "c1", "label": "x", "filled": 1, "size": 4}]}
    assert describe_changes(state, state) == []


def test_cadence_counts_replies_back_to_the_last_pass():
    # a1 had a pass; a2 and a2b are replies after it.
    assert count_replies_since(MESSAGES, "a2", "a1") == 1
    assert count_replies_since(MESSAGES, "u2", "a1") == 0
    assert count_replies_since(MESSAGES, "a2", None) == 2


def test_portraits_are_wanted_for_new_faces_on_stage_only():
    state = {
        "npcs": [
            {"id": "n1", "name": "Marek", "status": "on_stage", "look": "grey coat"},
            {"id": "n2", "name": "Ivo", "status": "planned", "look": "tall"},
            {"id": "n3", "name": "Nell", "status": "on_stage", "look": ""},
            {"id": "n4", "name": "Rook", "status": "on_stage", "look": "bald"},
        ]
    }
    # n4's portrait was drawn for someone else who had that id on another branch.
    needed = npcs_needing_portraits(state, {"n4": "Someone else"})
    assert [npc["id"] for npc in needed] == ["n1", "n4"]
    assert npcs_needing_portraits(state, {"n1": "Marek", "n4": "Rook"}) == []


def test_scene_npcs_carry_ready_portraits_only():
    state = {
        "npcs": [
            {"id": "n1", "name": "Marek", "status": "on_stage", "card": "a nephew", "look": "grey coat"},
            {"id": "n2", "name": "Ivo", "status": "on_stage", "look": "tall"},
            {"id": "n3", "name": "Nell", "status": "off_stage", "look": "red scarf"},
        ]
    }
    portraits = {
        "n1": {"name": "Marek", "status": "ready", "file_id": "f1"},
        "n2": {"name": "Ivo", "status": "running", "file_id": ""},
    }
    scene = scene_npcs(state, portraits)
    assert [(n["name"], n["file_id"]) for n in scene] == [("Marek", "f1"), ("Ivo", "")]
    assert scene[0]["look"] == "grey coat"


def test_table_talk_is_a_conversation_ending_on_the_players_words():
    from open_webui.utils.game_master import build_talk_messages

    messages = build_talk_messages(
        characters=[{"id": "c1", "name": "Sam", "description": "A courier.", "kind": "character"}],
        player_character_id="",
        config={"intensity": "firm"},
        chat_instructions="",
        state={"secrets": [{"id": "s1", "text": "Sam has the key"}]},
        conversation=[{"role": "user", "content": "Hello."}],
        talk_history=[{"player": "Where is this going?", "gm": "Somewhere dark."}],
        talk="Can Sam's brother come back?",
    )
    assert messages[0]["role"] == "system"
    assert "out of character" in messages[0]["content"]
    assert "never reveal secrets" in messages[0]["content"]
    assert "Sam has the key" in messages[0]["content"]
    assert messages[1:] == [
        {"role": "user", "content": "Where is this going?"},
        {"role": "assistant", "content": "Somewhere dark."},
        {"role": "user", "content": "Can Sam's brother come back?"},
    ]


def test_talk_answers_lose_stray_markup():
    from open_webui.utils.game_master import clean_talk_reply

    raw = "<think>hm</think><gm_reply>Not yet: the betrayal needs room.</gm_reply><gm_plan>{}</gm_plan>"
    assert clean_talk_reply(raw) == "Not yet: the betrayal needs room."
    assert clean_talk_reply("Plain answer.") == "Plain answer."
    # An answer cut off while the model was still thinking is no answer at all.
    assert clean_talk_reply("<think>unfinished") == ""
    assert clean_talk_reply("<think>a</think>Hello. <THINK>cut off") == "Hello."
    assert clean_talk_reply(None) == ""


def test_pass_kind_survives_attached_characters():
    # Regression: the character loop once reused the name `kind`, so with characters
    # attached every consult, reroll and table-talk pass ran as a plain turn review.
    base = dict(
        characters=[
            {"id": "c1", "name": "Sam", "description": "A courier.", "kind": "character"},
            {"id": "l1", "name": "Harbour", "description": "Cold.", "kind": "location"},
        ],
        player_character_id="",
        config={},
        chat_instructions="",
        state={"premise": "x"},
        last_note="",
        conversation=[],
    )
    consult = build_gm_messages(**base, kind="consult")[1]["content"]
    assert "take another look" in consult
    talk_plan = build_gm_messages(
        **base, kind="talk_plan", talk="Bring back the brother.", talk_reply="Soon."
    )[1]["content"]
    assert "Bring back the brother." in talk_plan
    assert "## You answered them\nSoon." in talk_plan
    reroll = build_gm_messages(**base, kind="reroll", rejected_note="Sam: hold firm.")[1]["content"]
    assert "rerolled" in reroll


def test_prompt_task_follows_the_kind_of_pass():
    base = dict(
        characters=[],
        player_character_id="",
        config={},
        chat_instructions="",
        last_note="Sam: hold firm.",
        conversation=[],
    )
    reroll = build_gm_messages(**base, state={"premise": "x"}, kind="reroll", rejected_note="Sam: hold firm.")
    assert "rerolled" in reroll[1]["content"]

    consult = build_gm_messages(**base, state={"premise": "x"}, kind="consult")
    assert "take another look" in consult[1]["content"]

    first_talk_plan = build_gm_messages(**base, state=None, kind="talk_plan", talk="hi", talk_reply="hello")
    assert "session zero" in first_talk_plan[1]["content"]
    assert "you answered them" in first_talk_plan[1]["content"]


def test_a_planless_reply_gets_one_repair_turn():
    from open_webui.utils.game_master import REPAIR_PROMPT, build_repair_messages

    pass_messages = [{"role": "system", "content": "GM"}, {"role": "user", "content": "plan"}]
    repair = build_repair_messages(pass_messages, "Sam is wavering; she should hold firm.")
    assert repair[:2] == pass_messages
    assert repair[2] == {"role": "assistant", "content": "Sam is wavering; she should hold firm."}
    assert repair[3] == {"role": "user", "content": REPAIR_PROMPT}
    # An empty reply is never sent back as an empty assistant turn.
    for nothing in ("", "  \n", None):
        assert build_repair_messages(pass_messages, nothing)[2] == {
            "role": "assistant",
            "content": "(I wrote no plan.)",
        }
    # The recovered plan parses on its own.
    _, plan = parse_gm_reply('<gm_plan>{"note": "Sam: hold firm."}</gm_plan>')
    assert plan == {"note": "Sam: hold firm."}


def test_every_pass_ends_by_restating_the_reply_shape():
    common = dict(
        characters=[], player_character_id="", config={}, chat_instructions="",
        state=None, last_note="", conversation=[],
    )
    turn = build_gm_messages(**common)[1]["content"]
    assert turn.rstrip().endswith("without it nothing you decide reaches the story.")
    talk_plan = build_gm_messages(**common, kind="talk_plan", talk="hi", talk_reply="hello")
    assert talk_plan[1]["content"].rstrip().endswith("reaches the story.")


def test_an_entering_npc_leads_the_notes_as_a_requirement():
    state = {
        "npcs": [
            {"id": "n1", "name": "Marek", "status": "entering", "card": "the landlord's nephew",
             "look": "grey wool overcoat"},
            {"id": "n2", "name": "Ivo", "status": "on_stage", "card": "a buyer"},
        ]
    }
    notes = render_director_notes("Sam: hold your ground.", state)
    body = notes.split("\n\n", 1)[1]
    assert body.startswith("Required in this reply: bring this new character into the scene.")
    assert "- Marek: the landlord's nephew. Looks: grey wool overcoat." in body
    # The requirement comes first, then the GM's note, then who is already present.
    assert body.index("Marek") < body.index("Sam: hold your ground.") < body.index("Ivo")


def test_entering_npcs_arrive_once_a_reply_is_written():
    from open_webui.utils.game_master import settle_entrances

    state = {"npcs": [{"id": "n1", "name": "Marek", "status": "entering"},
                      {"id": "n2", "name": "Ivo", "status": "planned"}]}
    settled = settle_entrances(state)
    assert [n["status"] for n in settled["npcs"]] == ["on_stage", "planned"]
    assert state["npcs"][0]["status"] == "entering"
    assert settle_entrances(None) is None


def test_an_introduce_line_brings_a_planned_npc_in():
    from open_webui.utils.game_master import promote_introduced

    state = {"npcs": [{"id": "n1", "name": "Marek", "status": "planned"},
                      {"id": "n2", "name": "Ivo", "status": "planned"},
                      {"id": "n3", "name": "Nell", "status": "off_stage"}]}
    promote_introduced(
        state,
        "Sam: stall him.\nWorld: Introduce: Marek (n1). He bleeds in through the door. Nell watches.",
    )
    assert [n["status"] for n in state["npcs"]] == ["entering", "planned", "off_stage"]
    # Merely mentioning someone does not bring them in.
    other = {"npcs": [{"id": "n2", "name": "Ivo", "status": "planned"}]}
    assert promote_introduced(other, "Introduce tension. Ivo is mentioned later.")["npcs"][0]["status"] == "planned"


def test_portraits_start_as_soon_as_an_npc_is_entering():
    state = {"npcs": [{"id": "n1", "name": "Marek", "status": "entering", "look": "grey coat"}]}
    assert [n["id"] for n in npcs_needing_portraits(state, {})] == ["n1"]


def test_session_zero_on_an_empty_chat_writes_the_opening():
    from open_webui.utils.game_master import is_opening

    common = dict(
        characters=[{"id": "c1", "name": "Sam", "description": "A courier.", "kind": "character"}],
        player_character_id="",
        config={},
        chat_instructions="",
        last_note="",
    )
    empty = build_gm_messages(**common, state=None, conversation=[], kind="setup")[1]["content"]
    assert "session zero" in empty
    assert "You open it." in empty
    assert '"opening"' in empty

    # Switched on part way through a chat: plan from what is there, no opening.
    started = build_gm_messages(
        **common, state=None, conversation=[{"role": "user", "content": "Hello."}], kind="setup"
    )[1]["content"]
    assert "session zero" in started
    assert "You open it." not in started

    assert is_opening(None, [])
    assert is_opening(None, [{"role": "user", "content": "<think>x</think>"}])
    assert not is_opening({"premise": "x"}, [])


def test_the_opening_card_is_kept_with_the_plan():
    state = apply_plan(None, {"opening": "  Rain drums on the harbour office roof.  ", "update": {}})
    assert state["opening"] == "Rain drums on the harbour office roof."
    # Later plans without an opening leave it alone.
    assert apply_plan(state, {"update": {"premise": "x"}})["opening"] == state["opening"]


def test_a_missing_opening_gets_asked_for_in_the_repair():
    from open_webui.utils.game_master import OPENING_REPAIR, REPAIR_PROMPT, build_repair_messages

    asked = build_repair_messages([], "reasoning", needs_opening=True)[-1]["content"]
    assert asked == REPAIR_PROMPT + OPENING_REPAIR
    assert build_repair_messages([], "reasoning")[-1]["content"] == REPAIR_PROMPT


# --- Story arc ------------------------------------------------------------------


def test_the_arc_merges_by_id_and_keeps_exactly_one_milestone_current():
    from open_webui.utils.game_master import merge_arc

    arc = apply_plan(
        None,
        {
            "update": {
                "arc": {
                    "destination": "Sam must choose between Alex and the family.",
                    "milestones": [
                        {"id": "m1", "beat": "the ledger surfaces"},
                        {"id": "m2", "beat": "the brother returns"},
                    ],
                    "twists": [{"id": "w1", "reveal": "the buyer is the brother", "seeding": "his handwriting"}],
                }
            }
        },
    )["arc"]
    # Nothing marked current: the first one still ahead becomes current.
    assert [m["status"] for m in arc["milestones"]] == ["current", "ahead"]
    assert arc["twists"][0]["status"] == "seeding"

    # Reaching m1 without naming the next: m2 takes over as current.
    arc = merge_arc(arc, {"milestones": [{"id": "m1", "status": "reached"}]})
    assert [m["status"] for m in arc["milestones"]] == ["reached", "current"]
    assert arc["destination"] == "Sam must choose between Alex and the family."

    # Two marked current: the earliest open one wins.
    arc = merge_arc(arc, {"milestones": [{"id": "m3", "beat": "the fire", "status": "current"}]})
    assert [m["status"] for m in arc["milestones"]] == ["reached", "current", "ahead"]


def test_arc_changes_are_described_with_spoilers_covered():
    before = {"arc": {"destination": "a reckoning", "milestones": [{"id": "m1", "beat": "the ledger surfaces", "status": "current"}]}}
    after = {
        "arc": {
            "destination": "a reckoning",
            "milestones": [
                {"id": "m1", "beat": "the ledger surfaces", "status": "reached"},
                {"id": "m2", "beat": "the brother returns", "status": "current"},
            ],
            "twists": [{"id": "w1", "reveal": "the buyer is the brother", "status": "seeding"}],
        }
    }
    lines = {line["text"]: line["spoiler"] for line in describe_changes(before, after)}
    assert lines["Milestone reached: the ledger surfaces"] is False
    assert lines["Milestone planned: the brother returns"] is True
    assert lines["Twist being seeded: the buyer is the brother"] is True
    assert lines.get("Arc heading for: a reckoning") is None
    assert describe_changes({}, {"arc": {"destination": "a reckoning"}}) == [
        {"text": "Arc heading for: a reckoning", "spoiler": True}
    ]


def test_an_arc_pass_asks_for_an_arc_and_repairs_without_one():
    from open_webui.utils.game_master import ARC_REPAIR, REPAIR_PROMPT, build_repair_messages, plan_has_arc

    messages = build_gm_messages(
        characters=[], player_character_id="", config={}, chat_instructions="",
        state={"premise": "x"}, last_note="", conversation=[{"role": "user", "content": "Hi"}], kind="arc",
    )
    assert "no long-range arc yet" in messages[1]["content"]
    assert "Keep an arc" in messages[0]["content"]

    assert not plan_has_arc({"update": {"arc": {"destination": "x"}}})
    assert plan_has_arc({"update": {"arc": {"destination": "x", "milestones": [{"beat": "y"}]}}})
    assert build_repair_messages([], "r", needs_arc=True)[-1]["content"] == REPAIR_PROMPT + ARC_REPAIR


def test_session_zero_now_plans_an_arc():
    setup = build_gm_messages(
        characters=[], player_character_id="", config={}, chat_instructions="",
        state=None, last_note="", conversation=[{"role": "user", "content": "Hi"}],
    )[1]["content"]
    assert "the arc (a destination" in setup


# --- Entrances are settled by position, not only by the next turn pass -----------

from open_webui.utils.game_master import replies_written_under, state_as_of  # noqa: E402

# u1 -> a1 -> u2 -> a2 -> u3, with the second each reply was started in.
STAMPED = {
    "u1": {"id": "u1", "parentId": None, "role": "user", "timestamp": 990},
    "a1": {"id": "a1", "parentId": "u1", "role": "assistant", "timestamp": 1000},
    "u2": {"id": "u2", "parentId": "a1", "role": "user", "timestamp": 1090},
    "a2": {"id": "a2", "parentId": "u2", "role": "assistant", "timestamp": 1100},
    "u3": {"id": "u3", "parentId": "a2", "role": "user", "timestamp": 1190},
}
ARRIVING = {"npcs": [{"id": "n1", "name": "Marek", "status": "entering", "card": "the nephew"}]}


def arrival_at(message_id, entry_message_id, created_at, messages=STAMPED):
    state = state_as_of(ARRIVING, "Sam: hold firm.", messages, message_id, entry_message_id, created_at)
    return state["npcs"][0]["status"], render_director_notes("Sam: hold firm.", state)


def test_an_entrance_is_still_required_in_the_reply_right_after_its_entry():
    # The entry was made after a1; the reply to u2 is the one that brings Marek in.
    status, notes = arrival_at("u2", "a1", 1_050_000)
    assert status == "entering" and "Required in this reply" in notes


def test_an_entrance_is_not_required_twice_when_the_next_pass_never_landed():
    # a2 was written under the entry on a1, and a2's own pass failed or is still
    # running: by the reply to u3, Marek is simply in the scene.
    status, notes = arrival_at("u3", "a1", 1_050_000)
    assert status == "on_stage"
    assert "Required in this reply" not in notes and "NPCs in the scene, played by you" in notes
    # The stored state is never touched.
    assert ARRIVING["npcs"][0]["status"] == "entering"


def test_a_reply_started_before_the_entry_existed_does_not_count_as_the_entrance():
    # The player answered while the pass after a1 was still running, so a2 never saw
    # the requirement: the reply to u3 must still carry it.
    status, notes = arrival_at("u3", "a1", 1_150_000)
    assert status == "entering" and "Required in this reply" in notes
    assert replies_written_under(STAMPED, "u3", "a1", 1_150_000) == 0
    # Within the slack between the browser's clock and the server's, it counts.
    assert replies_written_under(STAMPED, "u3", "a1", 1_101_500) == 1


def test_replies_without_a_usable_timestamp_count_as_written():
    bare = {k: {f: v for f, v in m.items() if f != "timestamp"} for k, m in STAMPED.items()}
    assert replies_written_under(bare, "u3", "a1", 1_150_000) == 1
    odd = {**STAMPED, "a2": {**STAMPED["a2"], "timestamp": "yesterday"}}
    assert replies_written_under(odd, "u3", "a1", 1_150_000) == 1
    assert replies_written_under(None, "u3", "a1", 0) == 0
    assert replies_written_under(STAMPED, None, "a1", 0) == 0


def test_a_message_that_followed_no_notes_does_not_count_as_the_entrance():
    # A scheduled job's answer put into the chat by the server.
    job = {**STAMPED, "a2": {**STAMPED["a2"], "content": "Reminder sent.", "incoming": True}}
    assert replies_written_under(job, "u3", "a1", 1_050_000) == 0
    # A reply that failed before it wrote anything, or wrote only its thinking.
    for content in ("", "<think>Where is Marek?</think>", [{"type": "text", "text": " "}]):
        empty = {**STAMPED, "a2": {**STAMPED["a2"], "content": content}}
        assert replies_written_under(empty, "u3", "a1", 1_050_000) == 0
    written = {**STAMPED, "a2": {**STAMPED["a2"], "content": "The door opens."}}
    assert replies_written_under(written, "u3", "a1", 1_050_000) == 1


def test_the_root_entry_settles_once_the_first_reply_is_written():
    assert arrival_at("u1", "", 500_000)[0] == "entering"
    assert arrival_at("u2", "", 500_000)[0] == "on_stage"
    assert replies_written_under(STAMPED, "u3", "", 500_000) == 2


def test_state_as_of_keeps_the_introduce_fallback_and_can_be_forced():
    planned = {"npcs": [{"id": "n1", "name": "Marek", "status": "planned"}]}
    # A note naming a planned NPC makes them entering; a written reply then settles that.
    assert state_as_of(planned, "Introduce: Marek.", STAMPED, "u2", "a1", 0)["npcs"][0]["status"] == "entering"
    assert state_as_of(planned, "Introduce: Marek.", STAMPED, "u3", "a1", 0)["npcs"][0]["status"] == "on_stage"
    assert state_as_of(planned, "", STAMPED, "u3", "a1", 0)["npcs"][0]["status"] == "planned"
    assert state_as_of(ARRIVING, "", STAMPED, "u2", "a1", 0, force=True)["npcs"][0]["status"] == "on_stage"
    assert planned["npcs"][0]["status"] == "planned"
    assert state_as_of(None, "note", STAMPED, "u3", "a1", 0) is None
    assert state_as_of({}, "note", STAMPED, "u3", "a1", 0) == {}


# --- The "Introduce: name" fallback reads whole names and respects a hold-back ----

import pytest  # noqa: E402

from open_webui.utils.game_master import promote_introduced  # noqa: E402


def introduced(name, note):
    state = {"npcs": [{"id": "n1", "name": name, "status": "planned"}]}
    return promote_introduced(state, note)["npcs"][0]["status"]


@pytest.mark.parametrize(
    "name, note",
    [
        # The name is only part of another word.
        ("Sam", "Introduce the same doubt again."),
        ("Alex", "Introduce the Alexandrian cipher."),
        ("Sam", "Introduce a balsam scent to the room."),
        # The note says not to, or not yet.
        ("Marek", "Do not introduce Marek yet; hold him back until the bank."),
        ("Marek", "Don't introduce Marek."),
        ("Marek", "Don\u2019t introduce Marek."),
        ("Marek", "Never introduce Marek."),
        ("Marek", "Sam must not yet introduce Marek."),
        ("Marek", "Hold off introducing Marek until the vault opens."),
        ("Marek", "Hold off on introducing Marek."),
        ("Marek", "Avoid introducing Marek this scene."),
        ("Marek", "Sam stalls rather than introduce Marek."),
        ("Marek", "Sam stalls instead of introducing Marek."),
        ("Marek", "End the scene without introducing Marek."),
        ("Marek", "Postpone introducing Marek."),
        ("Marek", "Sam is not ready so do not introduce Marek."),
        ("Marek", "Do not let Sam introduce Marek."),
        # Named in a different sentence, or before the word.
        ("Marek", "Introduce tension. Marek is mentioned later."),
        ("Marek", "Marek was introduced last turn."),
    ],
)
def test_a_note_that_does_not_ask_for_the_introduction_leaves_the_npc_planned(name, note):
    assert introduced(name, note) == "planned"


@pytest.mark.parametrize(
    "name, note",
    [
        ("Marek", "Introduce: Marek (n1)."),
        ("Marek", "INTRODUCE MAREK."),
        ("Marek", "Sam: stall him.\nWorld: Introduce: Marek (n1). He bleeds in through the door."),
        ("the stranger", "Now introduce the stranger, at the door."),
        ("Dr. Marek", "Introduce: Dr. Marek, at the door."),
        ("Marek", "Reintroduce Marek at the door."),
        # A hold-back in another sentence or clause is about something else.
        ("Marek", "Do not stall. Introduce Marek now."),
        ("Marek", "Do not let the scene go slack: introduce Marek."),
        ("Marek", "Don't wait, introduce Marek now."),
        ("Marek", "Without delay, introduce Marek."),
        ("Marek", "If Alex does not leave, introduce Marek."),
        ("Marek", "Never introduce Marek before the bank; introduce Marek once they arrive."),
        # A hold-back that is itself called off means: get on with it. The GM is
        # told not to keep postponing an NPC and echoes that in its notes.
        ("Marek", "Do not postpone introducing Marek any longer."),
        ("Marek", "Do not delay introducing Marek."),
        ("Marek", "Don't hold off introducing Marek any longer."),
        ("Marek", "Stop delaying and introduce Marek."),
        ("Marek", "Stop holding off introducing Marek."),
        ("Marek", "Do not forget to introduce Marek."),
        ("Marek", "Don't hesitate to introduce Marek."),
        ("Marek", "Do not fail to introduce Marek."),
        ("Marek", "Do not end the scene without introducing Marek."),
        ("Marek", "Do not let the scene end before you introduce Marek."),
        ("Marek", "Why not introduce Marek now?"),
        ("Marek", "Don't wait any longer - introduce Marek."),
        ("Marek", "If Alex still won't talk then introduce Marek."),
        ("Marek", "This isn't working so introduce Marek to shake things up."),
        ("Marek", "You must not keep postponing and should introduce Marek now."),
    ],
)
def test_a_note_that_asks_for_the_introduction_makes_the_npc_entering(name, note):
    assert introduced(name, note) == "entering"


def test_the_introduce_fallback_only_ever_moves_a_planned_npc():
    state = {
        "npcs": [
            {"id": "n1", "name": "Marek", "status": "off_stage"},
            {"id": "n2", "name": "Sam", "status": "gone"},
            {"id": "n3", "name": "", "status": "planned"},
            "not an npc",
        ]
    }
    promote_introduced(state, "Introduce: Marek and Sam.")
    assert [n["status"] for n in state["npcs"][:3]] == ["off_stage", "gone", "planned"]
    assert promote_introduced({}, "Introduce: Marek.") == {}
    assert promote_introduced({"npcs": []}, None) == {"npcs": []}


# --- A sloppy field in the GM's plan costs that field, not the plan ---------------

from open_webui.utils.game_master import plan_needs_repair  # noqa: E402


@pytest.mark.parametrize(
    "sent, expected",
    [
        ("Keep it light", ["No violence in this chat", "Keep it light"]),
        (["Keep it light", None, 5, "  ", " No spiders "], ["No violence in this chat", "Keep it light", "No spiders"]),
        (5, ["No violence in this chat"]),
        (None, ["No violence in this chat"]),
        ({"a": 1}, ["No violence in this chat"]),
    ],
)
def test_directives_sent_in_the_wrong_shape_never_scatter_letters(sent, expected):
    result = apply_plan(
        {"player_directives": ["No violence in this chat"]},
        {"update": {"player_directives": sent}},
    )
    assert result["player_directives"] == expected


@pytest.mark.parametrize(
    "sent, stored",
    [("Sam", ["Sam"]), (["Sam", None, {"n": 1}, 1, " "], ["Sam"]), (5, []), (None, [])],
)
def test_who_knows_a_secret_is_stored_as_a_list_of_names(sent, stored):
    before = {"secrets": [{"id": "s1", "text": "x", "known_by": []}]}
    after = apply_plan(before, {"update": {"secrets": [{"id": "s1", "known_by": sent}]}})
    assert after["secrets"][0]["known_by"] == stored
    lines = [line["text"] for line in describe_changes(before, after)]
    assert lines == (["Secret now known by Sam: x"] if stored else [])


def test_a_secret_or_npc_that_never_said_who_knows_gains_no_empty_list():
    state = apply_plan(None, {"update": {
        "secrets": [{"id": "s1", "text": "x"}],
        "npcs": [{"id": "n1", "name": "Marek"}, {"id": "n2", "name": "Sam", "knows": "s1"}],
    }})
    assert "known_by" not in state["secrets"][0] and "knows" not in state["npcs"][0]
    assert state["npcs"][1]["knows"] == ["s1"]


@pytest.mark.parametrize("known_by", ["Sam", ["Sam", None], [1], None, {"a": 1}, 5])
def test_the_change_log_reads_secrets_stored_before_names_were_tidied(known_by):
    # Older stored states can hold whatever the model sent.
    before = {"secrets": [{"id": "s1", "text": "x", "known_by": ["Alex"]}]}
    after = {"secrets": [{"id": "s1", "text": "x", "known_by": known_by}]}
    (line,) = describe_changes(before, after)
    assert line["text"] in ("Secret now known by Sam: x", "Secret now known by nobody: x")


def test_infinity_in_a_clock_or_the_tension_is_ignored_not_fatal():
    inf = float("inf")
    plan = {"update": {
        "clocks": [{"id": "c1", "label": "patience", "filled": inf}],
        "tension": {"current": inf, "target": 3},
    }}
    state = apply_plan(None, plan)
    assert (state["clocks"][0]["filled"], state["clocks"][0]["size"]) == (0, 6)
    assert state["tension"] == {"target": 3}
    assert plan_needs_repair(None, {**plan, "note": "x"}) is False


def test_numbers_that_are_not_json_are_read_as_missing():
    raw = (
        '<gm_plan>{"note": "x", "update": {"clocks": [{"id": "c1", "label": "patience", '
        '"filled": Infinity, "size": NaN}], "tension": {"current": 1e999, "target": -Infinity}, '
        '"npcs": [{"id": "n1", "name": "Marek", "height": 1.85, "age": 1e400}]}}</gm_plan>'
    )
    _, plan = parse_gm_reply(raw)
    assert plan["update"]["clocks"][0] == {"id": "c1", "label": "patience", "filled": None, "size": None}
    assert plan["update"]["tension"] == {"current": None, "target": None}
    assert plan["update"]["npcs"][0] == {"id": "n1", "name": "Marek", "height": 1.85, "age": None}
    state = apply_plan(None, plan)
    assert (state["clocks"][0]["filled"], state["clocks"][0]["size"]) == (0, 6)
    assert "tension" not in state
    # What gets stored and sent to the browser must be strict JSON.
    json.dumps([plan, state], allow_nan=False)


@pytest.mark.parametrize(
    "sent, expected",
    [
        ("off stage", "off_stage"),
        ("On_Stage", "on_stage"),
        ("on-stage", "on_stage"),
        (" Gone ", "gone"),
        # Unreadable: they stay where they were.
        ("lurking", "off_stage"),
        (None, "off_stage"),
        (5, "off_stage"),
        (["on_stage"], "off_stage"),
    ],
)
def test_an_npc_status_is_read_leniently_and_never_resets_someone_already_met(sent, expected):
    state = {"npcs": [{"id": "n1", "name": "Marek", "status": "off_stage", "look": "grey coat"}]}
    result = apply_plan(state, {"update": {"npcs": [{"id": "n1", "status": sent}]}})
    assert result["npcs"] == [{"id": "n1", "name": "Marek", "status": expected, "look": "grey coat"}]


def test_a_new_npc_with_an_unreadable_status_waits_in_the_wings():
    result = apply_plan(
        {"npcs": [{"id": "n1", "name": "Marek", "status": "on_stage"}]},
        {"update": {"npcs": [{"id": "n2", "name": "Sam", "status": "lurking"}, {"name": "Alex"}]}},
    )
    assert [n["status"] for n in result["npcs"]] == ["on_stage", "planned", "planned"]


@pytest.mark.parametrize("sent_id", [1, "1", " 1 "])
def test_a_bare_number_for_an_id_updates_that_item_instead_of_adding_a_copy(sent_id):
    state = {"npcs": [{"id": "n1", "name": "Marek", "status": "on_stage"}]}
    result = apply_plan(state, {"update": {"npcs": [{"id": sent_id, "want": "the ledger"}]}})
    assert result["npcs"] == [{"id": "n1", "name": "Marek", "status": "on_stage", "want": "the ledger"}]


def test_an_id_that_matches_nothing_is_taken_as_written_and_an_unusable_one_is_replaced():
    state = {"npcs": [{"id": "n1", "name": "Marek", "status": "on_stage"}]}
    result = apply_plan(state, {"update": {"npcs": [
        {"id": 3, "name": "Sam"}, {"id": True, "name": "Alex"}, {"id": -1, "name": "the porter"},
        {"id": ["n1"], "name": "the clerk"}, {"id": "7", "name": "the guard"},
    ]}})
    assert [n["id"] for n in result["npcs"]] == ["n1", "3", "n2", "n3", "n4", "7"]
    assert all(isinstance(n["id"], str) for n in result["npcs"])


def test_a_gm_that_numbers_its_npcs_is_followed_consistently():
    # Ids written as bare numbers throughout: in the update, the roster and removals.
    first = {
        "note": "x",
        "scene": {"location": "the hall", "npc_ids": [1]},
        "update": {"npcs": [{"id": 1, "name": "Marek", "status": "on_stage"}, {"id": 2, "name": "Sam"}]},
    }
    assert plan_needs_repair(None, first) is False
    state = apply_plan(None, first)
    assert [(n["id"], n["status"]) for n in state["npcs"]] == [("1", "on_stage"), ("2", "planned")]
    assert state["scene"] == {"location": "the hall", "npc_ids": ["1"]}

    second = {
        "note": "x",
        "scene": {"location": "the yard", "npc_ids": ["2", 2]},
        "update": {"npcs": [{"id": 2, "want": "the ledger"}]},
        "remove": {"npcs": [1]},
    }
    assert plan_needs_repair(state, second) is False
    assert apply_plan(state, second)["npcs"] == [
        {"id": "2", "name": "Sam", "status": "on_stage", "want": "the ledger"}
    ]


def test_a_roster_or_removal_by_bare_number_finds_the_prefixed_npc():
    state = {"npcs": [
        {"id": "n1", "name": "Marek", "status": "off_stage"},
        {"id": "n2", "name": "Sam", "status": "on_stage"},
        {"id": "n3", "name": "Alex", "status": "on_stage"},
    ]}
    plan = {"note": "x", "scene": {"location": "the hall", "npc_ids": [1, " n2 "]}, "remove": {"npcs": ["3"]}}
    assert plan_needs_repair(state, plan) is False
    result = apply_plan(state, plan)
    assert [(n["id"], n["status"]) for n in result["npcs"]] == [("n1", "on_stage"), ("n2", "on_stage")]
    assert result["scene"]["npc_ids"] == ["n1", "n2"]
    # A number that names nobody is still an unknown id, and the plan is repaired.
    assert plan_needs_repair(state, {"note": "x", "scene": {"location": "the hall", "npc_ids": [9]}}) is True
    assert plan_needs_repair(state, {"note": "x", "scene": {"location": "the hall", "npc_ids": [True]}}) is True


def test_an_item_stored_under_a_bare_number_is_still_found_by_it():
    # A plan stored before ids were tidied may hold "1"; it must keep updating in place.
    state = {"threads": [{"id": "1", "title": "the ledger", "status": "seeded"}]}
    result = apply_plan(state, {"update": {"threads": [{"id": 1, "status": "rising"}]}})
    assert result["threads"] == [{"id": "1", "title": "the ledger", "status": "rising"}]


JUNK = [None, 5, -1, 1.5, float("inf"), True, "text", "", [], [1], [None], ["a"], {}, {"a": 1},
        [{"id": 5}], [{"id": None}], [[]], {"a": None}, {"a": {"b": [1]}}]
FIELDS = ["premise", "characters", "npcs", "threads", "clocks", "secrets", "player_requests",
          "player_directives", "tension", "arc"]
LIVED_IN = {
    "premise": "A debt comes due.",
    "characters": {"Sam": {"want": "out", "stance": {"leaving": {"position": "no"}}}},
    "npcs": [{"id": "n1", "name": "Marek", "status": "on_stage", "knows": ["s1"]}],
    "threads": [{"id": "t1", "title": "the ledger", "status": "rising"}],
    "clocks": [{"id": "c1", "label": "patience", "filled": 2, "size": 6}],
    "secrets": [{"id": "s1", "text": "x", "known_by": ["Sam"]}],
    "player_requests": [{"id": "r1", "text": "a rival", "status": "planned"}],
    "player_directives": ["No spiders"],
    "tension": {"current": 3, "target": 5},
    "arc": {"destination": "a reckoning", "milestones": [{"id": "m1", "beat": "b", "status": "current"}]},
    "scene": {"location": "the hall", "npc_ids": ["n1"]},
}


@pytest.mark.parametrize("field", FIELDS)
def test_no_junk_value_in_a_plan_can_raise(field):
    for state in (None, LIVED_IN):
        for junk in JUNK:
            wrapped = [
                {"update": {field: junk}},
                {"remove": {field: junk}, "scene": junk, "observations": junk, "opening": junk},
                {"update": junk, "remove": junk, "note": junk},
            ]
            if field in ("npcs", "threads", "clocks", "secrets", "player_requests"):
                # The same junk as each property of one item.
                wrapped += [{"update": {field: [{"id": "x1", key: junk}]}}
                            for key in ("id", "name", "status", "filled", "size", "knows", "known_by", "text")]
            if field == "arc":
                wrapped += [{"update": {"arc": {key: junk}}} for key in ("destination", "milestones", "twists")]
            if field == "characters":
                wrapped += [{"update": {"characters": {"Sam": junk}}},
                            {"update": {"characters": {"Sam": {"stance": junk}}}},
                            {"update": {"characters": {"Sam": {"stance": {"leaving": junk}}}}}]
            for plan in wrapped:
                after = apply_plan(state, plan)
                plan_needs_repair(state, plan)
                describe_changes(state, after)
                render_director_notes("note", after)
                # Whatever came in, the stored shapes hold.
                assert all(isinstance(n["id"], str) and n["status"] for n in after.get("npcs", []))
                assert all(isinstance(d, str) for d in after.get("player_directives", []))
                assert all(isinstance(s.get("known_by", []), list) for s in after.get("secrets", []))
    assert LIVED_IN["npcs"][0]["status"] == "on_stage"


# --- What the provider said, as a line a person can read ---------------------------

from open_webui.utils.game_master import _reply_parts  # noqa: E402


class HttpError:
    """Shaped like the response object Open WebUI returns for a provider's HTTP error."""

    def __init__(self, status_code, body):
        self.status_code = status_code
        self.body = body.encode() if isinstance(body, str) else body


def reply_error(response):
    with pytest.raises(ValueError) as raised:
        _reply_parts(response)
    return str(raised.value)


@pytest.mark.parametrize(
    "response, message",
    [
        (HttpError(429, '{"error": {"message": "Rate limit exceeded", "code": 429}}'),
         "GM model error (429): Rate limit exceeded"),
        (HttpError(402, '{"error": {"message": " Insufficient credits ", "metadata": {}}}'),
         "GM model error (402): Insufficient credits"),
        (HttpError(400, '{"detail": "Model not found"}'), "GM model error (400): Model not found"),
        (HttpError(400, '{"error": "context length exceeded"}'),
         "GM model error (400): context length exceeded"),
        (HttpError(502, "Bad gateway\n"), "GM model error (502): Bad gateway"),
        (HttpError(500, ""), "GM model error (500): no details given"),
        (HttpError(500, b"\xff\xfe"), "GM model error (500): \ufffd\ufffd"),
        (HttpError(503, '{"code": 503}'), 'GM model error (503): {"code": 503}'),
        (HttpError(None, '["odd"]'), 'GM model error: ["odd"]'),
        ({"error": {"message": "Rate limit exceeded"}}, "GM model error: Rate limit exceeded"),
        ({"error": "overloaded"}, "GM model error: overloaded"),
        ({"detail": "Model not found"}, "GM model error: Model not found"),
        ({"choices": []}, "GM model returned no choices"),
        ({"choices": "none"}, "GM model returned no choices"),
        ({}, "GM model returned no choices"),
    ],
)
def test_a_refused_call_is_reported_in_the_providers_own_words(response, message):
    assert reply_error(response) == message


def test_a_real_error_response_object_is_read_not_printed_as_an_address():
    responses = pytest.importorskip("starlette.responses")
    refused = responses.JSONResponse(
        status_code=402, content={"error": {"message": "Insufficient credits", "code": 402}}
    )
    assert reply_error(refused) == "GM model error (402): Insufficient credits"
    plain = responses.PlainTextResponse(status_code=504, content="Gateway timeout")
    assert reply_error(plain) == "GM model error (504): Gateway timeout"
    # Anything else is still named for what it is, cut short.
    assert reply_error(object()).startswith("Unexpected GM response: <object object at")
    assert reply_error(None) == "Unexpected GM response: None"


def test_a_long_provider_error_is_cut_to_a_readable_length():
    message = reply_error(HttpError(400, '{"error": {"message": "' + "x" * 5000 + '"}}'))
    assert len(message) == len("GM model error (400): ") + 500


def completion(**message):
    return {"choices": [{"message": message}], "usage": {"total_tokens": 12}}


def test_a_normal_reply_is_split_into_content_reasoning_and_tokens():
    assert _reply_parts(completion(content="plan", reasoning="thought")) == ("plan", "thought", 12)
    assert _reply_parts(completion(content="plan", reasoning_content="deep")) == ("plan", "deep", 12)
    assert _reply_parts(completion(content="<think>a</think>b<THINK>c</THINK>")) == ("b", "a\n\nc", 12)
    assert _reply_parts(completion(content="<think>a</think>b", reasoning="r")) == ("b", "r\n\na", 12)
    assert _reply_parts({"choices": [{"message": {"content": "x"}}]}) == ("x", "", 0)


@pytest.mark.parametrize(
    "response, expected",
    [
        # Reasoning in a shape that is not text, next to a <think> block.
        (completion(content="<think>a</think>b", reasoning=[{"text": "x"}]), ("b", "a", 12)),
        (completion(content="b", reasoning={"summary": "x"}), ("b", "", 12)),
        # Content given as parts.
        (completion(content=[{"type": "text", "text": "hel"}, {"type": "image"}, "x",
                             {"type": "text", "text": "lo"}]), ("hello", "", 12)),
        # A model that spent its whole budget thinking.
        (completion(content=None, reasoning="long thoughts"), ("", "long thoughts", 12)),
        (completion(content=5), ("", "", 12)),
        ({"choices": [{"message": None}]}, ("", "", 0)),
        ({"choices": ["odd"]}, ("", "", 0)),
        ({"choices": [{"message": {"content": "x"}}], "usage": "n/a"}, ("x", "", 0)),
        ({"choices": [{"message": {"content": "x"}}], "usage": {"total_tokens": "many"}}, ("x", "", 0)),
        ({"choices": [{"message": {"content": "x"}}], "usage": {"total_tokens": 7.0}}, ("x", "", 7)),
        ({"choices": [{"message": {"content": "x"}}], "usage": {"total_tokens": -3}}, ("x", "", 0)),
        ({"choices": [{"message": {"content": "x"}}], "usage": {"total_tokens": float("nan")}}, ("x", "", 0)),
    ],
)
def test_an_oddly_shaped_reply_is_read_as_far_as_it_can_be(response, expected):
    assert _reply_parts(response) == expected


# --- A renamed NPC keeps their portrait ---------------------------------------------

from open_webui.utils.game_master import renamed_npcs  # noqa: E402


def test_only_a_change_of_name_with_the_same_look_is_a_rename():
    before = {"npcs": [
        {"id": "n1", "name": "the hooded stranger", "look": "grey coat"},
        {"id": "n2", "name": "Sam", "look": "red scarf"},
        {"id": "n3", "name": "Alex", "look": "tall"},
        {"id": "n4", "name": "", "look": "bald"},
    ]}
    after = {"npcs": [
        {"id": "n1", "name": "Marek", "look": " grey coat "},
        # A new look under an old id is someone else.
        {"id": "n2", "name": "the clerk", "look": "blue cap"},
        {"id": "n3", "name": "Alex", "look": "tall"},
        {"id": "n4", "name": "the porter", "look": "bald"},
        {"id": "n5", "name": "the guard", "look": "armour"},
    ]}
    assert renamed_npcs(before, after) == {"n1": ("the hooded stranger", "Marek")}
    assert renamed_npcs(None, after) == {} and renamed_npcs(before, None) == {}
    assert renamed_npcs({"npcs": "odd"}, {"npcs": [None, 5]}) == {}


# --- Plans stored by earlier versions keep loading ----------------------------------

import copy  # noqa: E402
import json  # noqa: E402

# As earlier versions could store it: no scene, arc or opening yet, names and ids
# kept exactly as the model sent them (a bare string for a list, a null among the
# names, an id that is only a number).
OLD_STATE = {
    "premise": "A debt comes due.",
    "characters": {
        "Sam": {"want": "out of the city", "stance": {"leaving": {"position": "no", "price": "the truth"}}},
    },
    "npcs": [
        {"id": "n1", "name": "Marek", "status": "on_stage", "card": "the nephew", "look": "grey coat",
         "knows": "s1"},
        {"id": "n2", "name": "the clerk", "status": "entering", "card": "a witness", "look": "blue cap"},
        {"id": "3", "name": "the porter", "status": "planned"},
        {"id": "n4", "name": "the guard", "status": "gone", "knows": ["s1", None]},
    ],
    "threads": [{"id": "1", "title": "the ledger", "status": "rising", "next_beat": "it surfaces"}],
    "clocks": [{"id": "c1", "label": "patience", "filled": 2, "size": 6}],
    "secrets": [
        {"id": "s1", "text": "Sam has the key", "known_by": "Sam"},
        {"id": "s2", "text": "the ledger is forged", "known_by": ["Marek", None]},
        {"id": "s3", "text": "nobody knows this"},
    ],
    "player_requests": [{"id": "r1", "text": "a rival", "status": "planned"}],
    "player_directives": ["No spiders"],
    "tension": {"current": 3, "target": 5},
}
OLDEST_STATE = {"premise": "A debt comes due.", "npcs": [{"id": "n1", "name": "Marek", "status": "on_stage"}]}


@pytest.mark.parametrize("stored", [OLD_STATE, OLDEST_STATE, {}])
def test_a_stored_plan_is_read_and_shown_to_the_gm_exactly_as_it_was_saved(stored):
    before = copy.deepcopy(stored)
    messages = build_gm_messages(
        characters=[], player_character_id="", config={}, chat_instructions="",
        state=stored, last_note="Sam: hold firm.", conversation=[{"role": "user", "content": "Hi"}],
    )
    if stored:
        assert json.dumps(stored, ensure_ascii=False, indent=1) in messages[1]["content"]
    render_director_notes("Sam: hold firm.", stored)
    state_as_of(stored, "Sam: hold firm.", STAMPED, "u3", "a1", 0)
    scene_npcs(stored, {})
    npcs_needing_portraits(stored, {})
    renamed_npcs(stored, stored)
    describe_changes(stored, stored)
    assert stored == before


def test_the_next_plan_on_an_old_state_keeps_everything_it_does_not_mention():
    plan = {
        "note": "Sam: hold firm.",
        "scene": {"location": "the hall", "npc_ids": ["n1"]},
        "update": {"threads": [{"id": 1, "status": "climax"}], "npcs": [{"id": 3, "want": "a tip"}]},
    }
    assert plan_needs_repair(OLD_STATE, plan) is False
    result = apply_plan(OLD_STATE, plan)

    # Items stored under a bare number are still found by it, and keep that id.
    assert result["threads"] == [{**OLD_STATE["threads"][0], "status": "climax"}]
    assert result["npcs"][2] == {**OLD_STATE["npcs"][2], "want": "a tip"}
    assert [n["id"] for n in result["npcs"]] == ["n1", "n2", "3", "n4"]
    assert [n["status"] for n in result["npcs"]] == ["on_stage", "entering", "planned", "gone"]
    # Names kept as one string or with nulls are tidied into lists; nothing is lost.
    assert [n.get("knows") for n in result["npcs"]] == [["s1"], None, None, ["s1"]]
    assert [s.get("known_by") for s in result["secrets"]] == [["Sam"], ["Marek"], None]
    for key in ("premise", "characters", "clocks", "player_requests", "player_directives", "tension"):
        assert result[key] == OLD_STATE[key]
    assert result["scene"] == {"location": "the hall", "npc_ids": ["n1"]}
    assert "arc" not in result and "opening" not in result

    lines = [line["text"] for line in describe_changes(OLD_STATE, result)]
    assert "Thread 'the ledger': rising → climax" in lines
    notes = render_director_notes(plan["note"], result)
    assert "Required in this reply" in notes and "the clerk: a witness." in notes
