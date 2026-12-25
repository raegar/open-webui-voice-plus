// Whisper invents text when it is given noise instead of speech: "Thank you.", runs
// of numbers and units, one word over and over, or text in a script the speaker is
// not using. This decides whether a voice mode transcript looks like that rather
// than like something a person said. It errs towards keeping: a dropped sentence is
// lost without the speaker knowing why.
//
// Every pattern here must stay linear. The transcript comes straight from the
// model, and a pattern with nested optional whitespace froze the page on a long run
// of stock phrases followed by one other word.

// Each phrase must be followed by punctuation, a space or the end.
const STOCK = /^(?:(?:thanks|thank you|thankyou|bye|goodbye|you)(?:[-.!,\s]+|$))+$/i;
// A sound description and nothing else: "[Music]", "(silence)", "*laughs*", "♪ Music ♪".
const ANNOTATION = /^[\[(*♪][^\])*♪]*[\])*♪][.!]?$/;
// Sign-offs Whisper learned from video captions. Compared after lower-casing and
// reducing punctuation to single spaces.
const CAPTION_LINES = new Set([
	'thanks for watching',
	'thank you for watching',
	'thank you so much for watching',
	'thanks for watching bye',
	'please subscribe',
	'please subscribe to my channel'
]);
const CAPTION_CREDIT = /^(?:subtitles|captions|transcription|translated) by /;
const CYRILLIC = /[\u0400-\u04ff]/;
const CJK = /[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]/;
// No ASCII letter or digit at all: punctuation, symbols, or another script.
const NO_WORD_CHARS = /^\W+$/;
const TIME = /\b\d{1,2}\s*[ap]\.?m\b\.?/gi;
const TEMPERATURE = /\d+(?:[.,]\d+)?\s*[°º]\s*(?:[cf]\b)?/gi;
// The whole transcript is a number with a short unit, then more of the same. Anchored at
// both ends: "Wake me at 6 or 6 30." has the same shape in its middle.
const REPEATED_MEASUREMENT = /^\d+(?:[.,]\d+)?\s*[a-z]{1,3}(?:\s+[\d.,]+\s*[a-z°]{0,3}){2,}\W*$/i;
const FILLER = new Set([
	'and',
	'the',
	'or',
	'but',
	'so',
	'to',
	'of',
	'a',
	'an',
	'it',
	'is',
	'in',
	'on',
	'at'
]);
const NUMBER = /^\d+(?:[.,]\d+)?$/;
const WORD = /^[a-z'’]+$/i;
// A unit with or without its number: "kg", "5kg", "10%", "mm".
const UNIT = /^(?:\d+(?:[.,]\d+)?)?(?:kg|g|lb|oz|km|m{1,3}|cm|ml|l|%)$/;

const stripPunctuation = (token: string) =>
	token.replace(/^[^\p{L}\p{N}%°º]+|[^\p{L}\p{N}%°º]+$/gu, '');

/** Why the transcript is treated as a hallucination, or null when it should be sent. */
export const hallucinationReason = (text: string | null | undefined): string | null => {
	const t = (text ?? '').trim();
	if (t.length === 0) return 'empty';
	if (CYRILLIC.test(t)) return 'cyrillic';
	if (CJK.test(t)) return 'cjk';
	if (NO_WORD_CHARS.test(t)) return 'punctuation-only';
	if (STOCK.test(t)) return 'stock-phrase';
	if (ANNOTATION.test(t)) return 'annotation';
	const plain = t
		.toLowerCase()
		.replace(/[^a-z0-9']+/g, ' ')
		.trim();
	if (CAPTION_LINES.has(plain) || CAPTION_CREDIT.test(plain)) return 'caption-line';

	const tokens = t
		.toLowerCase()
		.split(/\s+/)
		.map(stripPunctuation)
		.filter((tok) => tok.length > 0);
	if (tokens.length === 0) return 'punctuation-only';

	// Nothing but numbers and units: "5 kg 10 kg 5 kg", "10 %", "mm". A sentence
	// that merely starts with g, l or m is not this.
	if (
		tokens.some((tok) => UNIT.test(tok)) &&
		tokens.every((tok) => UNIT.test(tok) || NUMBER.test(tok))
	) {
		return 'measurement-only';
	}

	// Times and temperatures count only when they are most of what was "said".
	const marks = (t.match(TIME) ?? []).length + (t.match(TEMPERATURE) ?? []).length;
	if (marks > 0) {
		const rest = t
			.replace(TIME, ' ')
			.replace(TEMPERATURE, ' ')
			.split(/\s+/)
			.map(stripPunctuation)
			.filter((tok) => WORD.test(tok));
		if (rest.length === 0 || (marks >= 2 && rest.length < marks)) return 'time-or-temperature';
	}

	const counts = new Map<string, number>();
	for (const tok of tokens) counts.set(tok, (counts.get(tok) ?? 0) + 1);
	const maxCount = Math.max(...counts.values());

	// "and and and and", "the the the"
	if (tokens.length >= 3 && counts.size <= 2 && tokens.every((tok) => FILLER.has(tok))) {
		return 'filler';
	}
	// One token is most of a longer utterance. Six, because people do say "No, no, no, no!"
	// and "Yes, yes, yes, please"; Whisper's loops run much longer.
	if (tokens.length >= 6 && maxCount / tokens.length > 0.6) return 'repeated-token';
	// The same word five times and nothing else.
	if (tokens.length >= 5 && counts.size === 1) return 'repeated-token';

	const digits = tokens.filter((tok) => NUMBER.test(tok));
	// "2 2 3 4 4 5 5 5 10 5 5"
	if (tokens.length >= 4 && digits.length / tokens.length > 0.7) return 'digit-stream';
	// "1 holi 2 holivi 1 loss 1 holi 2 hol Stacy": numbers among short fragments.
	if (digits.length >= 4 && digits.length / tokens.length >= 0.4) {
		const words = tokens.filter((tok) => WORD.test(tok));
		const average = words.length ? words.reduce((sum, w) => sum + w.length, 0) / words.length : 0;
		if (average > 0 && average < 5) return 'digits-and-fragments';
	}
	if (REPEATED_MEASUREMENT.test(t)) return 'repeated-measurement';
	return null;
};

export const isHallucination = (text: string | null | undefined) =>
	hallucinationReason(text) !== null;
