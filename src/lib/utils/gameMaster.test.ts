import { describe, expect, it } from 'vitest';

import type { GameMasterIndexEntry } from '$lib/apis/gamemaster';
import {
	castView,
	createStatusGate,
	findSteeringEntry,
	GM_AGENDA_MAX,
	GM_PORTRAIT_DIRECTION_MAX,
	GM_TALK_MAX,
	isDrawing,
	messageSnippet,
	milestoneProgress,
	npcStatus,
	planView,
	readTalkRequest,
	textList
} from './gameMaster';

// The same small branching chat as the server's test of find_state_entry_id
// (backend/open_webui/test/utils/test_game_master.py):
//   u1 -> a1 -> u2 -> a2
//               u2 -> a2b   (a regenerated reply)
const MESSAGES = {
	u1: { id: 'u1', parentId: null, role: 'user' },
	a1: { id: 'a1', parentId: 'u1', role: 'assistant' },
	u2: { id: 'u2', parentId: 'a1', role: 'user' },
	a2: { id: 'a2', parentId: 'u2', role: 'assistant' },
	a2b: { id: 'a2b', parentId: 'u2', role: 'assistant' }
};

const entry = (
	id: string,
	message_id: string,
	created_at: number,
	has_state = true,
	error = ''
): GameMasterIndexEntry => ({ id, message_id, created_at, has_state, error, kind: 'turn' });

describe('findSteeringEntry (the server\u2019s find_state_entry_id, on the client)', () => {
	it('uses the nearest earlier pass on the reply\u2019s own branch', () => {
		const index = [entry('root', '', 1), entry('e1', 'a1', 2), entry('e2', 'a2', 3)];
		expect(findSteeringEntry(index, MESSAGES, 'u2')?.id).toBe('e1');
		expect(findSteeringEntry(index, MESSAGES, 'a2')?.id).toBe('e2');
		// The regenerated sibling was not steered by the pass made after a2.
		expect(findSteeringEntry(index, MESSAGES, 'a2b')?.id).toBe('e1');
	});

	it('falls back to the root entry before any turn pass', () => {
		const index = [entry('root', '', 1)];
		expect(findSteeringEntry(index, MESSAGES, 'u1')?.id).toBe('root');
		expect(findSteeringEntry(index, MESSAGES, null)?.id).toBe('root');
		expect(findSteeringEntry(index, MESSAGES, undefined)?.id).toBe('root');
	});

	it('skips failed passes and takes the newest success on a message', () => {
		const index = [
			entry('old', 'a1', 1),
			entry('reroll', 'a1', 5),
			entry('failed', 'a1', 9, false, 'timeout')
		];
		expect(findSteeringEntry(index, MESSAGES, 'u2')?.id).toBe('reroll');
	});

	it('finds nothing when there are no entries', () => {
		expect(findSteeringEntry([], MESSAGES, 'a2')).toBeNull();
	});

	it('stops on a chat whose parent links loop', () => {
		const looped = { x: { id: 'x', parentId: 'y' }, y: { id: 'y', parentId: 'x' } };
		expect(findSteeringEntry([entry('root', '', 1)], looped, 'x')?.id).toBe('root');
		expect(findSteeringEntry([entry('e1', 'a1', 1)], looped, 'x')).toBeNull();
	});

	it('copes with a message that is not in the chat', () => {
		expect(findSteeringEntry([entry('root', '', 1)], {}, 'missing')?.id).toBe('root');
	});
});

describe('isDrawing', () => {
	it('is true while a portrait is queued or running', () => {
		expect(isDrawing([{ status: 'ready' }, { status: 'queued' }])).toBe(true);
		expect(isDrawing([{ status: 'running' }])).toBe(true);
	});

	it('is false once every portrait is ready or failed, and for no portraits at all', () => {
		// A portrait a restart interrupted is stored as failed, so it must not keep the
		// panel polling.
		expect(isDrawing([{ status: 'ready' }, { status: 'failed' }])).toBe(false);
		expect(isDrawing([])).toBe(false);
		expect(isDrawing(undefined)).toBe(false);
		expect(isDrawing(null)).toBe(false);
		expect(isDrawing([null, 'queued'])).toBe(false);
	});
});

