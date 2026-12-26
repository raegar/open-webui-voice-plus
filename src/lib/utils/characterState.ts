import { get } from 'svelte/store';

import { getTaskConfig } from '$lib/apis';
import { generateOpenAIChatCompletion } from '$lib/apis/openai';
import { getChatVideoCharacters, setVideoCharacterState } from '$lib/apis/videos';
import { characterStateVersion, models, settings } from '$lib/stores';

import {
	cleanMessageText,
	dropOvertakenChanges,
	outfitStateText,
	parseStates,
	recentTranscript,
	resolveStateUpdates,
	type TrackedCharacter
} from './characterStateText';

// The pane imports this from here.
export { outfitStateText };

// The automatic pass runs every turn, so it stays cheap and only looks at the latest
// exchange. A manual refresh is deliberate and infrequent, so it can afford a much
// wider window — which is what catches changes the narrow automatic pass missed.
const AUTO_TURNS = 4;
const MANUAL_TURNS = 24;

const SYSTEM = `You maintain a continuity record of what each character is currently wearing in a roleplay.

You receive each character's default appearance, the state currently recorded for them, and the most recent messages. Decide whether the recent messages show that character's clothing or state of dress changing.

Reply with a JSON object only. No prose, no code fences. Keys are character names exactly as given. Values are the character's new state as a short phrase.

Rules:
- Include a character ONLY if the recent messages actually show their clothing changing: putting something on, taking something off, changing outfit, becoming dishevelled, getting wet, and so on.
- If nothing about a character's clothing changed, omit them entirely. An empty object {} is the correct and common answer.
- Never restate the default appearance as a change.
- If a character changes clothes but the messages do not say what they changed into, or they change back into their default, reply with exactly "DEFAULT" for them. Do not guess an outfit.
- Never bring back something a character wore earlier unless the recent messages explicitly say they put that item on again.
- Never infer a change from mood, location, or dialogue alone.
- Describe only clothing and state of dress. No personality, no actions, no plot.
- Write the complete current state, not the delta: "barefoot in a red silk gown" rather than "took off shoes".
- Keep each value under 500 characters. When something changes about an outfit, keep naming its specific garments rather than shortening them to a vague label.`;

/**
 * The model that keeps the record: the task model from Admin Settings > Interface,
 * chosen the way the backend chooses it for titles and tags (`get_task_model_id`),
 * or the chat's own model when none is set or it is not available.
 *
 * A workspace model carries its own system prompt, and the backend prepends it to
 * every request made against that model. For a roleplay model that means this
 * tracker would run *in character* - a persona narrating the scene in first person
 * biases which characters it bothers to report on, so the character the persona
 * plays keeps getting updated and the other one silently does not. Resolving to the
 * underlying base model lets the tracker's own instructions stand on their own.
 */
const trackerModel = async (chatModelId: string): Promise<string> => {
	const find = (id: string) => (get(models) as any[])?.find((m) => m?.id === id);

	let modelId = chatModelId;
	try {
		const config = await getTaskConfig(localStorage.token);
		const taskModelId =
			find(chatModelId)?.connection_type === 'local'
				? config?.TASK_MODEL
				: config?.TASK_MODEL_EXTERNAL;
		if (taskModelId && find(taskModelId)) modelId = taskModelId;
	} catch {
		// Without the setting, the chat's model still does the job.
	}
	return find(modelId)?.info?.base_model_id || modelId;
};

/**
 * Update the recorded state of dress for characters attached to this chat, from the
 * latest exchange. Fire-and-forget: it runs after the reply is already on screen and
 * must never surface an error or delay the conversation.
 */
export const syncCharacterState = async (
	chatId: string,
	modelId: string,
	messages: { role: string; content: unknown }[],
	options: { manual?: boolean } = {}
): Promise<{ updated: string[] } | null> => {
	const manual = options.manual === true;
	try {
		if (!chatId || chatId.startsWith('local:') || !modelId) return null;
		// A manual refresh is an explicit request, so it ignores the automatic setting.
		if (!manual && (get(settings) as any)?.autoTrackCharacterState === false) return null;

		const attached = await getChatVideoCharacters(localStorage.token, chatId);
		const tracked: TrackedCharacter[] = attached
			.filter((c) => (c.kind ?? 'character') === 'character')
			.map((c) => ({
				id: c.id,
				name: c.name,
				// A chosen outfit replaces the clothing in their description, so it is the
				// baseline a change is measured from.
				description: c.outfit
					? `wearing ${c.outfit.name}${c.outfit.description ? `: ${c.outfit.description}` : ''}`
					: (c.description ?? ''),
				state: c.state ?? '',
				defaultState: c.outfit ? outfitStateText(c.outfit) : '',
				outfitId: c.outfit?.id ?? ''
			}));
		if (tracked.length === 0) return { updated: [] };

		// Reasoning and tool-call blocks are cut first: they are not part of the story.
		const recent = recentTranscript(messages, manual ? MANUAL_TURNS : AUTO_TURNS);
		if (!recent) return { updated: [] };

		const roster = tracked
			.map(
				(c) =>
					`- ${c.name}\n  default: ${c.description.slice(0, 400) || '(none given)'}\n  recorded now: ${c.state || '(nothing recorded)'}`
			)
			.join('\n');

		const response = await generateOpenAIChatCompletion(localStorage.token, {
			model: await trackerModel(modelId),
			stream: false,
			messages: [
				{ role: 'system', content: SYSTEM },
				{
					role: 'user',
					content: `Characters:\n${roster}\n\nRecent messages:\n---\n${recent}\n---\n\nJSON only.`
				}
			]
		});

		const content = response?.choices?.[0]?.message?.content;
		if (typeof content !== 'string' || !content.trim()) return { updated: [] };

		let updates: Record<string, unknown>;
		try {
			// A reasoning model's answer can carry its thinking in front of the object.
			updates = parseStates(cleanMessageText(content));
		} catch {
			// An answer that is not JSON changes nothing. Only someone who asked is told,
			// and in words rather than as the parser's SyntaxError.
			if (manual) throw new Error('The model did not return a usable answer. Try again.');
			return { updated: [] };
		}
		let changes = resolveStateUpdates(tracked, updates);
		if (changes.length) {
			// Read the roster again so a state or outfit set by hand while the model was
			// answering is not written over.
			const current = await getChatVideoCharacters(localStorage.token, chatId);
			changes = dropOvertakenChanges(changes, tracked, current);
		}
		const updated: string[] = [];
		for (const change of changes) {
			await setVideoCharacterState(localStorage.token, chatId, change.id, change.value);
			updated.push(change.name);
		}
		// Let an open Controls pane pick the new values up rather than showing stale text.
		if (updated.length) characterStateVersion.update((n) => n + 1);
		return { updated };
	} catch (error) {
		console.error('Character state sync failed', error);
		// A manual run reports failure; the automatic one stays silent by design.
		if (manual) throw error;
		return null;
	}
};
