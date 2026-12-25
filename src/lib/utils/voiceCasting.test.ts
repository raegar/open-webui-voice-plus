import { describe, expect, it } from 'vitest';

import {
	audioOwners,
	dialogueSpeakers,
	pruneUnspokenVoices,
	removeAudioClaims,
	silenceProductionPrompt,
	SILENT_SHOT_NOTE,
	splitSentences
} from './voiceCasting';

const brief = (definitions: string, description: string) => `subject_definitions:
${definitions}

summary:
[reference generation] A tense meeting. Clear intelligible speech takes priority.

retention_analysis:
- <Subject 1>: fully_preserved.

detailed_description:
${description}

overall_soundscape:
Quiet room tone.

non_diegetic_music:
N/A`;

const definitions = `- <Subject 1> (Nina): A woman in her thirties. <Picture 1>. Voice: <Audio 1> (timbre and delivery only).
- <Subject 2> (Ben): A tall man in his forties. <Picture 2>, <Picture 3>. His voice is <Audio 2>, providing timbre only.
- <Subject 3> (Cole): A man in his early thirties with dark hair. <Picture 4>. No voice recording; a low, gravelly baritone.`;

describe('voice casting', () => {
	it('maps each recording to the subject it is defined for', () => {
		expect(audioOwners(brief(definitions, ''))).toEqual(
			new Map([
				[1, 1],
				[2, 2]
			])
		);
	});

	it('finds each line’s speaker within its own sentence', () => {
		const text = brief(
			definitions,
			`[Shot 1] A two-shot of <Subject 1> and <Subject 2>. <Subject 1> whispers <d>[English] Maybe we shouldn't.</d> <Subject 2> leans closer.
[Shot 2] At 00:06.000 The door swings open. <Subject 3> shouts <d>[English] Nina!</d>`
		);
		expect(dialogueSpeakers(text)).toEqual(new Set([1, 3]));
	});

	it('gives up when a line has no tagged speaker in its sentence', () => {
		const text = brief(
			definitions,
			`[Shot 1] <Subject 3> strides in. He shouts <d>[English] Nina!</d>`
		);
		expect(dialogueSpeakers(text)).toBeNull();
	});

	it('drops a silent character’s voice so the NPC cannot borrow it', () => {
		const text = brief(
			definitions,
			`[Shot 1] <Subject 1> whispers <d>[English] Maybe we shouldn't.</d>
[Shot 2] At 00:06.000 <Subject 3> shouts <d>[English] Nina!</d> <Subject 2> steps back.`
		);
		const result = pruneUnspokenVoices(text, ['voice-ada', 'voice-ben']);
		expect(result.voiceIds).toEqual(['voice-ada']);
		expect(result.dropped).toBe(1);
		expect(result.brief).not.toContain('<Audio 2>');
		expect(result.brief).toContain('Voice: <Audio 1> (timbre and delivery only).');
		expect(result.brief).toContain('<Picture 2>, <Picture 3>.');
		expect(result.brief).toContain('<Subject 2> does not speak in this clip.');
	});

	it('renumbers the recordings that remain', () => {
		const text = brief(
			definitions,
			`[Shot 1] <Subject 2> says <d>[English] Not now.</d> <Subject 3> answers <d>[English] Now.</d>`
		);
		const result = pruneUnspokenVoices(text, ['voice-ada', 'voice-ben']);
		expect(result.voiceIds).toEqual(['voice-ben']);
		expect(result.brief).toContain('His voice is <Audio 1>, providing timbre only.');
		expect(result.brief).not.toContain('<Audio 2>');
		expect(result.brief).toContain('<Subject 1> does not speak in this clip.');
	});

	it('drops a recording the brief never cites, even without tagged speakers', () => {
		const text = brief(
			`- <Subject 1>: A woman. <Picture 1>. Voice: <Audio 1>.
- <Subject 2>: A man. <Picture 2>. Silent in this clip.`,
			`[Shot 1] She says <d>[English] Hello.</d>`
		);
		const result = pruneUnspokenVoices(text, ['voice-ada', 'voice-ben']);
		expect(result.voiceIds).toEqual(['voice-ada']);
		expect(result.brief).toContain('Voice: <Audio 1>.');
	});

	it('keeps every voice when the speakers cannot be told apart', () => {
		const text = brief(
			definitions,
			`[Shot 1] <Subject 3> strides in. He shouts <d>[English] Nina!</d>`
		);
		const result = pruneUnspokenVoices(text, ['voice-ada', 'voice-ben']);
		expect(result).toEqual({ brief: text, voiceIds: ['voice-ada', 'voice-ben'], dropped: 0 });
	});
});

