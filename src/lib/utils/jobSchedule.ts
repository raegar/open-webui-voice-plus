// The Jobs page's rules: which days a schedule covers, how it reads in a sentence, and what
// still stops the form from being saved. Kept out of the components so they can be tested.
//
// They follow backend/open_webui/utils/schedule_rules.py (runs_on, clean_job_fields), which
// stays the authority: the server checks every save again and answers with its own sentence.
import type { ScheduledJobForm } from '$lib/apis/scheduled-jobs';

export type ScheduleType = 'daily' | 'weekdays' | 'weekends' | 'custom';

/** i18next's `t`, or anything that fills `{{name}}` in a key the same way. */
export type Translate = (key: string, options?: Record<string, unknown>) => string;

/** Short day names in the server's numbering: Monday is 0 (Python's weekday()). */
export const DAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

// The same limits as schedule_rules.py.
export const TITLE_MAX = 500;
export const PROMPT_MAX = 100_000;

const EVERY_DAY = [0, 1, 2, 3, 4, 5, 6];
const WORDS = new Map<string, number[]>([
	['daily', EVERY_DAY],
	['weekdays', [0, 1, 2, 3, 4]],
	['weekends', [5, 6]]
]);

const normalised = (schedule: string | null | undefined) => (schedule ?? '').trim().toLowerCase();

/**
 * The weekdays (Monday is 0) a stored schedule fires on, decided the way the server's
 * runs_on decides it: a day number outside 0-6 is ignored, and one item that is not a
 * number means the job fires on no day at all.
 */
export const firingDays = (schedule: string | null | undefined): number[] => {
	const text = normalised(schedule);
	const named = WORDS.get(text);
	if (named) return named;
	const items = text.split(',').map((item) => item.trim());
	if (!items.every((item) => /^[+-]?\d+$/.test(item))) return [];
	const numbers = items.map(Number);
	return EVERY_DAY.filter((day) => numbers.includes(day));
};

/** A stored schedule as the form shows it: one of the three words, or ticked days. */
export const parseSchedule = (
	schedule: string | null | undefined
): { type: ScheduleType; days: boolean[] } => {
	const text = normalised(schedule);
	const type = WORDS.has(text) ? (text as ScheduleType) : 'custom';
	const firing = type === 'custom' ? firingDays(text) : [];
	return { type, days: EVERY_DAY.map((day) => firing.includes(day)) };
};

/** The schedule to store for the form's choice, or null while no day is ticked. */
export const buildSchedule = (type: ScheduleType, days: boolean[]): string | null => {
	if (type !== 'custom') return type;
	const picked = EVERY_DAY.filter((day) => days[day]);
	return picked.length ? picked.join(',') : null;
};

const padTwo = (n: number) => `${n}`.padStart(2, '0');

/** 7, 5 -> "07:05", the value of a time input. */
export const formatTime = (hour: number, minute: number): string =>
	`${padTwo(hour)}:${padTwo(minute)}`;

/** The hour and minute of a time input's value ("07:05" or "07:05:00"), or null. */
export const parseTime = (
	value: string | null | undefined
): { hour: number; minute: number } | null => {
	const match = /^(\d{1,2}):(\d{2})(?::\d{2}(?:\.\d+)?)?$/.exec((value ?? '').trim());
	if (!match) return null;
	const hour = Number(match[1]);
	const minute = Number(match[2]);
	return hour <= 23 && minute <= 59 ? { hour, minute } : null;
};

/** When a job runs, in a sentence for its row: "Weekdays at 06:00", "Mon, Wed at 18:30". */
export const scheduleSummary = (
	schedule: string | null | undefined,
	hour: number,
	minute: number,
	t: Translate
): string => {
	const time = formatTime(hour, minute);
	const text = normalised(schedule);
	if (text === 'daily') return t('Daily at {{time}}', { time });
	if (text === 'weekdays') return t('Weekdays at {{time}}', { time });
	if (text === 'weekends') return t('Weekends at {{time}}', { time });
	const days = firingDays(text).map((day) => t(DAY_NAMES[day]));
	// Only a job saved before the form was checked can be in this state.
	if (!days.length) return t('No days chosen, so it never runs');
	return t('{{days}} at {{time}}', { days: days.join(', '), time });
};

/** The job form as the editor holds it. */
export type JobDraft = {
	title: string;
	chat_id: string;
	model_id: string;
	prompt: string;
	scheduleType: ScheduleType;
	days: boolean[];
	/** The time input's value, "HH:MM". */
	time: string;
	enabled: boolean;
};

// Python counts characters where JavaScript counts UTF-16 units; only count the slow way
// when the quick one is over the limit.
const longerThan = (text: string, max: number) => text.length > max && [...text].length > max;

/**
 * Check the form the way the server will. Returns the fields to send, or the first thing
 * still missing (from the top of the form down) as a sentence to show next to Save.
 */
export const checkJobForm = (
	draft: JobDraft,
	t: Translate
): { fields: ScheduledJobForm; problem: null } | { fields: null; problem: string } => {
	const problem = (text: string) => ({ fields: null, problem: text });

	const title = draft.title.trim();
	if (!title) return problem(t('Give the job a title'));
	if (longerThan(title, TITLE_MAX)) {
		return problem(t('The title is too long ({{max}} characters at most)', { max: TITLE_MAX }));
	}
	if (!draft.chat_id) return problem(t('Choose a chat'));
	if (!draft.model_id) return problem(t('Choose a model'));

	const prompt = draft.prompt.trim();
	if (!prompt) return problem(t('Write the message the job should send'));
	if (longerThan(prompt, PROMPT_MAX)) {
		return problem(
			t('The message is too long ({{max}} characters at most)', {
				max: PROMPT_MAX.toLocaleString('en-US')
			})
		);
	}

	const schedule = buildSchedule(draft.scheduleType, draft.days);
	if (schedule === null) return problem(t('Choose at least one day'));
	const time = parseTime(draft.time);
	if (!time) return problem(t('Choose a time'));

	return {
		fields: {
			title,
			chat_id: draft.chat_id,
			model_id: draft.model_id,
			prompt,
			schedule,
			hour: time.hour,
			minute: time.minute,
			enabled: draft.enabled
		},
		problem: null
	};
};
