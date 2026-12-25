import { describe, expect, it } from 'vitest';
import {
	buildReferenceSheet,
	highestPictureCited,
	orderRoster,
	removalShiftsNumbers,
	type RosterEntry
} from './referenceSheet';
import { legacySheet } from './legacySheet.fixture';

const roster: RosterEntry[] = [
	{
		name: 'Alex',
		description: 'A tall woman with red hair.',
		imageFileIds: ['a1', 'a2'],
		voiceFileId: 'voice-alex',
		kind: 'character',
		outfit: 'Green coat',
		outfitDescription: 'A long green wool coat.',
		state: 'coat unbuttoned'
	},
	{
		name: 'Green coat',
		description: 'A long green wool coat.',
		imageFileIds: ['o1'],
		kind: 'outfit',
		appliesTo: 'Alex'
	},
	{
		name: 'Marek',
		description: 'An innkeeper. Looks: grey beard',
		imageFileIds: ['m1'],
		kind: 'npc'
	},
	{ name: 'Sam', description: '', imageFileIds: ['s1'], voiceFileId: 'voice-sam' },
	{
		name: 'The quay',
		description: 'A stone quay at dusk.',
		imageFileIds: ['q1'],
		kind: 'location'
	},
	{ name: 'Old Tom', description: '', imageFileIds: [], kind: 'npc' },
	{ name: ' alex ', description: 'GM copy', imageFileIds: ['x1'], kind: 'npc' }
];

// The sheet as the studio builds it straight after a handoff: pictures in load order.
const atLoad = (entries: RosterEntry[], loads: (id: string) => boolean = () => true) => {
	const legacy = legacySheet(entries, loads);
	const ordered = orderRoster(entries);
	const keys = legacy.images.map((image) => ordered[image.key].key);
	return { legacy, ordered, keys, built: buildReferenceSheet(ordered, keys) };
};

