/**
 * What the editor held when each brief was sent, for this visit only. The brief
 * stored with a clip is the one that went to the video model: voices nobody uses are
 * taken out and the remaining <Audio N> tags renumbered. Loading that back while
 * the scene's full list of recordings is still attached would point <Audio 1> at
 * a different character's voice, so "Use prompt" hands back what was written.
 */
export const createSentBriefs = () => {
	const asWritten = new Map<string, string>();
	return {
		remember: (sent: string, written: string) => {
			if (sent !== written) asWritten.set(sent, written);
		},
		/** The brief to put back in the editor for a clip stored with `stored`. */
		forReuse: (stored: string): string => asWritten.get(stored) ?? stored
	};
};
