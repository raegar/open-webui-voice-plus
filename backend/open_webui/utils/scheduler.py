import asyncio
import json
import logging
from datetime import datetime

from fastapi import HTTPException
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import StreamingResponse

from open_webui.models.chat_messages import ChatMessages
from open_webui.models.chats import Chats
from open_webui.models.scheduled_jobs import ScheduledJobModel, ScheduledJobs
from open_webui.models.users import Users
from open_webui.socket.main import get_event_emitter
from open_webui.tasks import has_active_tasks
from open_webui.utils.incoming_messages import (
    append_exchange,
    branch_to,
    build_reply_placeholder,
    build_user_message,
    heal_chain,
    settle_reply,
    usable_leaf_id,
)

log = logging.getLogger(__name__)

# How long a run waits for a reply that is being written in its chat, and how
# often it looks again.
BUSY_WAIT_SECONDS = 300
BUSY_POLL_SECONDS = 5
# No provider timeout is configured here, so without a limit a hung call would
# never end.
RUN_TIMEOUT_SECONDS = 1800
# The toast shows a preview; the page loads the full text from the saved chat.
ANNOUNCE_PREVIEW_CHARS = 2000


# Jobs in flight, by id, so one job is never started twice at once, and their
# tasks, because asyncio itself only holds tasks weakly.
_running: set[str] = set()
_tasks: set[asyncio.Task] = set()
# One run at a time per chat: a second job for the same chat waits and then
# continues after the first one's reply instead of beside it.
_chat_locks: dict[str, asyncio.Lock] = {}


def start_job(app, job: ScheduledJobModel) -> bool:
    """Start a job in the background unless it is already running."""
    if job.id in _running:
        return False
    _running.add(job.id)
    task = asyncio.create_task(run_scheduled_job(app, job))
    _tasks.add(task)

    def _done(finished, job_id=job.id):
        _tasks.discard(finished)
        _running.discard(job_id)

    task.add_done_callback(_done)
    return True


async def scheduler_loop(app):
    """Background task that fires due scheduled jobs once per minute."""
    log.info("Scheduled job runner started")
    while True:
        now = datetime.now()
        sleep_secs = 60 - now.second - now.microsecond / 1_000_000
        await asyncio.sleep(sleep_secs)

        now = datetime.now()
        try:
            due = ScheduledJobs.get_due_jobs(now.hour, now.minute, now.weekday())
            for job in due:
                if start_job(app, job):
                    log.info("Firing scheduled job %s", job.id)
                else:
                    log.warning("Scheduled job %s is still running; not started again", job.id)
        except Exception as e:
            log.exception(f"Scheduler error: {e}")


async def run_scheduled_job(app, job: ScheduledJobModel):
    """Run one scheduled job: add its prompt to the chat and save the model's reply."""
    try:
        async with _chat_locks.setdefault(job.chat_id, asyncio.Lock()):
            await _run(app, job)
    except Exception:
        log.exception("Scheduled job %s failed", job.id)
    finally:
        ScheduledJobs.set_last_run(job.id)


async def _run(app, job: ScheduledJobModel) -> None:
    user = Users.get_user_by_id(job.user_id)
    if not user:
        log.warning("Scheduled job %s: user %s not found", job.id, job.user_id)
        return

    # A reply being written in this chat must finish first: its half-written
    # message would otherwise be taken for the end of the conversation.
    if not await _wait_until_idle(app, job.chat_id):
        log.warning("Scheduled job %s skipped: its chat stayed busy", job.id)
        return

    # From this read to the save there is no await, so nothing else can write
    # to the chat in between.
    chat = Chats.get_chat_by_id_and_user_id(job.chat_id, job.user_id)
    if not chat:
        log.warning("Scheduled job %s: chat %s not found", job.id, job.chat_id)
        return

    body = chat.chat
    history = body.get("history") or {}
    if not history.get("messages") and body.get("messages"):
        # Starting a tree here would hide the conversation held in the flat list.
        log.warning("Scheduled job %s skipped: its chat is in the old flat format", job.id)
        return

    parent_id = usable_leaf_id(history)
    heal_chain(history, parent_id)
    context = [
        {"role": m["role"], "content": m.get("content", "")}
        for m in branch_to(history.get("messages") or {}, parent_id)
        if m.get("role") in ("system", "user", "assistant") and m.get("content")
    ]

    prompt = build_user_message(job.prompt, job.model_id)
    reply = build_reply_placeholder(job.model_id, _model_name(app, job.model_id))
    reply_id = reply["id"]
    # The copy survives whatever happens to the saved chat during the run.
    prompt_copy = {**prompt, "childrenIds": []}

    body.setdefault("title", chat.title)  # a save without a title resets the chat's name
    append_exchange(body, prompt, reply, parent_id)
    if not Chats.update_chat_by_id(chat.id, body):
        log.warning("Scheduled job %s: the prompt could not be saved", job.id)
        return
    _mirror(job, prompt)
    _mirror(job, reply)

    # NO session_id — forces chat_completion to run process_chat synchronously
    # (with session_id it spawns a background task and returns immediately)
    form_data = {
        "model": job.model_id,
        "messages": [*context, {"role": "user", "content": job.prompt}],
        "stream": False,
        "chat_id": job.chat_id,
        "id": reply_id,
        "parent_id": prompt["id"],
        "filter_ids": [],
        "features": {},
        "variables": {},
    }

    content, error = None, None
    try:
        response = await asyncio.wait_for(
            _complete(_internal_request(app), form_data, user), RUN_TIMEOUT_SECONDS
        )
        content, error = await read_completion(response)
    except asyncio.TimeoutError:
        error = f"Timed out after {RUN_TIMEOUT_SECONDS // 60} minutes"
    except HTTPException as e:
        error = str(e.detail)
    except Exception as e:
        log.exception("Scheduled job %s: the model call failed", job.id)
        error = f"The run failed: {type(e).__name__}"

    # If the user sent a message from an open page meanwhile, let that reply
    # finish, so the outcome is not written underneath it.
    await _wait_until_idle(app, job.chat_id)

    # Again no await between the read and the save.
    chat = Chats.get_chat_by_id_and_user_id(job.chat_id, job.user_id)
    if not chat:
        log.warning("Scheduled job %s: chat %s was deleted during the run", job.id, job.chat_id)
        return
    body = chat.chat
    body.setdefault("title", chat.title)
    settled = settle_reply(
        body,
        prompt_copy,
        reply_id,
        model=job.model_id,
        model_name=_model_name(app, job.model_id),
        content=content,
        error=error,
    )
    if not Chats.update_chat_by_id(chat.id, body):
        log.warning("Scheduled job %s: the reply could not be saved", job.id)
        return
    _mirror(job, body["history"]["messages"][prompt["id"]])
    _mirror(job, settled)

    if content:
        log.info("Scheduled job %s completed: saved %d chars", job.id, len(content))
    else:
        # The reason is on the reply in the chat; the log says only that it failed.
        log.warning("Scheduled job %s got no reply from the model", job.id)

    reason = (settled.get("error") or {}).get("content")
    await _announce(job, chat.title, reply_id, content or f"{job.title}: {reason}")


