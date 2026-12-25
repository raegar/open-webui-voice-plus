// View logic for the Game Master panels, kept out of the components so it can be tested:
// the client's copy of lookups the server also does, and the reading of a stored plan.
//
// A plan is whatever the GM model wrote, merged over many passes. The server stores it
// strictly now, but a chat's plan from before that can hold a string where a list is
// meant, a number for an id, or a null in a list. Everything here reads it leniently, so
// an odd plan shows less instead of breaking the panel.
import type { GameMasterIndexEntry, GameMasterPortrait } from '$lib/apis/gamemaster';
import { excludeAttachedNpcs } from './sceneCast';

// The server's limits (routers/game_master.py). Checked here first so that an over-long
// text stays in its box with a reason, instead of coming back as a refused request.
export const GM_AGENDA_MAX = 4000;
export const GM_TALK_MAX = 4000;
export const GM_PORTRAIT_DIRECTION_MAX = 500;

/**
 * The GM pass whose direction shaped the reply to `startId`'s parent chain: the newest
 * successful entry on the nearest ancestor that has one. Mirrors the server's
 * find_state_entry_id (utils/game_master.py), so the marker on a reply points at the
 * direction that was really in force. The two are tested with the same fixture.
 */
export const findSteeringEntry = (
	entries: GameMasterIndexEntry[],
	messages: Record<string, any>,
	startId: string | null | undefined
): GameMasterIndexEntry | null => {
	const byMessage = new Map<string, GameMasterIndexEntry>();
	for (const entry of entries) {
		if (!entry.has_state) continue;
		const key = entry.message_id || '';
		const current = byMessage.get(key);
		if (!current || entry.created_at >= current.created_at) byMessage.set(key, entry);
	}
	const seen = new Set<string>();
	let id = startId ?? null;
	while (id && !seen.has(id)) {
		seen.add(id);
		const found = byMessage.get(id);
		if (found) return found;
		id = messages?.[id]?.parentId ?? null;
	}
	return byMessage.get('') ?? null;
};

/** True while any portrait is waiting for the image queue or being drawn. */
export const isDrawing = (portraits: unknown): boolean =>
	Array.isArray(portraits) &&
	portraits.some((portrait) => portrait?.status === 'queued' || portrait?.status === 'running');

const isRecord = (value: unknown): value is Record<string, any> =>
	typeof value === 'object' && value !== null && !Array.isArray(value);

/** Text to show for a field that should hold text. A number is shown; anything else is not. */
const text = (value: unknown): string => {
	if (typeof value === 'string') return value.trim();
	if (typeof value === 'number' && Number.isFinite(value)) return String(value);
	return '';
};

const records = (value: unknown): Record<string, any>[] =>
	Array.isArray(value) ? value.filter(isRecord) : [];

/**
 * A list of non-empty strings, from a field that may hold one string or stray nulls.
 * Mirrors the server's _names, so a secret "known by Sam" reads the same in the plan
 * panel as in the transcript's list of changes.
 */
export const textList = (value: unknown): string[] => {
	const list = typeof value === 'string' ? [value] : Array.isArray(value) ? value : [];
	return list
		.filter((item): item is string => typeof item === 'string')
		.map((item) => item.trim())
		.filter(Boolean);
};

/** Gives every item a key that is unique in its list, for a keyed {#each}. */
const keyed = <T extends { id: string }>(items: T[]): (T & { key: string })[] => {
	const seen = new Set<string>();
	return items.map((item, index) => {
		let key = item.id;
		// No id, or one already used: Svelte refuses two rows with the same key.
		if (!key || seen.has(key)) {
			key = `${item.id}#${index}`;
			while (seen.has(key)) key += '#';
		}
		seen.add(key);
		return { ...item, key };
	});
};

const oneOf = <T extends string>(value: unknown, allowed: readonly T[], fallback: T): T =>
	allowed.includes(value as T) ? (value as T) : fallback;

const NPC_STATUSES = ['planned', 'entering', 'on_stage', 'off_stage', 'gone'] as const;
const MILESTONE_STATUSES = ['ahead', 'current', 'reached', 'dropped'] as const;
const TWIST_STATUSES = ['seeding', 'revealed', 'dropped'] as const;

/**
 * An NPC's status as the server reads it: "On Stage" and "off-stage" are plain enough,
 * and one that cannot be read counts as still waiting in the wings. That is the
 * covered side: an NPC is never shown as met on the strength of a status nobody can read.
 */
export const npcStatus = (value: unknown): (typeof NPC_STATUSES)[number] => {
	const tidy =
		typeof value === 'string'
			? value
					.trim()
					.toLowerCase()
					.replace(/[\s-]+/g, '_')
			: '';
	return oneOf(tidy, NPC_STATUSES, 'planned');
};

/** A whole number from a stored field, or null when it does not hold one. */
const whole = (value: unknown): number | null => {
	if (typeof value === 'string' && value.trim() === '') return null;
	const number = typeof value === 'number' || typeof value === 'string' ? Number(value) : NaN;
	return Number.isFinite(number) ? Math.trunc(number) : null;
};

