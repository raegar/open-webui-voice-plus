import { createInstance } from 'i18next';
import { beforeAll, describe, expect, it } from 'vitest';

import {
	PROMPT_MAX,
	TITLE_MAX,
	buildSchedule,
	checkJobForm,
	firingDays,
	formatTime,
	parseSchedule,
	parseTime,
	scheduleSummary,
	type JobDraft,
	type Translate
} from './jobSchedule';

// A real i18next with the app's options and no translations, so the tests also prove that
// none of this module's keys is cut at a ':' or '.' (see src/lib/i18n/keys.test.ts, which
// only sees keys written as `i18n.t('...')`).
let t: Translate;
beforeAll(async () => {
	const instance = createInstance();
	await instance.init({
		lng: 'en-US',
		ns: 'translation',
		returnEmptyString: false,
		interpolation: { escapeValue: false },
		resources: { 'en-US': { translation: {} } }
	});
	t = (key, options) => instance.t(key, options ?? {}) as string;
});

const days = (...on: number[]) => [0, 1, 2, 3, 4, 5, 6].map((day) => on.includes(day));

describe('firingDays', () => {
	it('knows the three words, in any case and with spaces around', () => {
		expect(firingDays('daily')).toEqual([0, 1, 2, 3, 4, 5, 6]);
		expect(firingDays(' Weekdays ')).toEqual([0, 1, 2, 3, 4]);
		expect(firingDays('WEEKENDS')).toEqual([5, 6]);
	});

	it('reads day numbers, sorted and without repeats', () => {
		expect(firingDays('0,2,4')).toEqual([0, 2, 4]);
		expect(firingDays(' 4 , 0,0')).toEqual([0, 4]);
		expect(firingDays('6')).toEqual([6]);
	});

	it('ignores a day number outside the week, as the server does', () => {
		expect(firingDays('1,9')).toEqual([1]);
		expect(firingDays('7')).toEqual([]);
		expect(firingDays('-1,02')).toEqual([2]);
	});

	it('fires on no day when one item is not a number, as the server does', () => {
		expect(firingDays('1,x')).toEqual([]);
		expect(firingDays('0,,2')).toEqual([]);
		expect(firingDays('mon')).toEqual([]);
		expect(firingDays('')).toEqual([]);
		expect(firingDays(null)).toEqual([]);
		expect(firingDays('constructor')).toEqual([]);
	});
});

describe('parseSchedule and buildSchedule', () => {
	it('round-trips every kind of schedule', () => {
		for (const schedule of ['daily', 'weekdays', 'weekends', '0,2,4', '6', '0,1,2,3,4,5,6']) {
			const { type, days } = parseSchedule(schedule);
			expect(buildSchedule(type, days)).toBe(schedule);
		}
	});

	it('shows day numbers as ticked boxes', () => {
		expect(parseSchedule('0,2,4')).toEqual({ type: 'custom', days: days(0, 2, 4) });
		expect(parseSchedule(' 5 , 1 ')).toEqual({ type: 'custom', days: days(1, 5) });
	});

	it('leaves the day boxes clear for the three words', () => {
		expect(parseSchedule('weekdays')).toEqual({ type: 'weekdays', days: days() });
		expect(parseSchedule('Daily')).toEqual({ type: 'daily', days: days() });
	});

	it('shows a schedule that never fires as no day ticked, so it has to be chosen again', () => {
		expect(parseSchedule('junk')).toEqual({ type: 'custom', days: days() });
		expect(parseSchedule('')).toEqual({ type: 'custom', days: days() });
	});

	it('does not turn "custom" with no day ticked into every day', () => {
		expect(buildSchedule('custom', days())).toBeNull();
		expect(buildSchedule('custom', days(3))).toBe('3');
	});

	it('ignores ticked boxes when a word is chosen', () => {
		expect(buildSchedule('weekends', days(0, 1))).toBe('weekends');
	});
});

describe('formatTime and parseTime', () => {
	it('pads to the form a time input uses', () => {
		expect(formatTime(7, 5)).toBe('07:05');
		expect(formatTime(23, 59)).toBe('23:59');
		expect(formatTime(0, 0)).toBe('00:00');
	});

	it('reads a time input value, with or without seconds', () => {
		expect(parseTime('07:05')).toEqual({ hour: 7, minute: 5 });
		expect(parseTime('07:05:00')).toEqual({ hour: 7, minute: 5 });
		expect(parseTime('23:59')).toEqual({ hour: 23, minute: 59 });
		expect(parseTime('00:00')).toEqual({ hour: 0, minute: 0 });
	});

	it('refuses an empty field and a time that does not exist', () => {
		for (const value of ['', '24:00', '7:60', 'ab:cd', '12', '99:00', null, undefined]) {
			expect(parseTime(value)).toBeNull();
		}
	});

	it('round-trips', () => {
		expect(parseTime(formatTime(6, 5))).toEqual({ hour: 6, minute: 5 });
	});
});

