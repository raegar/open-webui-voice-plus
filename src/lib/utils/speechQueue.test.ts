import { describe, expect, it } from 'vitest';

import { nextSpeechStep } from './speechQueue';

const state = (over: Partial<Parameters<typeof nextSpeechStep>[0]> = {}) => ({
	hasSentence: false,
	ready: false,
	failed: false,
	finished: false,
	...over
});

describe('nextSpeechStep', () => {
	it('plays a sentence whose audio is ready', () => {
		expect(nextSpeechStep(state({ hasSentence: true, ready: true }))).toBe('play');
	});

	it('waits for audio that is still being made', () => {
		expect(nextSpeechStep(state({ hasSentence: true }))).toBe('wait');
		expect(nextSpeechStep(state({ hasSentence: true, finished: true }))).toBe('wait');
	});

	it('skips a sentence whose audio failed instead of waiting for it for ever', () => {
		expect(nextSpeechStep(state({ hasSentence: true, failed: true }))).toBe('skip');
		expect(nextSpeechStep(state({ hasSentence: true, failed: true, finished: true }))).toBe('skip');
	});

	it('plays audio that arrived after an earlier failure of the same sentence', () => {
		expect(nextSpeechStep(state({ hasSentence: true, ready: true, failed: true }))).toBe('play');
	});

	it('waits for more of a reply that is still being written', () => {
		expect(nextSpeechStep(state())).toBe('wait');
	});

	it('ends when the reply is complete and nothing is left to speak', () => {
		expect(nextSpeechStep(state({ finished: true }))).toBe('done');
	});

	// An image-only or empty reply sends no sentence at all, so the queue never
	// exists; the loop used to wait on it until the next reply.
	it('ends a reply that never had a sentence', () => {
		expect(nextSpeechStep(state({ hasSentence: false, finished: true }))).toBe('done');
	});

	it('runs a reply through to the end when one sentence cannot be spoken', () => {
		const queue = ['One.', 'FAIL two.', 'Three.'];
		const log: string[] = [];
		for (let turn = 0; turn < 10; turn++) {
			const sentence = queue[0];
			const step = nextSpeechStep({
				hasSentence: sentence !== undefined,
				ready: sentence !== undefined && !sentence.startsWith('FAIL'),
				failed: sentence !== undefined && sentence.startsWith('FAIL'),
				finished: true
			});
			log.push(step === 'play' || step === 'skip' ? `${step} ${queue.shift()}` : step);
			if (step === 'done') break;
		}
		expect(log).toEqual(['play One.', 'skip FAIL two.', 'play Three.', 'done']);
	});
});