const clamp = (value: number, low: number, high: number) => Math.max(low, Math.min(value, high));

export type PlanMilestone = {
	key: string;
	id: string;
	beat: string;
	status: (typeof MILESTONE_STATUSES)[number];
};
export type PlanTwist = {
	key: string;
	id: string;
	reveal: string;
	seeding: string;
	status: (typeof TWIST_STATUSES)[number];
};
export type PlanView = {
	premise: string;
	arc: { destination: string; milestones: PlanMilestone[]; twists: PlanTwist[] };
	threads: {
		key: string;
		id: string;
		title: string;
		status: string;
		next_beat: string;
		gm_only: boolean;
	}[];
	clocks: {
		key: string;
		id: string;
		label: string;
		size: number;
		filled: number;
		on_full: string;
	}[];
	characters: {
		name: string;
		want: string;
		need: string;
		fear: string;
		line: string;
		stance: { issue: string; position: string; price: string }[];
	}[];
	npcs: {
		key: string;
		id: string;
		name: string;
		status: (typeof NPC_STATUSES)[number];
		card: string;
		want: string;
	}[];
	secrets: { key: string; id: string; text: string; known_by: string[] }[];
	player_requests: { key: string; id: string; text: string; status: string; plan: string }[];
	player_directives: string[];
	tension: { current: number | null; target: number | null } | null;
};

const arcView = (arc: unknown): PlanView['arc'] => {
	const source = isRecord(arc) ? arc : {};
	return {
		destination: text(source.destination),
		milestones: keyed(
			records(source.milestones).map((milestone) => ({
				id: text(milestone.id),
				beat: text(milestone.beat),
				// Unreadable counts as still ahead, which keeps it covered.
				status: oneOf(milestone.status, MILESTONE_STATUSES, 'ahead')
			}))
		),
		twists: keyed(
			records(source.twists).map((twist) => ({
				id: text(twist.id),
				reveal: text(twist.reveal),
				seeding: text(twist.seeding),
				status: oneOf(twist.status, TWIST_STATUSES, 'seeding')
			}))
		)
	};
};

const clockView = (clock: Record<string, any>) => {
	// The server's rule: 1 to 12 segments, 6 unless told, and never fuller than full. A
	// size that is not a number must not reach the template, which draws one box each.
	const size = whole(clock.size ?? 6);
	const filled = whole(clock.filled ?? 0);
	const readable = size !== null && filled !== null;
	const segments = readable ? clamp(size, 1, 12) : 6;
	return {
		id: text(clock.id),
		label: text(clock.label),
		size: segments,
		filled: readable ? clamp(filled, 0, segments) : 0,
		on_full: text(clock.on_full)
	};
};

const characterView = (name: string, character: unknown) => {
	const source = isRecord(character) ? character : {};
	const stance = isRecord(source.stance) ? source.stance : {};
	return {
		name,
		want: text(source.want),
		need: text(source.need),
		fear: text(source.fear),
		line: text(source.line),
		stance: Object.entries(stance)
			// A stance was once stored as a bare sentence: that sentence is the position.
			.map(([issue, held]) => ({
				issue,
				position: isRecord(held) ? text(held.position) : text(held),
				price: isRecord(held) ? text(held.price) : ''
			}))
			.filter((held) => held.issue.trim() && (held.position || held.price))
	};
};

const tensionView = (tension: unknown): PlanView['tension'] => {
	if (!isRecord(tension)) return null;
	const level = (value: unknown) => {
		const number = whole(value);
		return number === null ? null : clamp(number, 0, 10);
	};
	return { current: level(tension.current), target: level(tension.target) };
};

/**
 * A stored plan in the shape the plan panel draws, or null when there is no plan.
 * Field names follow the stored plan. Every list is a list of objects with a unique
 * `key`, every text is a string and every count is a number in range, whatever was stored.
 */
export const planView = (state: unknown): PlanView | null => {
	if (!isRecord(state)) return null;
	return {
		premise: text(state.premise),
		arc: arcView(state.arc),
		threads: keyed(
			records(state.threads).map((thread) => ({
				id: text(thread.id),
				title: text(thread.title),
				status: text(thread.status),
				next_beat: text(thread.next_beat),
				// Anything but a plain "no" keeps a thread covered.
				gm_only: !!thread.gm_only
			}))
		),
		clocks: keyed(records(state.clocks).map(clockView)),
		characters: (isRecord(state.characters) ? Object.entries(state.characters) : [])
			.filter(([name]) => name.trim())
			.map(([name, character]) => characterView(name, character)),
		npcs: keyed(
			records(state.npcs)
				.map((npc) => ({
					id: text(npc.id),
					name: text(npc.name),
					status: npcStatus(npc.status),
					card: text(npc.card),
					want: text(npc.want)
				}))
				.filter((npc) => npc.name)
		),
		secrets: keyed(
			records(state.secrets).map((secret) => ({
				id: text(secret.id),
				text: text(secret.text),
				known_by: textList(secret.known_by)
			}))
		),
		player_requests: keyed(
			records(state.player_requests).map((request) => ({
				id: text(request.id),
				text: text(request.text),
				status: text(request.status),
				plan: text(request.plan)
			}))
		),
		player_directives: textList(state.player_directives),
		tension: tensionView(state.tension)
	};
};

