"""NPC presence is relative to the player's current scene, not their old room."""

import copy

import pytest

from open_webui.utils.game_master import (
    apply_plan,
    build_gm_messages,
    describe_changes,
    plan_needs_repair,
    render_director_notes,
    scene_npcs,
)


STATE = {
    "scene": {"location": "the sitting room", "npc_ids": ["n1", "n2", "n3"]},
    "npcs": [
        {"id": "n1", "name": "Marek", "status": "on_stage", "look": "grey coat"},
        {"id": "n2", "name": "Nell", "status": "on_stage", "look": "red scarf"},
        {"id": "n3", "name": "Ivo", "status": "on_stage", "look": "blue cap"},
        {"id": "n4", "name": "Rook", "status": "entering", "look": "bald"},
        {"id": "n5", "name": "Nina", "status": "planned", "look": "dark curls"},
    ],
}


def statuses(state):
    return {npc["name"]: npc["status"] for npc in state["npcs"]}


def test_player_leaving_alone_marks_everyone_left_behind_off_stage_without_explicit_updates():
    before = copy.deepcopy(STATE)
    result = apply_plan(STATE, {"scene": {"location": "the corridor", "npc_ids": []}})

    assert statuses(result) == {
        "Marek": "off_stage", "Nell": "off_stage", "Ivo": "off_stage",
        "Rook": "entering", "Nina": "planned",
    }
    assert result["scene"] == {"location": "the corridor", "npc_ids": []}
    assert result["npcs"][0]["look"] == "grey coat"
    assert STATE == before
    notes = render_director_notes("Continue in the corridor.", result)
    assert "NPCs in the scene, played by you" not in notes
    lines = [change["text"] for change in describe_changes(STATE, result)]
    assert "Marek: on stage → off stage" in lines


def test_companion_who_follows_stays_present_while_the_rest_are_left_behind():
    result = apply_plan(STATE, {"scene": {"location": "outside", "npc_ids": ["n2"]}})
    assert statuses(result)["Nell"] == "on_stage"
    assert statuses(result)["Marek"] == "off_stage"
    assert statuses(result)["Ivo"] == "off_stage"
    assert [npc["name"] for npc in scene_npcs(result, {})] == ["Nell", "Rook"]


def test_silent_npcs_stay_present_when_location_and_full_roster_are_unchanged():
    result = apply_plan(STATE, {"scene": STATE["scene"]})
    assert statuses(result) == statuses(STATE)


def test_returning_to_the_room_restores_its_cast_without_recreating_them():
    away = apply_plan(STATE, {"scene": {"location": "the corridor", "npc_ids": []}})
    returned = apply_plan(away, {"scene": STATE["scene"]})
    assert returned["npcs"] == STATE["npcs"]


def test_current_roster_overrides_a_stale_on_stage_patch():
    result = apply_plan(STATE, {
        "scene": {"location": "the corridor", "npc_ids": []},
        "update": {"npcs": [{"id": "n1", "status": "on_stage", "want": "finish tea"}]},
    })
    assert statuses(result)["Marek"] == "off_stage"
    assert result["npcs"][0]["want"] == "finish tea"


def test_current_roster_can_include_an_npc_added_in_this_plan():
    plan = {
        "scene": {"location": "the corridor", "npc_ids": ["n6"]},
        "update": {"npcs": [{"id": "n6", "name": "Otto", "status": "on_stage"}]},
    }
    assert plan_needs_repair(STATE, plan) is False
    result = apply_plan(STATE, plan)
    assert statuses(result)["Otto"] == "on_stage"
    assert statuses(result)["Marek"] == "off_stage"


@pytest.mark.parametrize("snapshot", [
    None, {}, {"location": "corridor"}, {"location": "", "npc_ids": []},
    {"location": "corridor", "npc_ids": "n2"},
    {"location": "corridor", "npc_ids": [None]},
    {"location": "corridor", "npc_ids": ["unknown"]},
])
def test_missing_or_invalid_roster_needs_repair_and_cannot_clear_existing_presence(snapshot):
    plan = {"scene": snapshot, "note": "Keep going."}
    assert plan_needs_repair(STATE, plan) is True
    assert statuses(apply_plan(STATE, plan)) == statuses(STATE)


def test_no_npcs_means_no_presence_roster_is_needed_for_older_plans():
    assert plan_needs_repair({}, {"note": "Keep going."}) is False
    assert plan_needs_repair({}, None) is True


def test_gm_is_asked_for_player_location_and_a_complete_roster_after_walking_out():
    messages = build_gm_messages(
        characters=[{"id": "player", "name": "Sam", "kind": "character"}],
        player_character_id="player", config={}, chat_instructions="", state=STATE,
        last_note="", conversation=[
            {"role": "user", "content": "I walk out of the room, leaving them to their tea."},
            {"role": "assistant", "content": "You are alone in the corridor."},
        ],
    )
    assert "[Player (Sam)]" in messages[1]["content"]
    assert "complete npc_ids roster there now" in messages[1]["content"]
    assert '"scene" is a complete current snapshot, not a patch' in messages[0]["content"]
    assert "even though they have not moved" in messages[0]["content"]
    assert "Do not assume they follow" in render_director_notes("", STATE)


