import { describe, expect, it } from 'vitest';

import {
	MAX_STATE,
	asText,
	cleanMessageText,
	dropOvertakenChanges,
	outfitStateText,
	parseStates,
	recentTranscript,
	resolveStateUpdates,
	type TrackedCharacter
} from './characterStateText';

const tracked = (patch: Partial<TrackedCharacter> & { name: string }): TrackedCharacter => ({
	id: patch.name.toLowerCase(),
	description: '',
	state: '',
	defaultState: '',
	outfitId: '',
	...patch
});

describe('parseStates', () => {
	it('reads a plain object', () => {
		expect(parseStates('{"Alex": "a grey coat"}')).toEqual({ Alex: 'a grey coat' });
	});

	it('reads an object inside a json fence', () => {
		expect(parseStates('```json\n{"Alex": "a grey coat"}\n```')).toEqual({ Alex: 'a grey coat' });
	});

	it('reads an object with prose around it', () => {
		expect(parseStates('Here you go:\n{"Sam": "barefoot"}\nThat is all.')).toEqual({
			Sam: 'barefoot'
		});
	});

	it('treats an answer with no object as no changes', () => {
		expect(parseStates('Nothing changed.')).toEqual({});
		expect(parseStates('')).toEqual({});
	});

	it('treats a list of names as no changes', () => {
		expect(parseStates('["Alex", "Sam"]')).toEqual({});
	});

	it('reads the object out of a list that wraps it', () => {
		expect(parseStates('[{"Alex": "a grey coat"}]')).toEqual({ Alex: 'a grey coat' });
	});

	it('throws on something that looks like an object but is not JSON', () => {
		expect(() => parseStates('{Alex: a grey coat}')).toThrow();
	});
});

describe('resolveStateUpdates', () => {
	it('takes the value given under the exact name', () => {
		expect(resolveStateUpdates([tracked({ name: 'Alex' })], { Alex: 'a grey coat' })).toEqual([
			{ id: 'alex', name: 'Alex', value: 'a grey coat' }
		]);
	});

	it('matches a name that differs only in case or padding', () => {
		expect(resolveStateUpdates([tracked({ name: 'Alex' })], { '  aLEX ': 'a grey coat' })).toEqual([
			{ id: 'alex', name: 'Alex', value: 'a grey coat' }
		]);
	});

	it('matches whole names only, so similar profiles do not swap clothes', () => {
		const both = [tracked({ name: 'Alex', id: 'a' }), tracked({ name: 'Alex (A.I.)', id: 'b' })];
		expect(resolveStateUpdates(both, { 'Alex (A.I.)': 'a silver suit' })).toEqual([
			{ id: 'b', name: 'Alex (A.I.)', value: 'a silver suit' }
		]);
		expect(resolveStateUpdates(both, { Alex: 'a grey coat' })).toEqual([
			{ id: 'a', name: 'Alex', value: 'a grey coat' }
		]);
	});

	it('restores the assigned outfit on DEFAULT, however it is punctuated', () => {
		const sam = tracked({ name: 'Sam', state: 'a towel', defaultState: 'Uniform: navy tunic.' });
		for (const answer of ['DEFAULT', '"DEFAULT"', 'Default.']) {
			expect(resolveStateUpdates([sam], { Sam: answer })).toEqual([
				{ id: 'sam', name: 'Sam', value: 'Uniform: navy tunic.' }
			]);
		}
	});

	it('clears the record on DEFAULT when they wear their own clothes', () => {
		const sam = tracked({ name: 'Sam', state: 'a towel' });
		expect(resolveStateUpdates([sam], { Sam: 'DEFAULT' })).toEqual([
			{ id: 'sam', name: 'Sam', value: '' }
		]);
	});

	it('skips DEFAULT when nothing is recorded and there is no outfit', () => {
		expect(resolveStateUpdates([tracked({ name: 'Sam' })], { Sam: 'DEFAULT' })).toEqual([]);
	});

	it('skips a value equal to what is already recorded', () => {
		const alex = tracked({ name: 'Alex', state: 'a grey coat' });
		expect(resolveStateUpdates([alex], { Alex: ' a grey coat ' })).toEqual([]);
	});

	it('skips values that are not text, or are empty', () => {
		const cast = [
			tracked({ name: 'Alex', state: 'a grey coat' }),
			tracked({ name: 'Sam', state: 'a towel' }),
			tracked({ name: 'Marek', state: 'overalls' })
		];
		expect(resolveStateUpdates(cast, { Alex: null, Sam: '   ', Marek: { now: 'a suit' } })).toEqual(
			[]
		);
	});

	it('leaves out characters the answer does not mention', () => {
		const cast = [tracked({ name: 'Alex' }), tracked({ name: 'Sam' })];
		expect(resolveStateUpdates(cast, { Sam: 'barefoot' })).toEqual([
			{ id: 'sam', name: 'Sam', value: 'barefoot' }
		]);
	});

	it('cuts a value at the length the API accepts', () => {
		const [change] = resolveStateUpdates([tracked({ name: 'Alex' })], {
			Alex: 'x'.repeat(MAX_STATE + 50)
		});
		expect(change.value).toHaveLength(MAX_STATE);
	});
});

