"""Which chats are private, for work mode.

The browser does the hiding: it loads these ids at start, again when the page
wakes or reconnects, and is told about each change, and it leaves matching chats
out of every list while the user's hidePrivate setting is on. Characters carry their
own `private` flag on `video_character` instead, since that table is the fork's.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from open_webui.models.chats import Chats
from open_webui.models.private_chats import PrivateChats
from open_webui.socket.main import get_event_emitter
from open_webui.utils.auth import get_verified_user

log = logging.getLogger(__name__)
router = APIRouter()


@router.get("/chats")
async def list_private_chats(user=Depends(get_verified_user)) -> list[str]:
    return PrivateChats.get_chat_ids(user.id)


class PrivateChatForm(BaseModel):
    private: bool


@router.post("/chats/{chat_id}")
async def set_chat_private(
    chat_id: str,
    form_data: PrivateChatForm,
    user=Depends(get_verified_user),
):
    if not Chats.get_chat_by_id_and_user_id(chat_id, user.id):
        raise HTTPException(status_code=404, detail="Chat not found")
    PrivateChats.set_private(user.id, chat_id, form_data.private)

    # Tell the user's other open pages, so a chat marked on the phone is hidden on a
    # desktop already in work mode. The event carries the id and the flag, no title.
    try:
        emit = get_event_emitter(
            {"user_id": user.id, "chat_id": chat_id, "message_id": None}, False
        )
        await emit({"type": "chat:private", "data": {"private": form_data.private}})
    except Exception as e:
        # The mark is saved; other pages catch up on their next refresh.
        log.warning(f"Could not announce the private change: {e}")

    return {"private": form_data.private}
