/**
 * The prompt model to save as the default. A model adopted from the chat a scene came
 * from was chosen for the user, not by them, so saving any preference while it is
 * selected keeps the default they already had.
 */
export const modelToPersist = (
	selected: string,
	savedDefault: string | undefined,
	adoptedFromChat: boolean
): string | undefined => (adoptedFromChat ? savedDefault : selected);