// The pruner once rebuilt each line from a pattern that only matched text ending in
// punctuation followed by a space, so "<d>[English] words.</d>" lost everything
// before the full stop. These pin the brief itself, not just the tags.
describe('pruning keeps the brief whole', () => {
	const cast = `- <Subject 1> (Alex): A woman in her thirties, approx. 1.85m tall. <Picture 1>. Voice: <Audio 1> (timbre and delivery only).
- <Subject 2> (Sam): A tall man in his forties. <Picture 2>, <Picture 3>. His voice is <Audio 2>, providing timbre only.
- <Subject 3> (Marek): A man in his early thirties with dark hair. <Picture 4>. No voice recording; a low, gravelly baritone.`;
	const shots = `[Shot 1] <Subject 1> whispers <d>[English] Maybe we shouldn't. Not yet.</d>
[Shot 2] At 00:06.000 <Subject 3> shouts <d>[English] Alex!</d> <Subject 2> steps back.`;

	it('splits every line into pieces that join back to it', () => {
		const text = `${brief(cast, shots)}\nWait...what? Yes. \n   \n`;
		for (const line of text.split('\n')) {
			expect(splitSentences(line).join('')).toBe(line);
		}
	});

	it('keeps a spoken line, its speaker and its timestamp in one piece', () => {
		const line = shots.split('\n')[1];
		expect(splitSentences(line)).toEqual([line]);
	});

	it('keeps every spoken line, shot marker and timestamp when a voice is dropped', () => {
		const text = brief(cast, shots);
		const result = pruneUnspokenVoices(text, ['voice-a', 'voice-b']);
		expect(result.voiceIds).toEqual(['voice-a']);
		expect(result.dropped).toBe(1);
		for (const line of shots.split('\n')) expect(result.brief).toContain(line);
		expect(result.brief).toContain('approx. 1.85m tall.');
		expect(result.brief.match(/<d>/g)).toHaveLength(2);
		expect(result.brief.match(/<\/d>/g)).toHaveLength(2);
		expect(result.brief).not.toContain('<Audio 2>');
		// Every line that never mentioned a recording comes through untouched.
		const outputLines = result.brief.split('\n');
		for (const line of text.split('\n').filter((item) => !/<Audio\s*\d+>/.test(item))) {
			expect(outputLines).toContain(line);
		}
		// And the only thing taken from the silent character is the sentence about his voice.
		expect(outputLines).toContain(
			'- <Subject 2> (Sam): A tall man in his forties. <Picture 2>, <Picture 3>.'
		);
	});

	it('changes nothing but the tag numbers when the first voice is the one dropped', () => {
		const text = brief(cast, `[Shot 1] <Subject 2> says <d>[English] Not now. Later.</d>`);
		const result = pruneUnspokenVoices(text, ['voice-a', 'voice-b']);
		expect(result.voiceIds).toEqual(['voice-b']);
		expect(result.brief).toContain('[Shot 1] <Subject 2> says <d>[English] Not now. Later.</d>');
		expect(result.brief).toContain('His voice is <Audio 1>, providing timbre only.');
		expect(result.brief).toContain(
			'- <Subject 1> (Alex): A woman in her thirties, approx. 1.85m tall. <Picture 1>.\n'
		);
	});

	it('takes only the tag out of a sentence that carries a spoken line', () => {
		const text = brief(
			cast,
			`[Shot 1] <Subject 1> says <d>[English] No. Not now.</d> while <Subject 2>, heard as <Audio 2>, stays silent. He leaves.`
		);
		const result = pruneUnspokenVoices(text, ['voice-a', 'voice-b']);
		expect(result.brief).toContain(
			'[Shot 1] <Subject 1> says <d>[English] No. Not now.</d> while <Subject 2>, heard as, stays silent. He leaves.'
		);
	});

	it('keeps a subject whose pictures and recording share one sentence', () => {
		const text = brief(
			`- <Subject 1> (Alex): a woman shown in <Picture 1>, voiced by <Audio 1>.
- <Subject 2> (Sam): a man shown in <Picture 2>, voiced by <Audio 2>.`,
			`[Shot 1] <Subject 2> says <d>[English] Not now.</d>`
		);
		const result = pruneUnspokenVoices(text, ['voice-a', 'voice-b']);
		expect(result.voiceIds).toEqual(['voice-b']);
		expect(result.brief).toContain(
			'- <Subject 1> (Alex): a woman shown in <Picture 1>, voiced by.'
		);
		expect(result.brief).toContain(
			'- <Subject 2> (Sam): a man shown in <Picture 2>, voiced by <Audio 1>.'
		);
	});

	it('keeps the opening of a subject entry that names the dropped recording', () => {
		const text = brief(
			`- <Subject 1> (Alex): A woman voiced by <Audio 1>. She wears a grey coat.
- <Subject 2> (Sam): A man. His voice is <Audio 2>.`,
			`[Shot 1] <Subject 2> says <d>[English] Not now.</d>`
		);
		const result = pruneUnspokenVoices(text, ['voice-a', 'voice-b']);
		expect(result.brief).toContain(
			'- <Subject 1> (Alex): A woman voiced by. She wears a grey coat.'
		);
		expect(result.brief).toContain('- <Subject 2> (Sam): A man. His voice is <Audio 1>.');
	});

	it('leaves the brief whole when a recording is attached but never cited', () => {
		const text = `subject_definitions:
- <Subject 1>: A woman. <Picture 1>.

detailed_description:
[Shot 1] <Subject 1> says <d>[English] Hello.</d>`;
		expect(pruneUnspokenVoices(text, ['voice-a'])).toEqual({
			brief: text,
			voiceIds: [],
			dropped: 1
		});
	});

	it('leaves text with no recording tags exactly as written', () => {
		const text =
			'[0s-3s] A woman walks at 1.5 m/s. She says "Hello there." Rain falls.\n[3s-5s] She stops.';
		expect(removeAudioClaims(text, () => true)).toBe(text);
	});
});

