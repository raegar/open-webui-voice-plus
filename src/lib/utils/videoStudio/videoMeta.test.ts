import { describe, expect, it } from 'vitest';

import { sceneReferencesInUse, workflowModeOfVideo, type WorkflowMode } from './videoMeta';

describe('the studio mode of a stored clip', () => {
	it('reads the mode a finished job reports', () => {
		expect(workflowModeOfVideo({ mode: 'image' })).toBe('first');
		expect(workflowModeOfVideo({ mode: 'first-last' })).toBe('first-last');
		expect(workflowModeOfVideo({ mode: 'reference' })).toBe('reference');
		expect(workflowModeOfVideo({ mode: 'text' })).toBe('text');
	});

	it('reads the frame flags of a history item that only reports the submitted mode', () => {
		expect(workflowModeOfVideo({ mode: 'text', has_first_frame: true })).toBe('first');
		expect(workflowModeOfVideo({ mode: 'text', has_first_frame: true, has_last_frame: true })).toBe(
			'first-last'
		);
		expect(workflowModeOfVideo({ mode: 'reference', reference_image_count: 3 })).toBe('reference');
		expect(
			workflowModeOfVideo({
				mode: 'text',
				has_first_frame: false,
				has_last_frame: false,
				reference_image_count: 0
			})
		).toBe('text');
	});

	it('gives the same answer when history reports the frame mode and the flags together', () => {
		expect(workflowModeOfVideo({ mode: 'image', has_first_frame: true })).toBe('first');
		expect(
			workflowModeOfVideo({ mode: 'first-last', has_first_frame: true, has_last_frame: true })
		).toBe('first-last');
	});

	it('treats a clip with nothing recorded as text', () => {
		expect(workflowModeOfVideo({})).toBe('text');
	});
});

describe('the scene references that apply in a mode', () => {
	const sheet = 'CAST\nAlex — <Picture 1>. Their speaking voice is <Audio 1>. A tall woman.';
	const voices = ['voice-alex'];

	it('passes the sheet and recordings through untouched in reference mode', () => {
		const inUse = sceneReferencesInUse('reference', sheet, voices);
		expect(inUse.sheet).toBe(sheet);
		expect(inUse.voices).toBe(voices);
	});

	it('uses neither in a mode that sends no pictures or audio', () => {
		for (const mode of ['text', 'first', 'first-last'] as WorkflowMode[]) {
			expect(sceneReferencesInUse(mode, sheet, voices)).toEqual({ sheet: null, voices: [] });
		}
	});

	it('has nothing to use when no scene was handed over', () => {
		expect(sceneReferencesInUse('reference', null, [])).toEqual({ sheet: null, voices: [] });
	});
});