describe('milestoneProgress', () => {
	const arc = (...statuses: string[]) => ({
		destination: 'The harbour burns.',
		milestones: statuses.map((status, i) => ({ id: `m${i + 1}`, beat: `beat ${i + 1}`, status }))
	});

	it('counts the milestone after the last reached one', () => {
		expect(milestoneProgress(arc('reached', 'current', 'ahead'))).toEqual({ current: 2, total: 3 });
		expect(milestoneProgress(arc('current', 'ahead'))).toEqual({ current: 1, total: 2 });
	});

	it('leaves dropped milestones out of the count', () => {
		expect(milestoneProgress(arc('reached', 'dropped', 'current', 'ahead'))).toEqual({
			current: 2,
			total: 3
		});
	});

	it('never counts past the last milestone', () => {
		expect(milestoneProgress(arc('reached', 'reached'))).toEqual({ current: 2, total: 2 });
	});

	it('reads 0 of 0 when every milestone was dropped', () => {
		expect(milestoneProgress(arc('dropped', 'dropped'))).toEqual({ current: 0, total: 0 });
	});

	it('has nothing to count without a destination or without milestones', () => {
		expect(milestoneProgress({ milestones: arc('current').milestones })).toBeNull();
		expect(milestoneProgress({ destination: 'The harbour burns.', milestones: [] })).toBeNull();
		expect(milestoneProgress({ destination: 'The harbour burns.' })).toBeNull();
		expect(milestoneProgress(null)).toBeNull();
		expect(milestoneProgress(undefined)).toBeNull();
	});

	it('does not break on an arc that is not shaped like one', () => {
		expect(milestoneProgress('soon')).toBeNull();
		expect(milestoneProgress({ destination: 'The harbour burns.', milestones: 'm1' })).toBeNull();
		expect(
			milestoneProgress({
				destination: 'The harbour burns.',
				milestones: [null, 'm1', { status: 'reached' }]
			})
		).toEqual({ current: 1, total: 1 });
	});
});

describe('messageSnippet', () => {
	it('leaves out reasoning and tool blocks', () => {
		expect(
			messageSnippet(
				'<details type="reasoning">\nplotting\n</details>\n<think>hm</think>The door   opens.\n\nSam waits.'
			)
		).toBe('The door opens. Sam waits.');
	});

	it('cuts a long message with an ellipsis', () => {
		const long = 'a'.repeat(200);
		expect(messageSnippet(long)).toBe(`${'a'.repeat(110)}…`);
		expect(messageSnippet(long, 5)).toBe('aaaaa…');
		expect(messageSnippet('a'.repeat(110))).toBe('a'.repeat(110));
	});

	it('is empty for a message without text', () => {
		for (const content of [undefined, null, 5, ['a'], { text: 'a' }]) {
			expect(messageSnippet(content)).toBe('');
		}
	});
});

describe('textList', () => {
	it('reads a list of names', () => {
		expect(textList(['Sam', ' Alex '])).toEqual(['Sam', 'Alex']);
	});

	it('reads one name stored as a bare string as one name, not one per letter', () => {
		expect(textList('Sam')).toEqual(['Sam']);
	});

	it('drops what is not a name', () => {
		expect(textList(['Sam', null, 1, '', '  ', { name: 'Alex' }])).toEqual(['Sam']);
		for (const value of [null, undefined, 5, true, { 0: 'Sam' }, '']) {
			expect(textList(value)).toEqual([]);
		}
	});
});

describe('npcStatus', () => {
	it('keeps the statuses the server stores', () => {
		for (const status of ['planned', 'entering', 'on_stage', 'off_stage', 'gone']) {
			expect(npcStatus(status)).toBe(status);
		}
	});

	it('reads a status written loosely, as the server does', () => {
		expect(npcStatus('On Stage')).toBe('on_stage');
		expect(npcStatus(' off-stage ')).toBe('off_stage');
	});

	it('treats a status nobody can read as still waiting in the wings', () => {
		for (const status of ['present', '', null, undefined, 3, ['on_stage']]) {
			expect(npcStatus(status)).toBe('planned');
		}
	});
});

