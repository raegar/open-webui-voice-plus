import { describe, expect, it } from 'vitest';

import { pruneUnspokenVoices } from '$lib/utils/voiceCasting';

import { createSentBriefs } from './sentBriefs';

const written = `subject_definitions:
- <Subject 1> (Alex): A woman. <Picture 1>. Her voice is <Audio 1>.
- <Subject 2> (Sam): A man. <Picture 2>. His voice is <Audio 2>.

summary:
[reference generation] A short exchange.

detailed_description:
[Shot 1] <Subject 2> says <d>[English] Not now.</d> <Subject 1> looks away.`;
const voices = ['voice-alex', 'voice-sam'];

describe('reusing a brief that was sent with voices left out', () => {
	it('would send the wrong voice if the stored brief were pruned again', () => {
		const sent = pruneUnspokenVoices(written, voices);
		expect(sent.voiceIds).toEqual(['voice-sam']);
		// The hazard this module exists for: the stored brief now calls Sam's voice
		// <Audio 1>, which is Alex's recording in the list still attached.
		expect(pruneUnspokenVoices(sent.brief, voices).voiceIds).toEqual(['voice-alex']);
	});

	it('hands back the brief as it was written, so another take uses the same voice', () => {
		const briefs = createSentBriefs();
		const sent = pruneUnspokenVoices(written, voices);
		briefs.remember(sent.brief, written);
		const reused = briefs.forReuse(sent.brief);
		expect(reused).toBe(written);
		expect(pruneUnspokenVoices(reused, voices).voiceIds).toEqual(['voice-sam']);
	});

	it('uses the stored brief for a clip from another visit or one sent unchanged', () => {
		const briefs = createSentBriefs();
		briefs.remember('same', 'same');
		expect(briefs.forReuse('same')).toBe('same');
		expect(briefs.forReuse('from history')).toBe('from history');
	});
});
