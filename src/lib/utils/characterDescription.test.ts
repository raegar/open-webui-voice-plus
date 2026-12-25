import { describe, expect, it } from 'vitest';

import {
	DESCRIPTION_SYSTEM,
	VISION_SYSTEM,
	appearanceBudget,
	cleanDescription,
	copyName,
	joinAppearance,
	seedPlaceholder,
	splitAppearance
} from './characterDescription';

describe('prompts', () => {
	it('has one for each kind of entry', () => {
		for (const table of [DESCRIPTION_SYSTEM, VISION_SYSTEM]) {
			expect(Object.keys(table).sort()).toEqual(['character', 'location', 'outfit']);
			for (const prompt of Object.values(table)) expect(prompt.trim().length).toBeGreaterThan(200);
		}
	});

	it('ends every vision prompt with the shared rules', () => {
		for (const prompt of Object.values(VISION_SYSTEM)) {
			expect(prompt).toContain('\n\nRules:\n- Describe only what the images show.');
			expect(prompt.endsWith('No markdown, no bullet points, no headings.')).toBe(true);
		}
	});

	it('names the two headings the appearance splitter looks for', () => {
		expect(DESCRIPTION_SYSTEM.character).toContain('\nBackground and personality\n');
		expect(DESCRIPTION_SYSTEM.character).toContain('\nAppearance\n');
		expect(DESCRIPTION_SYSTEM.location).toContain('\nCharacter and use\n');
		expect(DESCRIPTION_SYSTEM.location).toContain('\nAppearance\n');
	});
});

describe('seedPlaceholder', () => {
	it('gives each kind its own example and treats anything else as a character', () => {
		const character = seedPlaceholder('character');
		expect(seedPlaceholder('location')).not.toBe(character);
		expect(seedPlaceholder('outfit')).not.toBe(character);
		expect(seedPlaceholder('something else')).toBe(character);
	});
});

describe('cleanDescription', () => {
	it('drops everything up to the end of a think block', () => {
		expect(cleanDescription('<think>Alex could be tall.</think>\nAlex is short.')).toBe(
			'Alex is short.'
		);
	});

	it('drops a fence around the text', () => {
		expect(cleanDescription('```text\nAlex is short.\n```')).toBe('Alex is short.');
		expect(cleanDescription('```\nAlex is short.\n```\n')).toBe('Alex is short.');
	});

	it('drops bold markers and heading markers but keeps the heading words', () => {
		expect(cleanDescription('## Appearance\n**Alex** is short.\n# Notes')).toBe(
			'Appearance\nAlex is short.\nNotes'
		);
	});

	it('trims', () => {
		expect(cleanDescription('  \nAlex is short.\n  ')).toBe('Alex is short.');
	});
});

describe('splitAppearance', () => {
	it('keeps the whole text as "before" when there is no appearance heading', () => {
		expect(splitAppearance('Alex bakes bread.\n\n')).toEqual({
			before: 'Alex bakes bread.',
			after: ''
		});
	});

	it('cuts an appearance section that runs to the end', () => {
		expect(
			splitAppearance(
				'Background and personality\nAlex bakes bread.\n\nAppearance\nShort, red hair.'
			)
		).toEqual({ before: 'Background and personality\nAlex bakes bread.', after: '' });
	});

	it('stops the section at the next heading and keeps what follows', () => {
		expect(
			splitAppearance(
				'Appearance\nShort, red hair.\n\nBackground and personality\nAlex bakes bread.'
			)
		).toEqual({ before: '', after: 'Background and personality\nAlex bakes bread.' });
		expect(
			splitAppearance('Intro.\n\nAppearance\nBrick walls.\n\nCharacter and use\nA bakery.')
		).toEqual({ before: 'Intro.', after: 'Character and use\nA bakery.' });
	});

	it('accepts a colon after the heading, any case, and padding', () => {
		for (const heading of ['Appearance:', 'APPEARANCE', '  appearance :  ']) {
			expect(splitAppearance(`Alex bakes bread.\n${heading}\nShort, red hair.`)).toEqual({
				before: 'Alex bakes bread.',
				after: ''
			});
		}
	});

	it('does not take a line that starts "Appearance: ..." for the heading', () => {
		// Treating it as one would cut every hand-written paragraph after it.
		const text = 'Appearance: short, red hair\n\nAlex bakes bread and hums.';
		expect(splitAppearance(text)).toEqual({ before: text, after: '' });
	});
});

describe('joinAppearance', () => {
	it('puts the section between what was before and after it', () => {
		expect(joinAppearance('Intro.', 'Short, red hair.', 'Notes.')).toBe(
			'Intro.\n\nAppearance\nShort, red hair.\n\nNotes.'
		);
	});

	it('leaves out an empty side', () => {
		expect(joinAppearance('', 'Short, red hair.', '')).toBe('Appearance\nShort, red hair.');
		expect(joinAppearance('Intro.', 'Short, red hair.', '')).toBe(
			'Intro.\n\nAppearance\nShort, red hair.'
		);
	});

	it('round-trips with splitAppearance', () => {
		const before = 'Background and personality\nAlex bakes bread.';
		const after = 'Character and use\nSeen at the market.';
		const joined = joinAppearance(before, 'Short, red hair.', after);
		expect(splitAppearance(joined)).toEqual({ before, after });
	});
});

describe('appearanceBudget', () => {
	it('gives an outfit the whole limit, since its description is replaced whole', () => {
		expect(appearanceBudget('outfit', 'ignored', 'ignored', 4000)).toBe(4000);
	});

	it('takes off both sides and the heading with its blank lines for other kinds', () => {
		const before = 'x'.repeat(1000);
		const after = 'y'.repeat(500);
		expect(appearanceBudget('character', before, after, 4000)).toBe(4000 - 1500 - 15);
		expect(appearanceBudget('location', '', '', 4000)).toBe(4000 - 15);
	});

	it('leaves room for the joined text to fit the limit exactly', () => {
		const before = 'x'.repeat(1000);
		const after = 'y'.repeat(500);
		const budget = appearanceBudget('character', before, after, 4000);
		expect(joinAppearance(before, 'z'.repeat(budget), after).length).toBeLessThanOrEqual(4000);
	});
});

describe('copyName', () => {
	it('adds "(copy)", then counts up while the name is taken', () => {
		expect(copyName(['Alex'], 'Alex', 200)).toBe('Alex (copy)');
		expect(copyName(['Alex', 'Alex (copy)'], 'Alex', 200)).toBe('Alex (copy 2)');
		expect(copyName(['Alex', 'Alex (copy)', 'Alex (copy 2)'], 'Alex', 200)).toBe('Alex (copy 3)');
	});

	it('shortens a long name so the copy still fits the limit', () => {
		const name = copyName([], 'A'.repeat(200), 200);
		expect(name).toHaveLength(200);
		expect(name.endsWith(' (copy)')).toBe(true);
	});
});