describe('planView', () => {
	const plan = {
		premise: 'A debt comes due.',
		arc: {
			destination: 'The harbour burns.',
			milestones: [
				{ id: 'm1', beat: 'The ledger is found', status: 'reached' },
				{ id: 'm2', beat: 'Marek names his price', status: 'current' },
				{ id: 'm3', beat: 'The fire', status: 'ahead' }
			],
			twists: [
				{ id: 'w1', reveal: 'Marek kept a copy', seeding: 'ink on his cuffs', status: 'seeding' }
			]
		},
		threads: [
			{ id: 't1', title: 'the ledger', status: 'rising', next_beat: 'a rival', gm_only: true }
		],
		clocks: [{ id: 'c1', label: 'The watch closes in', filled: 2, size: 6, on_full: 'A raid' }],
		characters: {
			Sam: {
				want: 'get out of the city',
				line: 'will not lie to Alex',
				stance: { 'leaving together': { position: 'no', price: 'the truth' } }
			}
		},
		npcs: [
			{
				id: 'n1',
				name: 'Marek',
				status: 'on_stage',
				card: 'a fence',
				want: 'the ledger',
				look: 'grey coat'
			},
			{ id: 'n2', name: 'The Clerk', status: 'planned', card: 'keeps the books' }
		],
		secrets: [{ id: 's1', text: 'The ledger is forged', known_by: ['Marek'] }],
		player_requests: [{ id: 'r1', text: 'a chase', status: 'planned', plan: 'after the raid' }],
		player_directives: ['No time skips'],
		tension: { current: 4, target: 7 }
	};

	it('passes a well-formed plan through, with a key for every list item', () => {
		const view = planView(plan);
		expect(view?.premise).toBe('A debt comes due.');
		expect(view?.arc.destination).toBe('The harbour burns.');
		expect(view?.arc.milestones.map((m) => [m.key, m.beat, m.status])).toEqual([
			['m1', 'The ledger is found', 'reached'],
			['m2', 'Marek names his price', 'current'],
			['m3', 'The fire', 'ahead']
		]);
		expect(view?.arc.twists).toEqual([
			{
				key: 'w1',
				id: 'w1',
				reveal: 'Marek kept a copy',
				seeding: 'ink on his cuffs',
				status: 'seeding'
			}
		]);
		expect(view?.threads).toEqual([
			{
				key: 't1',
				id: 't1',
				title: 'the ledger',
				status: 'rising',
				next_beat: 'a rival',
				gm_only: true
			}
		]);
		expect(view?.clocks).toEqual([
			{ key: 'c1', id: 'c1', label: 'The watch closes in', filled: 2, size: 6, on_full: 'A raid' }
		]);
		expect(view?.characters).toEqual([
			{
				name: 'Sam',
				want: 'get out of the city',
				need: '',
				fear: '',
				line: 'will not lie to Alex',
				stance: [{ issue: 'leaving together', position: 'no', price: 'the truth' }]
			}
		]);
		expect(view?.npcs.map((n) => [n.key, n.name, n.status])).toEqual([
			['n1', 'Marek', 'on_stage'],
			['n2', 'The Clerk', 'planned']
		]);
		expect(view?.secrets).toEqual([
			{ key: 's1', id: 's1', text: 'The ledger is forged', known_by: ['Marek'] }
		]);
		expect(view?.player_requests).toEqual([
			{ key: 'r1', id: 'r1', text: 'a chase', status: 'planned', plan: 'after the raid' }
		]);
		expect(view?.player_directives).toEqual(['No time skips']);
		expect(view?.tension).toEqual({ current: 4, target: 7 });
	});

	it('is null when there is no plan', () => {
		for (const state of [null, undefined, '', 'a plan', 3, [], [plan]]) {
			expect(planView(state)).toBeNull();
		}
	});

	it('shows an empty plan as empty sections', () => {
		expect(planView({})).toEqual({
			premise: '',
			arc: { destination: '', milestones: [], twists: [] },
			threads: [],
			clocks: [],
			characters: [],
			npcs: [],
			secrets: [],
			player_requests: [],
			player_directives: [],
			tension: null
		});
	});

	it('reads who knows a secret from a list, a bare string, or nothing', () => {
		const view = planView({
			secrets: [
				{ id: 's1', text: 'one', known_by: 'Sam' },
				{ id: 's2', text: 'two', known_by: ['Sam', null, 7, ' Alex '] },
				{ id: 's3', text: 'three', known_by: null },
				{ id: 's4', text: 'four', known_by: { name: 'Sam' } },
				{ id: 's5', text: 'five' }
			]
		});
		expect(view?.secrets.map((secret) => secret.known_by)).toEqual([
			['Sam'],
			['Sam', 'Alex'],
			[],
			[],
			[]
		]);
	});

	it('gives every row a different key, whatever the ids are', () => {
		const view = planView({
			threads: [
				{ id: 't1', title: 'first' },
				{ id: 't1', title: 'same id again' },
				{ title: 'no id' },
				{ id: 3, title: 'a number for an id' },
				{ id: null, title: 'null id' },
				{ id: '#4', title: 'looks like a made-up key' }
			]
		});
		const keys = view?.threads.map((thread) => thread.key) ?? [];
		expect(keys).toHaveLength(6);
		expect(new Set(keys).size).toBe(6);
		expect(keys[0]).toBe('t1');
		expect(view?.threads[3].id).toBe('3');
	});

	it('leaves out list items that are not items', () => {
		const view = planView({
			threads: [null, 'a thread', 4, ['t1'], { id: 't1', title: 'kept' }],
			npcs: [null, { id: 'n1' }, { id: 'n2', name: '   ' }, { id: 'n3', name: 'Marek' }],
			secrets: 'everything',
			clocks: { id: 'c1' },
			player_requests: 7,
			player_directives: ['No time skips', null, 4, '']
		});
		expect(view?.threads.map((thread) => thread.title)).toEqual(['kept']);
		expect(view?.npcs.map((npc) => npc.name)).toEqual(['Marek']);
		expect(view?.secrets).toEqual([]);
		expect(view?.clocks).toEqual([]);
		expect(view?.player_requests).toEqual([]);
		expect(view?.player_directives).toEqual(['No time skips']);
	});

	it('keeps one directive stored as a bare string as one rule', () => {
		expect(planView({ player_directives: 'No time skips' })?.player_directives).toEqual([
			'No time skips'
		]);
	});

	it('never shows an object as text', () => {
		const view = planView({
			premise: { text: 'a premise' },
			arc: {
				destination: ['somewhere'],
				milestones: [{ id: 'm1', beat: { a: 1 }, status: 'current' }]
			},
			threads: [{ id: 't1', title: ['the ledger'], status: { now: 'rising' }, next_beat: 12 }],
			npcs: [{ id: 'n1', name: 'Marek', card: { line: 'a fence' }, want: null }]
		});
		expect(view?.premise).toBe('');
		expect(view?.arc.destination).toBe('');
		expect(view?.arc.milestones[0].beat).toBe('');
		expect(view?.threads[0]).toMatchObject({ title: '', status: '', next_beat: '12' });
		expect(view?.npcs[0]).toMatchObject({ card: '', want: '' });
	});

	it('keeps a clock drawable whatever its size and filling hold', () => {
		const sized = (size: unknown, filled: unknown) =>
			planView({ clocks: [{ id: 'c1', label: 'x', size, filled }] })?.clocks[0];
		expect(sized(6, 2)).toMatchObject({ size: 6, filled: 2 });
		expect(sized('4', '3')).toMatchObject({ size: 4, filled: 3 });
		expect(sized(2.7, 1.2)).toMatchObject({ size: 2, filled: 1 });
		// Out of range is pulled back in, as the server does.
		expect(sized(1e9, 5)).toMatchObject({ size: 12, filled: 5 });
		expect(sized(-3, -1)).toMatchObject({ size: 1, filled: 0 });
		expect(sized(4, 99)).toMatchObject({ size: 4, filled: 4 });
		// Unreadable is the default clock, empty.
		for (const [size, filled] of [
			['many', 2],
			[6, 'half'],
			[Infinity, 1],
			[NaN, 1],
			[{}, []],
			['', '']
		]) {
			expect(sized(size, filled)).toMatchObject({ size: 6, filled: 0 });
		}
		// Left out, or null, is the default size and nothing filled.
		expect(sized(null, 2)).toMatchObject({ size: 6, filled: 2 });
		expect(planView({ clocks: [{ id: 'c1' }] })?.clocks[0]).toMatchObject({ size: 6, filled: 0 });
		expect(planView({ clocks: [{ id: 'c1', filled: 3 }] })?.clocks[0]).toMatchObject({
			size: 6,
			filled: 3
		});
	});

	it('covers what it cannot read: an unreadable status is the hidden one', () => {
		const view = planView({
			arc: {
				destination: 'x',
				milestones: [
					{ id: 'm1', beat: 'b', status: 'Reached!' },
					{ id: 'm2', beat: 'c' }
				],
				twists: [{ id: 'w1', reveal: 'r', status: 'out in the open' }]
			},
			npcs: [{ id: 'n1', name: 'Marek', status: 'lurking' }],
			threads: [{ id: 't1', title: 'x', gm_only: 'yes' }]
		});
		expect(view?.arc.milestones.map((m) => m.status)).toEqual(['ahead', 'ahead']);
		expect(view?.arc.twists[0].status).toBe('seeding');
		expect(view?.npcs[0].status).toBe('planned');
		expect(view?.threads[0].gm_only).toBe(true);
	});

	it('reads characters and their stances leniently', () => {
		const view = planView({
			characters: {
				Sam: {
					want: 'out',
					stance: { 'the key': 'hide it', '': { position: 'x' }, empty: {}, gone: null }
				},
				Alex: 'a sentence, not a profile',
				'  ': { want: 'nameless' }
			}
		});
		expect(view?.characters).toEqual([
			{
				name: 'Sam',
				want: 'out',
				need: '',
				fear: '',
				line: '',
				stance: [{ issue: 'the key', position: 'hide it', price: '' }]
			},
			{ name: 'Alex', want: '', need: '', fear: '', line: '', stance: [] }
		]);
		expect(planView({ characters: ['Sam'] })?.characters).toEqual([]);
		expect(planView({ characters: 'Sam' })?.characters).toEqual([]);
	});

	it('reads tension as numbers from 0 to 10, or as unknown', () => {
		expect(planView({ tension: { current: '3', target: 99 } })?.tension).toEqual({
			current: 3,
			target: 10
		});
		expect(planView({ tension: { current: 'high' } })?.tension).toEqual({
			current: null,
			target: null
		});
		expect(planView({ tension: 7 })?.tension).toBeNull();
	});

	it('survives junk in every field', () => {
		const junk = [
			null,
			undefined,
			0,
			-1,
			2.5,
			1e12,
			NaN,
			Infinity,
			'',
			'text',
			true,
			[],
			[null],
			['a'],
			{},
			{ id: 1 }
		];
		const fields = [
			'premise',
			'arc',
			'threads',
			'clocks',
			'characters',
			'npcs',
			'secrets',
			'player_requests',
			'player_directives',
			'tension'
		];
		for (const field of fields) {
			for (const value of junk) {
				expect(() => planView({ [field]: value })).not.toThrow();
				// The same junk one level down, as a list item and as each field of an item.
				expect(() =>
					planView({ [field]: [value, { id: value, status: value, known_by: value }] })
				).not.toThrow();
				expect(() =>
					planView({
						[field]: {
							destination: value,
							milestones: value,
							twists: [value],
							Sam: value,
							current: value
						}
					})
				).not.toThrow();
				expect(() =>
					planView({
						characters: { Sam: { want: value, stance: value } },
						clocks: [{ size: value, filled: value }]
					})
				).not.toThrow();
			}
		}
	});
});

