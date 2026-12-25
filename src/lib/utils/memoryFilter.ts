// The persistent memory pipeline. It is not one of the model's own filters, so the
// Integrations menu and the input bar have to name it themselves. While its id is among
// the chat's selected filter ids, the conversation is being recorded to long-term memory.
export const MEMORY_FILTER_ID = 'persistent_memory_filter';

export const isRecordingMemory = (filterIds: string[] | null | undefined) =>
	(filterIds ?? []).includes(MEMORY_FILTER_ID);

/** The selected filter ids with memory recording switched on or off; the others are kept. */
export const setMemoryRecording = (filterIds: string[] | null | undefined, on: boolean) => {
	const others = (filterIds ?? []).filter((id) => id !== MEMORY_FILTER_ID);
	return on ? [...others, MEMORY_FILTER_ID] : others;
};