describe('marking a brief with no spoken lines as silent', () => {
	it('adds the note to a brief with no recording claims and changes nothing else', () => {
		const text =
			'[0s-3s] A woman walks at 1.5 m/s. She says "Hello there." Rain falls.\n[3s-5s] She stops.';
		expect(silenceProductionPrompt(`  ${text}\n`)).toBe(`${text}\n\n${SILENT_SHOT_NOTE}`);
	});

	it('adds the note once, however often it is applied', () => {
		const text = `[Shot 1] She nods.\n- <Subject 1>: A woman. <Picture 1>. Their speaking voice is <Audio 1>.`;
		const once = silenceProductionPrompt(text);
		expect(once).toBe(
			`[Shot 1] She nods.\n- <Subject 1>: A woman. <Picture 1>.\n\n${SILENT_SHOT_NOTE}`
		);
		expect(silenceProductionPrompt(once)).toBe(once);
	});

	it('keeps the shot marker and timestamp of a sentence that names a recording', () => {
		expect(
			silenceProductionPrompt(
				'[Shot 2] At 00:06.000 <Subject 1>, whose voice is <Audio 1>, nods slowly. She waits.'
			)
		).toBe(
			`[Shot 2] At 00:06.000 <Subject 1>, whose voice is, nods slowly. She waits.\n\n${SILENT_SHOT_NOTE}`
		);
	});

	it('keeps the wording of the note sent to the video model', () => {
		expect(SILENT_SHOT_NOTE).toBe(
			'No character speaks in this shot. There is no dialogue and no voice-over: all voices are silent, and the audio contains only ambience and physical sounds.'
		);
	});
});