describe('castView', () => {
	const portrait = (npc_id: string, name: string, extra: Record<string, unknown> = {}) => ({
		npc_id,
		name,
		look: 'grey coat',
		status: 'ready',
		file_id: `file-${npc_id}`,
		seed: '1',
		error: '',
		prompt: '',
		source: 'generated',
		updated_at: 1,
		...extra
	});
	const state = {
		npcs: [
			{ id: 'n1', name: 'Marek', status: 'on_stage', card: 'a fence', look: 'grey coat' },
			{ id: 'n2', name: 'The Clerk', status: 'planned', look: 'ink-stained' },
			{ id: 'n3', name: 'Alex', status: 'off_stage' },
			{ id: 'n4', name: 'Old Tam', status: 'gone' }
		]
	};

	it('lists the NPCs the story has met and keeps the ones in the wings secret', () => {
		expect(castView(state, [], []).map((npc) => npc.name)).toEqual(['Marek', 'Alex', 'Old Tam']);
	});

	it('leaves out an NPC who is an attached character', () => {
		expect(
			castView(state, [], [{ name: 'alex', kind: 'character' }]).map((npc) => npc.name)
		).toEqual(['Marek', 'Old Tam']);
	});

	it('gives each NPC their own portrait', () => {
		const cast = castView(state, [portrait('n4', 'Old Tam'), portrait('n1', 'Marek')], []);
		expect(cast.map((npc) => npc.portrait?.file_id ?? null)).toEqual(['file-n1', null, 'file-n4']);
		expect(cast[0]).toMatchObject({ id: 'n1', key: 'n1', card: 'a fence', look: 'grey coat' });
	});

	it('shows no portrait when the one stored under the id was for another name', () => {
		// The GM renamed the NPC and reworded their look in one plan, so the portrait row
		// was not renamed with them. The same holds for an id reused on another branch.
		const cast = castView(
			state,
			[portrait('n1', 'The Hooded Stranger', { source: 'uploaded' })],
			[]
		);
		expect(cast[0].name).toBe('Marek');
		expect(cast[0].portrait).toBeNull();
	});

	it('matches the name the way the server does, without surrounding spaces', () => {
		const spaced = { npcs: [{ id: 'n1', name: ' Marek ', status: 'on_stage' }] };
		expect(castView(spaced, [portrait('n1', 'Marek')], [])[0].portrait?.file_id).toBe('file-n1');
	});

	it('keeps a failed portrait, with its reason, so it can be drawn again', () => {
		const failed = portrait('n1', 'Marek', {
			status: 'failed',
			file_id: '',
			error: 'Interrupted.'
		});
		expect(castView(state, [failed], [])[0].portrait).toMatchObject({
			status: 'failed',
			error: 'Interrupted.'
		});
	});

	it('does not break on a plan or portraits that are not shaped like them', () => {
		expect(castView(null, null, [])).toEqual([]);
		expect(castView({ npcs: 'Marek' }, 'none', [])).toEqual([]);
		const odd = {
			npcs: [
				null,
				'Marek',
				{ id: 5, name: 7, status: 'on_stage' },
				{ name: 'Sam', status: 'on_stage' }
			]
		};
		const cast = castView(odd, [null, { npc_id: 5, name: '7' }], []);
		expect(cast.map((npc) => [npc.id, npc.name])).toEqual([
			['5', '7'],
			['', 'Sam']
		]);
		expect(new Set(cast.map((npc) => npc.key)).size).toBe(2);
		expect(cast[0].portrait).toBeNull();
	});
});