# --- At the limit, whoever is in the scene is the last to go ----------------------


def crowd(count, status="off_stage", **overrides):
    """NPCs n1..n<count>, all with one status except those named in overrides."""
    return {"npcs": [
        {"id": f"n{i}", "name": f"Guest {i}", "status": overrides.get(f"n{i}", status)}
        for i in range(1, count + 1)
    ]}


def ids(state):
    return [npc["id"] for npc in state["npcs"]]


def test_a_new_npc_at_the_limit_does_not_push_out_someone_in_the_scene():
    state = crowd(20, n1="on_stage")
    plan = {
        "note": "Keep going.",
        "scene": {"location": "the hall", "npc_ids": ["n1"]},
        "update": {"npcs": [{"id": "n21", "name": "Marek", "status": "planned"}]},
    }
    # Dropping n1, the oldest, used to leave the roster naming nobody known, so the
    # plan was rejected, and so was every later plan that added someone.
    assert plan_needs_repair(state, plan) is False
    result = apply_plan(state, plan)
    assert ids(result) == ["n1"] + [f"n{i}" for i in range(3, 22)]
    assert result["npcs"][0]["status"] == "on_stage" and result["scene"]["npc_ids"] == ["n1"]
    assert "NPC dropped: Guest 2" in [c["text"] for c in describe_changes(state, result)]
    assert len(state["npcs"]) == 20


def test_someone_arriving_is_spared_as_well_and_the_oldest_of_the_rest_goes():
    state = crowd(20, n1="entering", n2="on_stage", n3="gone")
    plan = {
        "scene": {"location": "the hall", "npc_ids": ["n2"]},
        "update": {"npcs": [{"name": "Marek"}, {"name": "Sam"}]},
    }
    result = apply_plan(state, plan)
    # n3 and n4 are simply the oldest not present: the order of going is unchanged.
    assert ids(result) == ["n1", "n2"] + [f"n{i}" for i in range(5, 23)]


def test_an_npc_removed_in_the_same_plan_makes_room_for_the_new_one():
    state = crowd(20)
    plan = {"update": {"npcs": [{"name": "Marek"}]}, "remove": {"npcs": ["n7"]}}
    result = apply_plan(state, plan)
    assert len(result["npcs"]) == 20 and "n1" in ids(result) and "n7" not in ids(result)
    assert result["npcs"][-1] == {"name": "Marek", "id": "n21", "status": "planned"}


def test_the_limit_still_holds_when_everyone_is_in_the_scene():
    state = crowd(20, status="on_stage")
    roster = [f"n{i}" for i in range(1, 22)]
    plan = {
        "scene": {"location": "the hall", "npc_ids": roster},
        "update": {"npcs": [{"id": "n21", "name": "Marek", "status": "on_stage"}]},
    }
    assert ids(apply_plan(state, plan)) == roster[1:]
    # The roster then names someone who is gone, so that plan is repaired, as before.
    assert plan_needs_repair(state, plan) is True


def test_under_the_limit_nothing_is_reordered_or_dropped():
    state = crowd(19, n1="gone")
    result = apply_plan(state, {"update": {"npcs": [{"name": "Marek"}]}})
    assert ids(result) == [f"n{i}" for i in range(1, 21)]


def test_other_lists_still_drop_their_oldest_at_the_limit():
    state = {"threads": [{"id": f"t{i}", "title": f"thread {i}", "status": "rising"} for i in range(1, 11)]}
    result = apply_plan(state, {"update": {"threads": [{"title": "a rival"}]}})
    assert [t["id"] for t in result["threads"]] == [f"t{i}" for i in range(2, 12)]


def test_a_new_milestone_at_the_limit_does_not_push_out_the_current_one():
    from open_webui.utils.game_master import ARC_MILESTONES, merge_arc

    arc = {"destination": "a reckoning", "milestones": [
        {"id": f"m{i}", "beat": f"beat {i}", "status": "current" if i == 1 else "ahead"}
        for i in range(1, ARC_MILESTONES + 1)
    ]}
    merged = merge_arc(arc, {"milestones": [{"id": "m9", "beat": "the fire"}]})
    assert [m["id"] for m in merged["milestones"]] == ["m1", "m3", "m4", "m5", "m6", "m7", "m8", "m9"]
    assert [m["status"] for m in merged["milestones"]].count("current") == 1
    assert merged["milestones"][0]["status"] == "current"

    # With the oldest ones reached, they go first, exactly as before.
    arc["milestones"][0]["status"], arc["milestones"][1]["status"] = "reached", "current"
    merged = merge_arc(arc, {"milestones": [{"id": "m9", "beat": "the fire"}]})
    assert [m["id"] for m in merged["milestones"]] == [f"m{i}" for i in range(2, 10)]
    assert len(arc["milestones"]) == ARC_MILESTONES
