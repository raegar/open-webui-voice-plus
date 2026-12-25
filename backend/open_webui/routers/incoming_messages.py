"""Lets an agent the user runs send them a message without being asked first.

The caller signs in with the user's own API key, so a message can only ever land
in that user's chats. Open pages are told over the socket.
"""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from open_webui.models.chat_messages import ChatMessages
from open_webui.models.chats import ChatForm, Chats
from open_webui.models.private_chats import PrivateChats
from open_webui.socket.main import get_event_emitter
from open_webui.tasks import has_active_tasks
from open_webui.utils.auth import get_verified_user
from open_webui.utils.incoming_messages import append_message, build_message

log = logging.getLogger(__name__)
router = APIRouter()


class IncomingMessageForm(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)
    model: str = Field(min_length=1)
    model_name: Optional[str] = None
    title: str = "New messages"
    # The chat to continue. A new one is started if it is missing, deleted or archived.
    chat_id: Optional[str] = None


class IncomingMessageResponse(BaseModel):
    chat_id: str
    message_id: str
    created: bool


async def _carry_private_mark(user_id: str, old_chat_id: str, new_chat_id: str) -> None:
    """Mark a chat started in place of a private one as private too.

    The agent keeps sending to the id it knows. Once that chat is archived or
    deleted its messages land in a new chat, which work mode would otherwise
    show and announce. Open pages are told before the message is announced.
    """
    try:
        if old_chat_id not in PrivateChats.get_chat_ids(user_id):
            return
        PrivateChats.set_private(user_id, new_chat_id, True)
        emit = get_event_emitter(
            {"user_id": user_id, "chat_id": new_chat_id, "message_id": None}, False
        )
        await emit({"type": "chat:private", "data": {"private": True}})
    except Exception as e:
        log.warning(f"Could not carry the private mark to the new chat: {e}")


@router.post("/", response_model=IncomingMessageResponse)
async def receive_message(
    request: Request, form_data: IncomingMessageForm, user=Depends(get_verified_user)
):
    content = form_data.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="The message is empty")

    if form_data.chat_id and await has_active_tasks(
        request.app.state.redis, form_data.chat_id
    ):
        # A reply is being written; saving now would race with it.
        raise HTTPException(status_code=409, detail="The chat is busy, try again shortly")

    # From here to the save there is no await, so two calls cannot interleave.
    message = build_message(content, form_data.model, form_data.model_name)
    chat = (
        Chats.get_chat_by_id_and_user_id(form_data.chat_id, user.id)
        if form_data.chat_id
        else None
    )
    created = chat is None or chat.archived

    if created:
        body = append_message(
            {
                "title": form_data.title,
                "models": [form_data.model],
                "params": {},
                "files": [],
                "tags": [],
            },
            message,
        )
        saved = Chats.insert_new_chat(user.id, ChatForm(chat=body))
    else:
        saved = Chats.update_chat_by_id(chat.id, append_message(chat.chat, message))

    if not saved:
        raise HTTPException(status_code=500, detail="The message could not be saved")

    if not created:  # insert_new_chat already does this for a new chat
        try:
            ChatMessages.upsert_message(
                message_id=message["id"],
                chat_id=saved.id,
                user_id=user.id,
                data=message,
            )
        except Exception as e:
            log.warning(f"Failed to write to chat_message table: {e}")

    if created and form_data.chat_id:
        await _carry_private_mark(user.id, form_data.chat_id, saved.id)

    emit = get_event_emitter(
        {"user_id": user.id, "chat_id": saved.id, "message_id": message["id"]}, False
    )
    await emit(
        {
            "type": "chat:message:incoming",
            "data": {"done": True, "content": content, "title": saved.title},
        }
    )

    return IncomingMessageResponse(
        chat_id=saved.id, message_id=message["id"], created=created
    )