describe('dropOvertakenChanges', () => {
	const alex = tracked({ name: 'Alex', state: 'a grey coat', outfitId: 'o1' });
	const change = [{ id: 'alex', name: 'Alex', value: 'a raincoat' }];

	it('keeps a change when nothing was touched meanwhile', () => {
		expect(
			dropOvertakenChanges(
				change,
				[alex],
				[{ id: 'alex', state: 'a grey coat', outfit: { id: 'o1' } }]
			)
		).toEqual(change);
	});

	it('drops a change when the state was retyped by hand meanwhile', () => {
		expect(
			dropOvertakenChanges(
				change,
				[alex],
				[{ id: 'alex', state: 'a red scarf', outfit: { id: 'o1' } }]
			)
		).toEqual([]);
	});

	it('drops a change when another outfit was picked or taken off meanwhile', () => {
		expect(
			dropOvertakenChanges(
				change,
				[alex],
				[{ id: 'alex', state: 'a grey coat', outfit: { id: 'o2' } }]
			)
		).toEqual([]);
		expect(
			dropOvertakenChanges(change, [alex], [{ id: 'alex', state: 'a grey coat', outfit: null }])
		).toEqual([]);
	});

	it('drops a change for a character detached meanwhile', () => {
		expect(dropOvertakenChanges(change, [alex], [])).toEqual([]);
	});

	it('reads a missing state as empty', () => {
		const sam = tracked({ name: 'Sam' });
		const samChange = [{ id: 'sam', name: 'Sam', value: 'barefoot' }];
		expect(dropOvertakenChanges(samChange, [sam], [{ id: 'sam' }])).toEqual(samChange);
	});
});

describe('outfitStateText', () => {
	it('is the name alone when the outfit has no description', () => {
		expect(outfitStateText({ name: ' Uniform ', description: '  ' })).toBe('Uniform');
	});

	it('is the name and the description', () => {
		expect(outfitStateText({ name: 'Uniform', description: ' Navy tunic. ' })).toBe(
			'Uniform: Navy tunic.'
		);
	});

	it('cuts an over-long description at a sentence end', () => {
		const sentence = `${'a'.repeat(98)}. `;
		const text = outfitStateText({ name: 'Uniform', description: sentence.repeat(30) });
		expect(text.length).toBeLessThanOrEqual(MAX_STATE);
		expect(text.length).toBeGreaterThan(MAX_STATE / 2);
		expect(text.endsWith('.')).toBe(true);
	});

	it('cuts at the limit when there is no sentence end to cut at', () => {
		const text = outfitStateText({ name: 'Uniform', description: 'a'.repeat(MAX_STATE * 2) });
		expect(text).toHaveLength(MAX_STATE);
	});
});

describe('asText', () => {
	it('joins the text parts of a multi-part message and ignores the rest', () => {
		expect(
			asText([
				{ type: 'text', text: 'Alex waves.' },
				{ type: 'image_url', image_url: { url: 'data:image/png;base64,AAAA' } },
				{ type: 'text', text: 'Sam nods.' }
			])
		).toBe('Alex waves. Sam nods.');
		expect(asText(undefined)).toBe('');
	});
});

describe('cleanMessageText', () => {
	it('removes a reasoning block and a tool-call block', () => {
		const content =
			'<details type="reasoning" done="true" duration="3">\n<summary>Thought for 3 seconds</summary>\n> She should change into the red dress.\n</details>\nAlex keeps her coat on.\n<details type="tool_calls" done="true" name="search" arguments="{}">\n<summary>Tool Executed</summary>\n</details>';
		expect(cleanMessageText(content)).toBe('Alex keeps her coat on.');
	});

	it('removes a reasoning block that has a code fence inside it', () => {
		const content =
			'<details type="reasoning" done="true">\n```\nplan: red dress\n```\n</details>\nAlex keeps her coat on.';
		expect(cleanMessageText(content)).toBe('Alex keeps her coat on.');
	});

	it('removes inline think blocks', () => {
		expect(cleanMessageText('<think>maybe a hat</think>Sam takes off his boots.')).toBe(
			'Sam takes off his boots.'
		);
	});
});

describe('recentTranscript', () => {
	it('labels each message and strips reasoning from it', () => {
		const text = recentTranscript(
			[
				{ role: 'user', content: 'Alex puts on a raincoat.' },
				{
					role: 'assistant',
					content:
						'<details type="reasoning" done="true">\n<summary>Thought</summary>\n> Perhaps a ball gown instead.\n</details>\n<think>or a hat</think>She zips the raincoat up.'
				}
			],
			4
		);
		expect(text).toBe('User: Alex puts on a raincoat.\n\nAssistant: She zips the raincoat up.');
		expect(text).not.toContain('<details');
		expect(text).not.toContain('ball gown');
	});

	it('leaves out a message that is only reasoning, or empty', () => {
		expect(
			recentTranscript(
				[
					{ role: 'assistant', content: '<details type="reasoning">\nhm\n</details>' },
					{ role: 'user', content: '   ' },
					{ role: 'user', content: 'Go on.' }
				],
				4
			)
		).toBe('User: Go on.');
	});

	it('keeps a very short user message', () => {
		expect(recentTranscript([{ role: 'user', content: 'Yes' }], 4)).toBe('User: Yes');
	});

	it('reads only the last messages asked for', () => {
		const messages = ['one', 'two', 'three'].map((content) => ({ role: 'user', content }));
		expect(recentTranscript(messages, 2)).toBe('User: two\n\nUser: three');
	});

	it('joins the text parts of a multi-part message', () => {
		expect(
			recentTranscript(
				[
					{
						role: 'user',
						content: [
							{ type: 'text', text: 'Sam hands over' },
							{ type: 'image_url', image_url: { url: 'data:image/png;base64,AAAA' } },
							{ type: 'text', text: 'a scarf.' }
						]
					}
				],
				4
			)
		).toBe('User: Sam hands over a scarf.');
	});

	it('is empty when there is nothing to read', () => {
		expect(recentTranscript([], 4)).toBe('');
	});
});
