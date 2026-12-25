// Work mode: the decisions about private chats, kept free of imports so they can
// be unit tested. The stores and requests that feed them are in privacy.ts.

/** Leave hidden chats out of a list, keeping null (still loading) as null. */
export const withoutHidden = <T extends { id: string }>(
	items: T[] | null,
	hidden: Set<string>
): T[] | null => (items && hidden.size ? items.filter((item) => !hidden.has(item.id)) : items);

/**
 * May a finished reply or an incoming message be announced (sound, toast, OS
 * notification)? Not while work mode hides its chat: the announcement carries
 * the chat's title and the message text.
 */
export const shouldAnnounce = (
	chatId: string | null | undefined,
	hidden: Set<string>,
	done: boolean
): boolean => !!done && !(chatId != null && hidden.has(chatId));