describe('reference sheet', () => {
	it('writes exactly the text the studio wrote before it was extracted', () => {
		const { legacy, built } = atLoad(roster);
		expect(built.summary).toBe(legacy.summary);
		expect(built.voices).toEqual(legacy.voices);
		expect(built.castNames).toEqual(legacy.castNames);
		expect(built.summary).toBe(`CAST
Alex — <Picture 1>, <Picture 2>. Their speaking voice is <Audio 1>. A tall woman with red hair. They are wearing Green coat (see WARDROBE) — this replaces any clothing in the description. Right now they are: coat unbuttoned — this overrides any clothing in the description and the outfit.
Sam — <Picture 3>. Their speaking voice is <Audio 2>. No written description provided; rely on the images.
Marek — <Picture 6>. No voice recording. An innkeeper. Looks: grey beard
Old Tom — no reference picture and no voice recording. Describe them in full from this text: No written description provided.

SETTING
The quay — <Picture 5>. Mark fully_preserved. This is the environment the scene takes place in, not a person: it never speaks, moves of its own accord, or is treated as a subject. A stone quay at dusk.

WARDROBE
Green coat — <Picture 4>. Mark attribute_transfer onto Alex: take the garments only. Never take the face or body of whoever is pictured wearing them, or the background, room, lighting, pose, camera angle or framing of these pictures: they are a clothing catalogue, not a frame of the scene. A long green wool coat.`);
	});

	it('matches the old text for every roster where each outfit keeps a picture', () => {
		// Deterministic pseudo-random rosters and load failures.
		let seed = 7;
		const next = (n: number) => ((seed = (seed * 1103515245 + 12345) & 0x7fffffff) >> 8) % n;
		const names = ['Alex', 'Sam', 'Marek', 'Nell', 'Coat', 'Quay', ''];
		let compared = 0;
		for (let round = 0; round < 3000; round += 1) {
			const entries: RosterEntry[] = Array.from({ length: next(7) }, (_, i) => ({
				name: names[next(names.length)] || undefined,
				description: next(3) ? `desc ${i}.` : '',
				imageFileIds: Array.from({ length: next(4) }, (_, j) => `f${round}-${i}-${j}`),
				voiceFileId: next(2) ? `v${i}` : '',
				kind: ['character', 'character', 'npc', 'outfit', 'location', undefined][next(6)],
				appliesTo: next(2) ? 'Alex' : undefined,
				outfit: next(3) ? '' : 'Coat',
				outfitDescription: next(2) ? 'a coat' : '',
				state: next(3) ? '' : 'hood up'
			}));
			const fails = next(5);
			const { legacy, built, ordered } = atLoad(
				entries,
				(id) => fails === 0 || id.charCodeAt(id.length - 1) % 5 !== fails
			);
			expect(built.voices).toEqual(legacy.voices);
			expect(built.castNames).toEqual(legacy.castNames);
			// The one intended difference: a cast line no longer points at a WARDROBE
			// entry that is not there.
			const rosterHasCoat = entries.some((e) => e.kind === 'outfit' && e.name?.trim() === 'Coat');
			const coatPictured = legacy.images.some(
				(image) =>
					ordered[image.key].kind === 'outfit' && ordered[image.key].name?.trim() === 'Coat'
			);
			if (rosterHasCoat && !coatPictured) continue;
			expect(built.summary).toBe(legacy.summary);
			compared += 1;
		}
		expect(compared).toBeGreaterThan(1500);
	});

	it('renumbers every later entry when a picture is removed', () => {
		const { ordered, keys } = atLoad(roster);
		const without = keys.filter((_, index) => index !== 0); // remove <Picture 1>
		const sheet = buildReferenceSheet(ordered, without);
		expect(sheet.summary).toContain('Alex — <Picture 1>. Their speaking voice is <Audio 1>.');
		expect(sheet.summary).toContain('Sam — <Picture 2>. Their speaking voice is <Audio 2>.');
		expect(sheet.summary).toContain('Green coat — <Picture 3>.');
		expect(sheet.summary).toContain('The quay — <Picture 4>.');
		expect(sheet.summary).toContain('Marek — <Picture 5>.');
	});

	it('drops a character with no picture left, and their recording with them', () => {
		const { ordered, keys } = atLoad(roster);
		const alexKey = ordered[0].key;
		const sheet = buildReferenceSheet(
			ordered,
			keys.filter((key) => key !== alexKey)
		);
		expect(sheet.summary).not.toContain('Alex —');
		expect(sheet.voices).toEqual(['voice-sam']);
		expect(sheet.summary).toContain('Sam — <Picture 1>. Their speaking voice is <Audio 1>.');
		expect(sheet.castNames).not.toContain('Alex');
	});

	it('describes an outfit in words when its pictures found no slot', () => {
		const { ordered, keys } = atLoad(roster);
		const coatKey = ordered.find((entry) => entry.kind === 'outfit')!.key;
		const sheet = buildReferenceSheet(
			ordered,
			keys.filter((key) => key !== coatKey)
		);
		expect(sheet.summary).toContain(
			'They are wearing Green coat: A long green wool coat. — this replaces'
		);
		expect(sheet.summary).not.toContain('WARDROBE');
	});

	it('ignores pictures added by hand and is empty with no roster', () => {
		const { ordered, keys } = atLoad(roster);
		expect(buildReferenceSheet(ordered, [undefined, ...keys]).summary).toContain(
			'Alex — <Picture 2>, <Picture 3>.'
		);
		expect(buildReferenceSheet([], [undefined, undefined])).toEqual({
			summary: null,
			voices: [],
			castNames: []
		});
	});

	it('keeps an unpictured NPC and nobody else when every picture is gone', () => {
		const { ordered } = atLoad(roster);
		const sheet = buildReferenceSheet(ordered, []);
		expect(sheet.summary).toBe(`CAST
Marek — no reference picture and no voice recording. Describe them in full from this text: An innkeeper. Looks: grey beard
Old Tom — no reference picture and no voice recording. Describe them in full from this text: No written description provided.`);
		expect(sheet.voices).toEqual([]);
	});

	it('finds the highest picture a brief cites', () => {
		expect(highestPictureCited('<Subject 1>: <Picture 2>, <Picture 11>. <picture 3>')).toBe(11);
		expect(highestPictureCited('no tags')).toBe(0);
	});

	it('knows which removals renumber the pictures that stay', () => {
		expect(removalShiftsNumbers(0, 3)).toBe(true);
		expect(removalShiftsNumbers(1, 3)).toBe(true);
		expect(removalShiftsNumbers(2, 3)).toBe(false);
		expect(removalShiftsNumbers(0, 1)).toBe(false);
	});
});
