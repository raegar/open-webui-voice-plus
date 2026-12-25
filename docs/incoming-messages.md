# Incoming messages

`POST /api/v1/incoming-messages/` lets an agent the user runs speak first. It takes `content`, `model`, and optionally `model_name`, `title` and `chat_id`, signed in with the user's own API key. It appends an assistant message to that chat, or starts a new chat if the given one is missing, deleted or archived. It returns 409 while a reply is being written there, because saving then would race with it.

- `utils/incoming_messages.py` links the message in both directions (`parentId` and `childrenIds`). `Chats.upsert_message_to_chat_by_id_and_message_id` does not, so do not use it to add messages.
- Open pages get a `chat:message:incoming` event. `+layout.svelte` shows the toast and refreshes the sidebar. `Chat.svelte` reloads the saved chat.
- The same reload runs when a page becomes visible or its socket reconnects. Saving a chat writes the page's whole copy, so a page that slept through a message would otherwise erase it. `utils/chatSync.ts` only takes the saved copy when it contains everything the page has.

The code is `backend/open_webui/routers/incoming_messages.py` and `backend/open_webui/utils/incoming_messages.py`, with tests in `test_incoming_router.py` and `test_incoming_messages.py`. Scheduled jobs save their prompt and reply through the same module; see [changes-2026-12-25.md](changes-2026-12-25.md).