/**
 * "Milestone 2 of 5" for the story arc line, or null when the plan has no arc to count.
 * Dropped milestones are not counted, and the one being worked toward is the one after
 * the last reached.
 */
export const milestoneProgress = (arc: unknown): { current: number; total: number } | null => {
	const { destination, milestones } = arcView(arc);
	if (!destination || !milestones.length) return null;
	const total = milestones.filter((milestone) => milestone.status !== 'dropped').length;
	const reached = milestones.filter((milestone) => milestone.status === 'reached').length;
	return { current: Math.min(reached + 1, total), total };
};

export type CastMember = {
	key: string;
	id: string;
	name: string;
	status: (typeof NPC_STATUSES)[number];
	card: string;
	look: string;
	/** This NPC's portrait row, or null when there is none drawn or uploaded for them. */
	portrait: GameMasterPortrait | null;
};

/**
 * The NPCs the story has met, each with their portrait. NPCs still waiting in the wings
 * are the GM's secret and are left out, and so is an NPC who is an attached character.
 *
 * A portrait belongs to an NPC only while it carries their current name, the rule the
 * server's scene_npcs uses for Video Studio: ids are reused across branches, so a
 * different name under the same id is a different person.
 */
export const castView = (
	state: unknown,
	portraits: unknown,
	characters: { name?: string; kind?: string }[]
): CastMember[] => {
	const byNpc = new Map<string, GameMasterPortrait>();
	for (const portrait of records(portraits)) {
		if (typeof portrait.npc_id === 'string')
			byNpc.set(portrait.npc_id, portrait as GameMasterPortrait);
	}
	const met = records(isRecord(state) ? state.npcs : null)
		.map((npc) => ({
			id: text(npc.id),
			name: text(npc.name),
			status: npcStatus(npc.status),
			card: text(npc.card),
			look: text(npc.look)
		}))
		.filter((npc) => npc.name && npc.status !== 'planned');
	return keyed(excludeAttachedNpcs(met, Array.isArray(characters) ? characters : [])).map((npc) => {
		const portrait = byNpc.get(npc.id);
		return { ...npc, portrait: portrait && portrait.name === npc.name ? portrait : null };
	});
};

/** The start of a chat message for a one-line reminder, without reasoning or tool blocks. */
export const messageSnippet = (content: unknown, max = 110): string => {
	if (typeof content !== 'string') return '';
	const plain = content
		.replace(/<details[\s\S]*?<\/details>/gi, '')
		.replace(/<think>[\s\S]*?<\/think>/gi, '')
		.replace(/\s+/g, ' ')
		.trim();
	return plain.length > max ? `${plain.slice(0, max)}…` : plain;
};

/**
 * A "/gm ..." message handed over by the chat box: its words and, when the sender said,
 * the chat it was typed in. The chat box sends the bare words today; a sender that also
 * names the chat is understood, so a message cannot be delivered to a different chat.
 */
export const readTalkRequest = (
	request: unknown
): { text: string; chatId: string | null } | null => {
	if (typeof request === 'string') return { text: request, chatId: null };
	if (isRecord(request) && typeof request.text === 'string') {
		return {
			text: request.text,
			chatId: typeof request.chatId === 'string' ? request.chatId : null
		};
	}
	return null;
};

export type StatusToken = { chat: string | null; epoch: number; order: number; write: boolean };

/**
 * Decides which finished request may replace the Game Master status on screen.
 *
 * The panel polls while the GM works, and the player can change a setting or switch chat
 * at any moment, so answers arrive out of order. A read (a poll or refresh) counts only
 * if nothing changed since it was sent, and never over the answer to a request sent
 * after it. A change always counts for its own chat, and drops every read that was in
 * flight while it ran, since such a read may describe the state from before the change.
 * Nothing counts for a chat the panel has left.
 */
export const createStatusGate = () => {
	let chat: string | null = null;
	// Moves on whenever the truth may have changed: a change of chat, a change begun or ended.
	let epoch = 0;
	let sent = 0;
	// The latest-sent request whose answer is on screen.
	let shown = 0;
	return {
		/** The panel moved to another chat: everything in flight is stale. */
		reset(next: string | null) {
			chat = next;
			epoch += 1;
		},
		read: (): StatusToken => ({ chat, epoch, order: ++sent, write: false }),
		write(): StatusToken {
			epoch += 1;
			return { chat, epoch, order: ++sent, write: true };
		},
		/** Call once when the request ends, whether it worked or not. True: use its answer. */
		finish(token: StatusToken): boolean {
			// A late answer from a chat the panel has left changes nothing here, and must
			// not drop the reads of the chat now on screen.
			if (token.chat !== chat) return false;
			if (token.write) epoch += 1;
			const use = token.write || (token.epoch === epoch && token.order > shown);
			if (use) shown = Math.max(shown, token.order);
			return use;
		}
	};
};
