import { describe, expect, it } from 'vitest';

import { MEMORY_FILTER_ID, isRecordingMemory, setMemoryRecording } from './memoryFilter';

describe('isRecordingMemory', () => {
	it('is off when nothing is selected', () => {
		expect(isRecordingMemory([])).toBe(false);
		expect(isRecordingMemory(null)).toBe(false);
		expect(isRecordingMemory(undefined)).toBe(false);
	});

	it('is off when only other filters are selected', () => {
		expect(isRecordingMemory(['translate', 'persistent_memory'])).toBe(false);
	});

	it('is on when the memory pipeline is among the selected filters', () => {
		expect(isRecordingMemory([MEMORY_FILTER_ID])).toBe(true);
		expect(isRecordingMemory(['translate', MEMORY_FILTER_ID, 'shorten'])).toBe(true);
	});
});

describe('setMemoryRecording', () => {
	it('names the pipeline the way the server and the pipeline itself expect', () => {
		// The id is matched as text by the pipeline and by the backend filter toggle.
		expect(MEMORY_FILTER_ID).toBe('persistent_memory_filter');
	});

	it('switches on by adding the id after the others, as the menu always did', () => {
		expect(setMemoryRecording([], true)).toEqual([MEMORY_FILTER_ID]);
		expect(setMemoryRecording(['translate', 'shorten'], true)).toEqual([
			'translate',
			'shorten',
			MEMORY_FILTER_ID
		]);
	});

	it('switches off by removing only that id', () => {
		expect(setMemoryRecording([MEMORY_FILTER_ID], false)).toEqual([]);
		expect(setMemoryRecording(['translate', MEMORY_FILTER_ID, 'shorten'], false)).toEqual([
			'translate',
			'shorten'
		]);
	});

	it('never lists the id twice and leaves an unchanged state as it is', () => {
		expect(setMemoryRecording(['translate', MEMORY_FILTER_ID], true)).toEqual([
			'translate',
			MEMORY_FILTER_ID
		]);
		expect(setMemoryRecording([MEMORY_FILTER_ID, MEMORY_FILTER_ID], true)).toEqual([
			MEMORY_FILTER_ID
		]);
		expect(setMemoryRecording(['translate'], false)).toEqual(['translate']);
	});

	it('treats a missing list as empty', () => {
		expect(setMemoryRecording(null, true)).toEqual([MEMORY_FILTER_ID]);
		expect(setMemoryRecording(undefined, false)).toEqual([]);
	});

	it('returns a new list and leaves the one it was given alone', () => {
		const ids = ['translate'];
		const next = setMemoryRecording(ids, true);
		expect(next).not.toBe(ids);
		expect(ids).toEqual(['translate']);
	});

	it('toggles like the menu switch', () => {
		let ids: string[] = ['translate'];
		ids = setMemoryRecording(ids, !isRecordingMemory(ids));
		expect(isRecordingMemory(ids)).toBe(true);
		ids = setMemoryRecording(ids, !isRecordingMemory(ids));
		expect(ids).toEqual(['translate']);
	});
});
