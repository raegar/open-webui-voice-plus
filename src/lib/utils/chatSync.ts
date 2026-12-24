type History = {
	messages: Record<string, { role?: string; done?: boolean }>;
	currentId: string | null;
};

/**
 * True when the saved chat holds everything this page does and more, so the page
 * can take the saved copy without losing anything. Saving a chat writes the page's
 * whole copy, so a page that missed a message while asleep would otherwise erase it.
 */
export const savedChatIsAhead = (local: History | null, saved: History | null | undefined) => {
	const localIds = Object.keys(local?.messages ?? {});
	const savedMessages = saved?.messages ?? {};

	return (
		Object.keys(savedMessages).length > localIds.length &&
		localIds.every((id) => id in savedMessages)
	);
};
