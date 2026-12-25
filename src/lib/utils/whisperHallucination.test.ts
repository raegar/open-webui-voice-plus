import { describe, expect, it } from 'vitest';

import { hallucinationReason, isHallucination } from './whisperHallucination';

describe('voice mode transcripts that are sent', () => {
	it.each([
		'Good morning.',
		'Good morning',
		// Short repeats and numbers a person does say.
		'Yes, yes, yes, please',
		'No, no, no, no!',
		'Very very very good',
		'Run, run, run, Sam!',
		'Wake me at 6 or 6 30.',
		'Add 2 and 2 and 3',
		'I am 5 ft 10 and 160 lbs',
		'Thank you very much.',
		'(I think) we should go.',
		"Let's go to the park.",
		'Let me think about that',
		'My name is Alex.',
		'Make me a picture of a castle.',
		'Maybe we should go',
		'May I ask a question',
		'Look at that!',
		'Listen to me',
		'Lights on',
		'Go',
		'Got it',
		'Go north.',
		'Move forward.',
		'Light the torch.',
		'I think I can.',
		'I know I should.',
		'No, no, stop.',
		'In the kitchen.',
		'On the table.',
		'To the left.',
		'It is a dog.',
		'Wake me at 7 am tomorrow please.',
		"It's about 20°C outside today.",
		'I rolled a 4 and a 6',
		'I have 2 cats and 3 dogs',
		'Hello there.',
		"What's the weather like?",
		'What do you think?',
		'Yes.',
		'No.',
		'Okay.',
		'Tell me a story.',
		'Maybe later.',
		'Give me a minute.',
		'Lovely.',
		'Great, thanks.',
		'Can you hear me?',
		'Open the door.',
		"Thanks, that's all.",
		'What time is it?',
		'Me too.',
		'Girl walks into the tavern.',
		'Long story short, I left.',
		'I walk to the door and open it.',
		'It is in the box on the table.',
		'The cat is on the mat.',
		'Go to the shop and get a loaf of bread.',
		'What is 2 plus 2?',
		'2 plus 2 is 4.',
		'Set a timer for 10 minutes.',
		'Meet me at 5pm.',
		"It's 5 pm.",
		'I rolled a 17.',
		'Go go go!',
		'It is on at 9.',
		'Is it in?',
		'And then?',
		'So it is.',
		'Look, a 100% chance of rain.',
		'100% sure',
		'Mm-hmm.',
		"I'll take 2 kg of apples and 3 litres of milk.",
		'I need 2 kg of flour and 3 eggs',
		'My number is 555 0100.',
		'Turn left in 200 m.',
		'It was 30 degrees yesterday.',
		'Thank you, Sam.',
		'Thank you for that, it really helped',
		'Thank you so much',
		'Thanks for the help.',
		'You are right.',
		'You know',
		'Bye for now.'
	])('keeps %j', (text) => {
		expect(hallucinationReason(text)).toBeNull();
		expect(isHallucination(text)).toBe(false);
	});
});

describe('voice mode transcripts that are dropped as noise', () => {
	it.each([
		// Caption sign-offs and sound descriptions Whisper produces from noise.
		'Thanks for watching!',
		'Thank you for watching.',
		'Thank you so much for watching!',
		'Please subscribe.',
		'Subtitles by the Amara.org community',
		'Bye-bye.',
		'Thank you. Bye-bye.',
		'[Music]',
		'(music)',
		'♪ Music ♪',
		'[BLANK_AUDIO]',
		'(silence)',
		'[ Silence ]',
		'*laughs*',
		'(applause)',
		'no no no no no no no no',
		// The examples named in the comments of the filter this module replaced.
		'2 2 3 4 4 5 5 5 10 5 5',
		'1 holi 2 holivi 1 loss 1 holi 2 hol Stacy',
		'and and and and',
		'the the the',
		'4PM 12am 4PM',
		'2.5°C 4.5°F 2.5°C',
		'5 kg 10 kg 5 kg',
		// Stock phrases.
		'Thank you.',
		'Thank you...',
		'Thank you. Thank you.',
		'Thank you, thank you.',
		'thanks',
		'Bye.',
		'Bye bye',
		'you',
		'You.',
		'Thanks. Bye.',
		// Nothing said.
		'',
		'   ',
		'...',
		' . . . ',
		'?!',
		'♪',
		// Another script.
		'Спасибо за просмотр',
		'Hello Привет',
		'ご視聴ありがとうございました',
		'谢谢 谢谢',
		// Times, temperatures and measurements with nothing around them.
		'4PM',
		'4pm 5pm',
		'12 am 4 pm',
		'20°',
		'5 kg',
		'5kg',
		'10%',
		'10 %',
		'1.5 kg, 2 kg.',
		'1.5 kg 2 lb 3 oz 4 g',
		'mm',
		'Mmm.',
		// Repeats and number runs.
		'no no no no no',
		'so so so',
		'3 4 5 6',
		'7 3 9 1 4 2'
	])('drops %j', (text) => {
		expect(hallucinationReason(text)).not.toBeNull();
		expect(isHallucination(text)).toBe(true);
	});

	it('tolerates a missing transcript', () => {
		expect(hallucinationReason(null)).toBe('empty');
		expect(hallucinationReason(undefined)).toBe('empty');
	});

	it.each([
		['the the the', 'filler'],
		['4PM 12am 4PM', 'time-or-temperature'],
		['Thank you.', 'stock-phrase'],
		['5 kg 10 kg 5 kg', 'measurement-only'],
		['3 4 5 6', 'digit-stream'],
		['1 holi 2 holivi 1 loss 1 holi 2 hol Stacy', 'digits-and-fragments'],
		['no no no no no', 'repeated-token'],
		['[Music]', 'annotation'],
		['Thanks for watching!', 'caption-line'],
		['5 st 10 tbs 5 st', 'repeated-measurement'],
		['Спасибо за просмотр', 'cyrillic'],
		['谢谢 谢谢', 'cjk'],
		['...', 'punctuation-only']
	])('gives the rule that dropped %j as %s', (text, reason) => {
		expect(hallucinationReason(text)).toBe(reason);
	});
});

describe('long transcripts', () => {
	// The filter this replaced took seconds on sixteen stock phrases followed by one
	// other word and never finished on twenty, which froze the page.
	it.each([
		['stock phrases then a word', 'Thank you. Bye. '.repeat(200) + 'Okay.', false],
		['measurements then a word', '5 kg 10 kg '.repeat(200) + 'okay', true],
		['dots then a letter', '. '.repeat(400) + 'a', false],
		['stock phrases only', 'Thank you. '.repeat(200), true]
	])('stays fast on %s', (_name, text, dropped) => {
		const started = Date.now();
		expect(isHallucination(text)).toBe(dropped);
		expect(Date.now() - started).toBeLessThan(500);
	});
});
