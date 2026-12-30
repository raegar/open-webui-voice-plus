import { describe, expect, it } from 'vitest';

import {
	SCENE_CRAFT_RULES,
	countSpokenLines,
	dialogueLineBudget,
	sceneCraftSystemRules,
	spokenLinesConstraint
} from './sceneCraft';

describe('the detailed drafting option', () => {
	it('adds nothing to the drafting request while it is off', () => {
		expect(sceneCraftSystemRules(false)).toBe('');
		expect(spokenLinesConstraint(false, 10)).toBe('');
	});

	it('appends the rules to the system prompt as their own paragraph when on', () => {
		expect(sceneCraftSystemRules(true)).toBe(`\n\n${SCENE_CRAFT_RULES}`);
	});

	it('gives the spoken-line limit as one whole constraint line when on', () => {
		expect(spokenLinesConstraint(true, 10)).toBe(
			'- Separate spoken lines: 2 at most, each short, with a beat left after it for a reaction\n'
		);
		expect(spokenLinesConstraint(true, 15)).toContain('3 at most');
	});
});

describe('dialogueLineBudget', () => {
	it('allows one spoken line for each five seconds', () => {
		expect([3, 5, 10, 15].map(dialogueLineBudget)).toEqual([1, 1, 2, 3]);
	});

	it('never drops below one line', () => {
		expect(dialogueLineBudget(1)).toBe(1);
		expect(dialogueLineBudget(0)).toBe(1);
	});
});

describe('countSpokenLines', () => {
	it('counts one line for each dialogue tag', () => {
		const brief =
			'<Subject 1> says <d>[English] Sit down.</d> then <Subject 2> answers <d>[English] No.</d>';
		expect(countSpokenLines(brief)).toBe(2);
	});

	it('counts a tag that spans lines and ignores its case', () => {
		expect(countSpokenLines('<D>[English] One\ntwo.</D>')).toBe(1);
	});

	it('does not count a tag with no words in it', () => {
		expect(countSpokenLines('<d>[English] </d> and <d></d>')).toBe(0);
	});

	it('counts nothing in a brief without dialogue tags', () => {
		expect(countSpokenLines('[0s-5s] Alex says "hello" to Sam.')).toBe(0);
		expect(countSpokenLines('')).toBe(0);
	});
});

describe('SCENE_CRAFT_RULES', () => {
	it('tells the drafter not to ask for real-time pacing in words', () => {
		expect(SCENE_CRAFT_RULES).toContain('never write "real time"');
	});

	it('never lets a premise change what happens', () => {
		expect(SCENE_CRAFT_RULES).toContain('Never change what happens to suit a premise.');
	});
});
