import { afterEach, describe, expect, it, vi } from 'vitest';
import {
	createScheduledJob,
	deleteScheduledJob,
	errorText,
	getScheduledJobs,
	runScheduledJob,
	setScheduledJobEnabled,
	updateScheduledJob,
	type ScheduledJobForm
} from './index';

afterEach(() => {
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

const form: ScheduledJobForm = {
	title: 'Morning note',
	chat_id: 'chat-1',
	model_id: 'model-1',
	prompt: 'Say good morning',
	schedule: 'daily',
	hour: 6,
	minute: 0,
	enabled: true
};

/** Make fetch answer with this body and status; returns the mock to inspect the request. */
const answer = (body: unknown, status = 200) => {
	const fetchMock = vi.fn(
		async (_url: string, _init?: RequestInit) =>
			new Response(typeof body === 'string' ? body : JSON.stringify(body), { status })
	);
	vi.stubGlobal('fetch', fetchMock);
	// The helper logs what it could not use; keep the test output quiet.
	vi.spyOn(console, 'error').mockImplementation(() => {});
	return fetchMock;
};

describe('errorText', () => {
	it('shows the sentence the backend gives for a refused job', () => {
		expect(errorText({ detail: 'The hour must be a whole number from 0 to 23' })).toBe(
			'The hour must be a whole number from 0 to 23'
		);
		expect(errorText({ detail: 'This job is already running' })).toBe(
			'This job is already running'
		);
	});

	it('names the fields of a wrongly typed request', () => {
		expect(
			errorText({
				detail: [
					{ loc: ['body', 'hour'], msg: 'Input should be a valid integer' },
					{ loc: ['body', 'minute'], msg: 'Field required' }
				]
			})
		).toBe('hour: Input should be a valid integer, minute: Field required');
	});

	it('falls back to the error message when the request never got an answer', () => {
		expect(errorText(new TypeError('Failed to fetch'))).toBe('Failed to fetch');
		expect(errorText('Server Connection Error')).toBe('Server Connection Error');
	});

	it('never shows an object as text', () => {
		for (const err of [{}, { detail: {} }, { detail: [] }, { detail: '  ' }, null, undefined]) {
			expect(errorText(err)).toBe('The request failed');
		}
	});
});

describe('scheduled job requests', () => {
	it('lists the jobs with the bearer token', async () => {
		const fetchMock = answer([{ id: 'job-1', ...form }]);

		await expect(getScheduledJobs('token-1')).resolves.toEqual([{ id: 'job-1', ...form }]);

		const [url, init] = fetchMock.mock.calls[0];
		expect(url).toMatch(/\/scheduled-jobs\/$/);
		expect(init?.method).toBe('GET');
		expect((init?.headers as Record<string, string>).authorization).toBe('Bearer token-1');
		expect(init?.body).toBeUndefined();
	});

	it('sends the form as JSON when creating and updating', async () => {
		let fetchMock = answer({ id: 'job-1', ...form });
		await createScheduledJob('token-1', form);
		let [url, init] = fetchMock.mock.calls[0];
		expect(url).toMatch(/\/scheduled-jobs\/$/);
		expect(init?.method).toBe('POST');
		expect(JSON.parse(init?.body as string)).toEqual(form);

		fetchMock = answer({ id: 'job-1', ...form });
		await updateScheduledJob('token-1', 'job-1', form);
		[url, init] = fetchMock.mock.calls[0];
		expect(url).toMatch(/\/scheduled-jobs\/job-1$/);
		expect(init?.method).toBe('PUT');
		expect(JSON.parse(init?.body as string)).toEqual(form);
	});

	it('switches a job on or off without sending its other fields', async () => {
		const fetchMock = answer({ id: 'job-1', ...form, enabled: false });
		await setScheduledJobEnabled('token-1', 'job-1', false);
		const [url, init] = fetchMock.mock.calls[0];
		expect(url).toMatch(/\/scheduled-jobs\/job-1\/enabled$/);
		expect(init?.method).toBe('POST');
		expect(JSON.parse(init?.body as string)).toEqual({ enabled: false });
	});

	it('deletes and runs by id', async () => {
		let fetchMock = answer({ ok: true });
		await expect(deleteScheduledJob('token-1', 'job-1')).resolves.toBe(true);
		expect(fetchMock.mock.calls[0][0]).toMatch(/\/scheduled-jobs\/job-1$/);
		expect(fetchMock.mock.calls[0][1]?.method).toBe('DELETE');

		fetchMock = answer({ ok: true, message: 'Job triggered' });
		await expect(runScheduledJob('token-1', 'job-1')).resolves.toEqual({
			ok: true,
			message: 'Job triggered'
		});
		expect(fetchMock.mock.calls[0][0]).toMatch(/\/scheduled-jobs\/job-1\/run$/);
		expect(fetchMock.mock.calls[0][1]?.method).toBe('POST');
	});

	it('rejects with the sentence the server gives', async () => {
		answer({ detail: 'Choose daily, weekdays, weekends or at least one day' }, 400);
		await expect(createScheduledJob('token-1', form)).rejects.toBe(
			'Choose daily, weekdays, weekends or at least one day'
		);

		answer({ detail: 'This job is already running' }, 409);
		await expect(runScheduledJob('token-1', 'job-1')).rejects.toBe('This job is already running');
	});

	it('rejects with the fields of a wrongly typed request', async () => {
		answer({ detail: [{ loc: ['body', 'hour'], msg: 'Input should be a valid integer' }] }, 422);
		await expect(createScheduledJob('token-1', form)).rejects.toBe(
			'hour: Input should be a valid integer'
		);
	});

	it('rejects with a sentence when the answer is not JSON', async () => {
		answer('<html>Bad Gateway</html>', 502);
		await expect(getScheduledJobs('token-1')).rejects.toBe('The server answered 502');

		answer('<html>Signed out</html>', 200);
		await expect(getScheduledJobs('token-1')).rejects.toBe(
			'The server sent an answer the page could not read'
		);
	});

	it('rejects with a sentence when the server cannot be reached', async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => {
				throw new TypeError('Failed to fetch');
			})
		);
		vi.spyOn(console, 'error').mockImplementation(() => {});
		await expect(getScheduledJobs('token-1')).rejects.toBe('Could not reach the server');
	});
});