async def _complete(request, form_data: dict, user):
    """The model call. A seam of its own so tests can stand in for the app."""
    from open_webui.main import chat_completion

    return await chat_completion(request, form_data, user)


def _internal_request(app) -> Request:
    return Request(
        {
            "type": "http",
            "asgi.version": "3.0",
            "asgi.spec_version": "2.0",
            "method": "POST",
            "path": "/internal/scheduler",
            "query_string": b"",
            "headers": Headers({}).raw,
            "client": ("127.0.0.1", 0),
            "server": ("127.0.0.1", 8080),
            "scheme": "http",
            "app": app,
        }
    )


def _model_name(app, model_id: str) -> str | None:
    try:
        return (app.state.MODELS or {}).get(model_id, {}).get("name")
    except Exception:
        return None  # the model list is not loaded yet


async def _wait_until_idle(app, chat_id: str) -> bool:
    """Wait while a reply is being written in the chat. False if it never went quiet."""
    waited = 0
    while await _chat_is_busy(app, chat_id):
        if waited >= BUSY_WAIT_SECONDS:
            return False
        await asyncio.sleep(BUSY_POLL_SECONDS)
        waited += BUSY_POLL_SECONDS
    return True


async def _chat_is_busy(app, chat_id: str) -> bool:
    try:
        return await has_active_tasks(getattr(app.state, "redis", None), chat_id)
    except Exception:
        log.warning("Could not tell whether chat %s is busy", chat_id, exc_info=True)
        return False


async def _announce(job: ScheduledJobModel, chat_title: str, message_id: str, text: str) -> None:
    """Tell open pages, the way an incoming message does.

    A page showing the chat then loads the saved copy. Without this its next
    save would write its older copy over the new exchange.
    """
    try:
        emit = get_event_emitter(
            {"user_id": job.user_id, "chat_id": job.chat_id, "message_id": message_id}, False
        )
        await emit(
            {
                "type": "chat:message:incoming",
                "data": {
                    "done": True,
                    "content": text[:ANNOUNCE_PREVIEW_CHARS],
                    "title": chat_title,
                },
            }
        )
    except Exception:
        log.warning("Scheduled job %s: open pages could not be told", job.id, exc_info=True)


def _mirror(job: ScheduledJobModel, message: dict) -> None:
    """Copy a message to the chat_message table, as every other chat save does."""
    try:
        ChatMessages.upsert_message(
            message_id=message["id"],
            chat_id=job.chat_id,
            user_id=job.user_id,
            data=message,
        )
    except Exception as e:
        log.warning(f"Failed to write to chat_message table: {e}")


async def read_completion(response) -> tuple[str | None, str | None]:
    """Turn whatever the model call returned into (content, error text).

    None means the call threw inside the app, which has then already stored the
    error text on the reply.
    """
    if response is None:
        return None, None
    if isinstance(response, StreamingResponse):
        # Shouldn't happen with stream=False, but handle just in case
        return (await _read_stream(response)) or None, None

    data = response
    if not isinstance(data, dict):
        # JSONResponse, which is also how a provider's error status arrives
        try:
            data = json.loads(bytes(response.body).decode("utf-8"))
        except Exception:
            return None, None
    if not isinstance(data, dict):
        return None, None

    content = None
    choices = data.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        message = choices[0].get("message")
        if isinstance(message, dict) and isinstance(message.get("content"), str):
            content = message["content"] if message["content"].strip() else None

    error = data.get("error")
    if isinstance(error, dict):
        error = error.get("message") or error.get("detail") or error.get("content")
    error = error or data.get("detail")
    return content, (str(error)[:500] if error else None)


async def _read_stream(response: StreamingResponse) -> str:
    chunks = []
    async for chunk in response.body_iterator:
        if isinstance(chunk, bytes):
            chunk = chunk.decode("utf-8")
        if chunk.startswith("data: ") and not chunk.startswith("data: [DONE]"):
            try:
                data = json.loads(chunk[6:])
                delta = data.get("choices", [{}])[0].get("delta", {}).get("content", "")
                if delta:
                    chunks.append(delta)
            except Exception:
                pass
    return "".join(chunks)
