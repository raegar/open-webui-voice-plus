import { getPrivateChatIds, setChatPrivate } from '$lib/apis/privacy';
import { privateChatIds } from '$lib/stores';
import { applyPrivateChange, refreshDue } from './workMode';

// Counts every change this page knows about, so a full load that was already
// on its way cannot put back the list from before the change.
let changes = 0;
let lastLoadedAt = 0;

export const loadPrivateChatIds = async (): Promise<void> => {
	const seen = changes;
	const ids = await getPrivateChatIds(localStorage.token);
	lastLoadedAt = Date.now();
	if (changes !== seen) return loadPrivateChatIds();
	privateChatIds.set(new Set(ids));
};

/**
 * Catch up with marks made on another device, for a page that was asleep or
 * offline. Safe to call often: it asks at most once every 30 seconds, and a
 * failure keeps the list the page already has.
 */
export const refreshPrivateChatIds = async (): Promise<void> => {
	if (!localStorage.token || !refreshDue(lastLoadedAt, Date.now())) return;
	lastLoadedAt = Date.now();
	await loadPrivateChatIds().catch((e) => console.error('Failed to refresh private chats:', e));
};

/** Another page of this user marked or unmarked a chat (the server announces it). */
export const notePrivateChange = (chatId: string, isPrivate: boolean) => {
	if (!chatId) return;
	changes += 1;
	privateChatIds.update((ids) => applyPrivateChange(ids, chatId, isPrivate));
};

/** Mark a chat private or not, and update every list that filters on it. */
export const markChatPrivate = async (chatId: string, isPrivate: boolean) => {
	await setChatPrivate(localStorage.token, chatId, isPrivate);
	notePrivateChange(chatId, isPrivate);
};

// The pure decisions live in workMode.ts; lists keep importing this one from here.
export { withoutHidden } from './workMode';
