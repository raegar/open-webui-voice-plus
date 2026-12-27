import { afterEach, describe, expect, it, vi } from 'vitest';

import { cancelVideoGenerationJob, videoGenerations } from './index';

const json = (body: unknown, status = 200) =>
	new Response(JSON.stringify(body), {
		status,
		headers: { 'Content-Type': 'application/json' }
	});

const options = { aspect_ratio: '9:16', megapixels: 0.2, duration: 3 } as const;

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('videoGenerations (the chat’s regenerate path)', () => {
	it('stops with a message when the job is cancelled from the studio queue', async () => {
		const calls: { method: string; url: string }[] = [];
		vi.stubGlobal(
			'fetch',
			vi.fn(async (url: string, init?: RequestInit) => {
				const method = init?.method ?? 'GET';
				calls.push({ method, url: String(url) });
				return method === 'POST'
					? json({ job_id: 'x', status: 'queued' })
					: json({ job_id: 'x', status: 'cancelled', result: null, error: null });
			})
		);
		await expect(videoGenerations('token', 'A brief.', options)).rejects.toBe(
			'Video generation was cancelled.'
		);
		// One submit and exactly one status request: it must not keep polling.
		expect(calls.map((call) => call.method)).toEqual(['POST', 'GET']);
	});

	it('submits a valid job id where crypto.randomUUID does not exist (plain http)', async () => {
		vi.stubGlobal('crypto', {
			getRandomValues: (array: Uint8Array) => array.fill(7)
		});
		let submitted = '';
		vi.stubGlobal(
			'fetch',
			vi.fn(async (_url: string, init?: RequestInit) => {
				if (init?.method === 'POST') {
					submitted = JSON.parse(String(init.body)).job_id;
					return json({ job_id: submitted, status: 'queued' });
				}
				return json({ job_id: submitted, status: 'completed', result: [{ url: '/v/1' }] });
			})
		);
		await expect(videoGenerations('token', 'A brief.', options)).resolves.toEqual([
			{ url: '/v/1' }
		]);
		expect(submitted).toMatch(
			/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
		);
	});
});

describe('cancelVideoGenerationJob', () => {
	const job = { job_id: 'j1', status: 'running', stopping: true };

	it('only drops a waiting job unless asked to interrupt', async () => {
		const fetchMock = vi.fn(async () => json({ ...job, status: 'cancelled', stopping: false }));
		vi.stubGlobal('fetch', fetchMock);

		await cancelVideoGenerationJob('token', 'j1');

		const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
		expect(url.endsWith('/generations/jobs/j1')).toBe(true);
		expect(init.method).toBe('DELETE');
	});

	it('asks the server to stop a rendering job when interrupt is set', async () => {
		const fetchMock = vi.fn(async () => json(job));
		vi.stubGlobal('fetch', fetchMock);

		const answer = await cancelVideoGenerationJob('token', 'j1', true);

		const [url] = fetchMock.mock.calls[0] as unknown as [string];
		expect(url.endsWith('/generations/jobs/j1?interrupt=true')).toBe(true);
		expect(answer.stopping).toBe(true);
	});

	it('rejects with the server\'s sentence when the job cannot be stopped', async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => json({ detail: 'Only a generation that is still waiting can be cancelled.' }, 409))
		);

		await expect(cancelVideoGenerationJob('token', 'j1')).rejects.toBe(
			'Only a generation that is still waiting can be cancelled.'
		);
	});
});
