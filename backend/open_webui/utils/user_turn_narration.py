"""Have a reply open by writing the user's own turn into the scene.

A roleplay reply normally picks up after the user's message: they type "I look at
her and say hello" and the reply starts with her reaction. With this switched on for
a chat, the reply first tells the user's turn as part of the story, with a little
more clarity than they typed, and then carries on as it always does.
"""

import logging
from typing import Any, Optional

from open_webui.utils.misc import add_or_update_user_message, get_last_user_message

log = logging.getLogger(__name__)

# Carried in the chat's params, like the chat instructions, so the choice stays with
# the chat. Stripped before the request reaches the provider.
NARRATE_USER_TURN_PARAM = "narrate_user_turn"


def get_stored_narrate_user_turn(chat: Any) -> bool:
    """Read the switch saved on a chat record, for callers that send no params."""
    content = getattr(chat, "chat", None)
    if not isinstance(content, dict):
        return False
    params = content.get("params")
    if not isinstance(params, dict):
        return False
    return params.get(NARRATE_USER_TURN_PARAM) is True


def get_player_character_name(user_id: str, chat_id: str) -> str:
    """The character the user marked as their own in the Game Master panel, if any.

    Never raises: without a name the note falls back to the one the story uses, which
    is better than losing the narration over a failed lookup.
    """
    try:
        from open_webui.models.game_master import GameMaster
        from open_webui.models.video_characters import VideoCharacters

        session = GameMaster.get_session(user_id, chat_id)
        player_id = session.config.get("player_character_id") if session else ""
        if not player_id:
            return ""
        for character in VideoCharacters.get_for_chat(user_id, chat_id):
            if character.id == player_id:
                return (character.name or "").strip()
    except Exception:
        log.exception("Could not look up the user's own character for turn narration")
    return ""


def build_user_turn_narration_note(player_name: Optional[str] = None) -> str:
    """The out-of-character line asking for the user's turn to be told in the scene.

    Sent with every message rather than once in the system prompt: a long chat is
    full of replies that start with the other character's reaction, and the model
    follows that pattern over standing guidance unless it is told again each turn.
    """
    name = player_name.strip() if isinstance(player_name, str) else ""
    if name:
        naming = f"in the third person as {name}"
        who = name
    else:
        naming = (
            "in the third person under the name the story already uses for their "
            'character (if it has never named them, narrate them as "you" instead)'
        )
        who = "them"
    return (
        # The append helper adds one newline; this makes it a blank line.
        "\n(OOC: The user wants their own turn written into the scene. Open this "
        f"reply by telling the message above as narration, {naming}, in the story's "
        "own narrative voice: what they do and say, before anyone responds to it. Give "
        "it a little more clarity and colour than they typed, such as the manner, tone "
        "of voice or body language that fits how they wrote it, but stay faithful to "
        "it: keep the sense of anything they say, and add no new actions, lines, "
        f"thoughts or decisions for {who}. Keep it in proportion to what they wrote, a "
        "sentence or two for a short message. Then carry straight on with the scene "
        "and the other characters' responses exactly as you normally would, referring "
        f"to {who} the same way throughout, so the reply reads as one continuous "
        "passage rather than a recap followed by an answer. Leave out anything in the "
        "message that is out of character, such as (( )) asides or instructions to "
        "you; if the whole message is out of character, answer it normally. Do not "
        "reply to or mention this note.)"
    )


def inject_user_turn_narration(
    messages: list[dict], player_name: Optional[str] = None
) -> list[dict]:
    """Append the note to the latest user message, unsaved and unseen.

    Only when the user has just spoken: continuing an unfinished reply has no new
    turn to tell, and a message with no text (an attachment alone) has nothing to
    narrate.
    """
    if not messages or messages[-1].get("role") != "user":
        return messages
    if not (get_last_user_message(messages) or "").strip():
        return messages
    return add_or_update_user_message(
        build_user_turn_narration_note(player_name), messages, append=True
    )