describe('readTalkRequest', () => {
	it('reads the bare words the chat box sends', () => {
		expect(readTalkRequest('could a rival turn up?')).toEqual({
			text: 'could a rival turn up?',
			chatId: null
		});
	});

	it('reads a request that also names its chat', () => {
		expect(readTalkRequest({ chatId: 'chat-1', text: 'hello' })).toEqual({
			text: 'hello',
			chatId: 'chat-1'
		});
		expect(readTalkRequest({ text: 'hello' })).toEqual({ text: 'hello', chatId: null });
	});

	it('is null for anything else', () => {
		for (const request of [null, undefined, 4, {}, { chatId: 'chat-1' }, ['hello']]) {
			expect(readTalkRequest(request)).toBeNull();
		}
	});
});

describe('createStatusGate', () => {
	it('uses a read when nothing else happened meanwhile', () => {
		const gate = createStatusGate();
		gate.reset('a');
		expect(gate.finish(gate.read())).toBe(true);
	});

	it('uses two overlapping reads when no change ran', () => {
		const gate = createStatusGate();
		gate.reset('a');
		const first = gate.read();
		const second = gate.read();
		expect(gate.finish(first)).toBe(true);
		expect(gate.finish(second)).toBe(true);
	});

	it('does not let an older read replace the answer to a newer one', () => {
		const gate = createStatusGate();
		gate.reset('a');
		const first = gate.read();
		const second = gate.read();
		expect(gate.finish(second)).toBe(true);
		expect(gate.finish(first)).toBe(false);
		// A read that fails after a newer one worked is no reason to report an error.
		const third = gate.read();
		const fourth = gate.read();
		expect(gate.finish(fourth)).toBe(true);
		expect(gate.finish(third)).toBe(false);
		expect(gate.finish(gate.read())).toBe(true);
	});

	it('drops a read that was sent before the panel moved to another chat', () => {
		const gate = createStatusGate();
		gate.reset('a');
		const read = gate.read();
		gate.reset('b');
		expect(gate.finish(read)).toBe(false);
	});

	it('drops a read for a chat the panel left and came back to', () => {
		const gate = createStatusGate();
		gate.reset('a');
		const read = gate.read();
		gate.reset('b');
		gate.reset('a');
		expect(gate.finish(read)).toBe(false);
	});

	it('drops a read sent before a change, even when it answers after the change', () => {
		const gate = createStatusGate();
		gate.reset('a');
		const read = gate.read();
		const write = gate.write();
		expect(gate.finish(write)).toBe(true);
		expect(gate.finish(read)).toBe(false);
	});

	it('drops a read sent while a change was running', () => {
		const gate = createStatusGate();
		gate.reset('a');
		const write = gate.write();
		const read = gate.read();
		// Whichever of the two answers first.
		expect(gate.finish(write)).toBe(true);
		expect(gate.finish(read)).toBe(false);

		const laterWrite = gate.write();
		const laterRead = gate.read();
		expect(gate.finish(laterRead)).toBe(true);
		expect(gate.finish(laterWrite)).toBe(true);
	});

	it('uses a read sent after the change finished', () => {
		const gate = createStatusGate();
		gate.reset('a');
		gate.finish(gate.write());
		expect(gate.finish(gate.read())).toBe(true);
	});

	it('uses a change that finishes after a later read was sent', () => {
		const gate = createStatusGate();
		gate.reset('a');
		const write = gate.write();
		gate.read();
		expect(gate.finish(write)).toBe(true);
	});

	it('drops a change made in a chat the panel has left', () => {
		const gate = createStatusGate();
		gate.reset('a');
		const write = gate.write();
		gate.reset('b');
		const read = gate.read();
		expect(gate.finish(write)).toBe(false);
		// The first read of the chat now on screen was in flight and still counts.
		expect(gate.finish(read)).toBe(true);
	});

	it('drops a failed change\u2019s overlapping read as well', () => {
		const gate = createStatusGate();
		gate.reset('a');
		const read = gate.read();
		const write = gate.write();
		// The caller finishes the token in its catch too.
		gate.finish(write);
		expect(gate.finish(read)).toBe(false);
	});
});

describe('limits', () => {
	it('match the server\u2019s (routers/game_master.py)', () => {
		expect([GM_AGENDA_MAX, GM_TALK_MAX, GM_PORTRAIT_DIRECTION_MAX]).toEqual([4000, 4000, 500]);
	});
});