describe('scheduleSummary', () => {
	it('names the three words', () => {
		expect(scheduleSummary('daily', 6, 0, t)).toBe('Daily at 06:00');
		expect(scheduleSummary('weekdays', 7, 5, t)).toBe('Weekdays at 07:05');
		expect(scheduleSummary('weekends', 22, 30, t)).toBe('Weekends at 22:30');
	});

	it('lists chosen days by name, Monday first', () => {
		expect(scheduleSummary('4,0,2', 18, 30, t)).toBe('Mon, Wed, Fri at 18:30');
		expect(scheduleSummary('6', 9, 0, t)).toBe('Sun at 09:00');
	});

	it('says so when the stored schedule fires on no day', () => {
		expect(scheduleSummary('junk', 6, 0, t)).toBe('No days chosen, so it never runs');
		expect(scheduleSummary('', 6, 0, t)).toBe('No days chosen, so it never runs');
	});

	it('uses the translation it is given', () => {
		const shout: Translate = (key, options) =>
			key.toUpperCase().replace('{{TIME}}', `${options?.time}`);
		expect(scheduleSummary('daily', 6, 0, shout)).toBe('DAILY AT 06:00');
	});
});

describe('checkJobForm', () => {
	const draft = (changes: Partial<JobDraft> = {}): JobDraft => ({
		title: 'Morning note',
		chat_id: 'chat-1',
		model_id: 'model-1',
		prompt: 'Say good morning',
		scheduleType: 'daily',
		days: days(),
		time: '06:00',
		enabled: true,
		...changes
	});

	it('gives the fields to send for a complete form', () => {
		expect(checkJobForm(draft(), t)).toEqual({
			fields: {
				title: 'Morning note',
				chat_id: 'chat-1',
				model_id: 'model-1',
				prompt: 'Say good morning',
				schedule: 'daily',
				hour: 6,
				minute: 0,
				enabled: true
			},
			problem: null
		});
	});

	it('sends chosen days and the time as numbers', () => {
		const { fields } = checkJobForm(
			draft({ scheduleType: 'custom', days: days(1, 3), time: '18:45', enabled: false }),
			t
		);
		expect(fields).toMatchObject({ schedule: '1,3', hour: 18, minute: 45, enabled: false });
	});

	it('trims the title and the message', () => {
		const { fields } = checkJobForm(draft({ title: '  Note  ', prompt: '\nHello\n' }), t);
		expect(fields).toMatchObject({ title: 'Note', prompt: 'Hello' });
	});

	it('names the first thing missing, from the top of the form down', () => {
		const problem = (changes: Partial<JobDraft>) => checkJobForm(draft(changes), t).problem;
		expect(problem({ title: '   ' })).toBe('Give the job a title');
		expect(problem({ chat_id: '' })).toBe('Choose a chat');
		expect(problem({ model_id: '' })).toBe('Choose a model');
		expect(problem({ prompt: ' \n ' })).toBe('Write the message the job should send');
		expect(problem({ scheduleType: 'custom' })).toBe('Choose at least one day');
		expect(problem({ time: '' })).toBe('Choose a time');
		expect(problem({ title: '', chat_id: '', time: '' })).toBe('Give the job a title');
		expect(problem({ chat_id: '', time: '' })).toBe('Choose a chat');
	});

	it('gives no fields while something is missing', () => {
		expect(checkJobForm(draft({ time: '25:00' }), t).fields).toBeNull();
	});

	it('refuses a title or message over the server limit', () => {
		expect(checkJobForm(draft({ title: 'a'.repeat(TITLE_MAX) }), t).problem).toBeNull();
		expect(checkJobForm(draft({ title: 'a'.repeat(TITLE_MAX + 1) }), t).problem).toBe(
			'The title is too long (500 characters at most)'
		);
		expect(checkJobForm(draft({ prompt: 'a'.repeat(PROMPT_MAX + 1) }), t).problem).toBe(
			'The message is too long (100,000 characters at most)'
		);
	});

	it('counts characters as the server does, not UTF-16 units', () => {
		// Each of these is one character to Python and two units to JavaScript.
		expect(checkJobForm(draft({ title: '\u{1F600}'.repeat(TITLE_MAX) }), t).problem).toBeNull();
	});
});
