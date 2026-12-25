// The text handling of the clothing tracker (characterState.ts), kept free of stores
// and request helpers so every rule here can be tested on its own.

// Matches the max_length on the API's state field.
export const MAX_STATE = 2000;

/**
 * Names are matched ignoring case and surrounding whitespace. Matching stays
 * whole-name: profiles like "Alex", "Alex (A.I.)" and "Alex (2007)" coexist in
 * the library, so anything looser would put one character's clothes on another.
 */
export const nameKey = (name: string): string => name.trim().toLowerCase();

/**
 * What "Currently wearing" says for a character dressed in a library outfit. The chat
 * model follows the Currently line far more reliably than the outfit block above it,
 * so the outfit is spelled out there in full rather than left to be inferred. Cut at
 * a sentence end where possible, since the API caps state at MAX_STATE.
 */
export const outfitStateText = (outfit: { name: string; description: string }): string => {
	const description = outfit.description.trim();
	const full = description ? `${outfit.name.trim()}: ${description}` : outfit.name.trim();
	if (full.length <= MAX_STATE) return full;
	const cut = full.slice(0, MAX_STATE);
	const sentenceEnd = cut.lastIndexOf('. ');
	return sentenceEnd > MAX_STATE / 2 ? cut.slice(0, sentenceEnd + 1) : cut;
};

export const asText = (content: unknown): string => {
	if (typeof content === 'string') return content;
	if (Array.isArray(content)) {
		return content
			.filter((part: any) => part?.type === 'text' && typeof part?.text === 'string')
			.map((part: any) => part.text)
			.join(' ');
	}
	return '';
};

/**
 * A stored reply carries the model's reasoning and its tool calls as <details> blocks
 * (some hosts inline reasoning as <think> instead). None of that happened in the
 * story, so it is cut before the tracker reads the message: left in, the model's own
 * deliberation would be taken for events, and it would be paid for on every turn.
 */
export const cleanMessageText = (text: string): string =>
	text
		.replace(/<details[^>]*>[\s\S]*?<\/details>/gi, '')
		.replace(/<think>[\s\S]*?<\/think>/gi, '')
		.trim();

/**
 * The last `turns` messages as the "Recent messages" part of the tracker's request.
 * A message with nothing left after cleaning (only reasoning, or empty) is left out.
 */
export const recentTranscript = (
	messages: { role: string; content: unknown }[],
	turns: number
): string =>
	messages
		.slice(-turns)
		.map((m) => ({ role: m.role, text: cleanMessageText(asText(m.content)) }))
		.filter((m) => m.text)
		.map((m) => `${m.role === 'user' ? 'User' : 'Assistant'}: ${m.text}`)
		.join('\n\n');

/**
 * The tracker model's answer as an object. Strips a ```json fence if the model added
 * one despite being told not to, and any prose around the object. No object at all is
 * "nothing changed"; text that looks like an object but is not valid JSON throws.
 */
export const parseStates = (raw: string): Record<string, unknown> => {
	const cleaned = raw
		.replace(/^\s*```(?:json)?\s*/i, '')
		.replace(/\s*```\s*$/i, '')
		.trim();
	const start = cleaned.indexOf('{');
	const end = cleaned.lastIndexOf('}');
	if (start === -1 || end <= start) return {};
	const parsed = JSON.parse(cleaned.slice(start, end + 1));
	return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
};

export type TrackedCharacter = {
	id: string;
	name: string;
	description: string;
	state: string;
	// What DEFAULT restores: the assigned outfit spelled out, or '' for their own clothes.
	defaultState: string;
	// The library outfit worn when the pass started, or '' for their own clothes.
	outfitId: string;
};

export type StateChange = { id: string; name: string; value: string };

/** Which recorded states the tracker's answer changes, and to what. Writes nothing. */
export const resolveStateUpdates = (
	tracked: TrackedCharacter[],
	updates: Record<string, unknown>
): StateChange[] => {
	// A reply that differs only in case or padding still has to land; a lookup
	// miss here is invisible and looks exactly like a character never updating.
	const byName = new Map<string, unknown>();
	for (const [key, value] of Object.entries(updates)) {
		byName.set(nameKey(key), value);
	}
	const changes: StateChange[] = [];
	for (const character of tracked) {
		const next = Object.prototype.hasOwnProperty.call(updates, character.name)
			? updates[character.name]
			: byName.get(nameKey(character.name));
		// Only a non-empty string that actually differs counts as a change, so a
		// malformed reply or an unchanged character never clears what is recorded.
		if (typeof next !== 'string') continue;
		let value = next.trim().slice(0, MAX_STATE);
		if (!value) continue;
		// Back in their default: the assigned outfit spelled out, or an empty record so
		// their own clothes show through, never a guessed outfit.
		if (value.replace(/["'.]/g, '').toUpperCase() === 'DEFAULT') value = character.defaultState;
		if (value === character.state) continue;
		changes.push({ id: character.id, name: character.name, value });
	}
	return changes;
};

/**
 * The model call takes seconds, and the owner can retype a state or pick another
 * outfit in the pane meanwhile. A change is only still wanted if the character is
 * attached and their recorded state and outfit are what the pass read at its start;
 * anything else was decided by hand since, and is not overwritten.
 */
export const dropOvertakenChanges = (
	changes: StateChange[],
	tracked: TrackedCharacter[],
	current: { id: string; state?: string; outfit?: { id: string } | null }[]
): StateChange[] =>
	changes.filter((change) => {
		const before = tracked.find((c) => c.id === change.id);
		const now = current.find((c) => c.id === change.id);
		return (
			!!before &&
			!!now &&
			(now.state ?? '') === before.state &&
			(now.outfit?.id ?? '') === before.outfitId
		);
	});
