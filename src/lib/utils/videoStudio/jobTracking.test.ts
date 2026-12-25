import { describe, expect, it } from 'vitest';
import type { VideoGenerationJob } from '$lib/apis/videos';

import { parseTrackedJobs, pollTrackedJobs, renderElapsedSeconds } from './jobTracking';

const job = (
	job_id: string,
	status: VideoGenerationJob['status'],
	extra: Partial<VideoGenerationJob> = {}
): VideoGenerationJob => ({
	job_id,
	status,
	created_at: 100,
	updated_at: 100,
	result: null,
	error: null,
	...extra
});
const NOT_FOUND = 'Video generation job not found';
const isMissing = (error: unknown) => String(error).includes(NOT_FOUND);
const server = (jobs: Record<string, VideoGenerationJob | string>) => {
	const asked: string[] = [];
	return {
		asked,
		getJob: async (id: string) => {
			asked.push(id);
			const found = jobs[id];
			if (found === undefined) throw NOT_FOUND;
			if (typeof found === 'string') throw found;
			return found;
		}
	};
};

describe('following the video queue', () => {
	it('does not ask about, or give up on, a job whose submit is still in flight', async () => {
		const { asked, getJob } = server({ a: job('a', 'running') });
		const pass = await pollTrackedJobs({
			ids: ['a', 'b'],
			submitting: new Set(['b']),
			previous: [],
			getJob,
			isMissing
		});
		expect(asked).toEqual(['a']);
		expect(pass.missing).toEqual([]);
		expect(pass.active.map((item) => item.job_id)).toEqual(['a']);
	});

	it('drops a job the server no longer has once its submit has returned', async () => {
		const { getJob } = server({ a: job('a', 'running') });
		const pass = await pollTrackedJobs({
			ids: ['a', 'b'],
			submitting: new Set(),
			previous: [],
			getJob,
			isMissing
		});
		expect(pass.missing).toEqual(['b']);
	});

	it('keeps a job as last seen when one request fails', async () => {
		const lastSeen = job('a', 'running', { started_at: 120 });
		const { getJob } = server({
			a: 'Server connection failed',
			b: job('b', 'queued', { position: 1 })
		});
		const pass = await pollTrackedJobs({
			ids: ['a', 'b'],
			submitting: new Set(),
			previous: [lastSeen],
			getJob,
			isMissing
		});
		expect(pass.active).toEqual([lastSeen, job('b', 'queued', { position: 1 })]);
		expect(pass.missing).toEqual([]);
	});

	it('shows nothing for a job never seen whose first request fails, and keeps it tracked', async () => {
		const { getJob } = server({ a: 'Server connection failed' });
		const pass = await pollTrackedJobs({
			ids: ['a'],
			submitting: new Set(),
			previous: [],
			getJob,
			isMissing
		});
		expect(pass).toEqual({ active: [], completed: [], failed: [], cancelled: [], missing: [] });
	});

	it('sorts finished jobs by how they ended', async () => {
		const { getJob } = server({
			a: job('a', 'completed', { result: [{ url: '/v/a' }] }),
			b: job('b', 'failed', { error: 'boom' }),
			c: job('c', 'cancelled'),
			d: job('d', 'queued')
		});
		const pass = await pollTrackedJobs({
			ids: ['a', 'b', 'c', 'd'],
			submitting: new Set(),
			previous: [],
			getJob,
			isMissing
		});
		expect(pass.completed.map((item) => item.job_id)).toEqual(['a']);
		expect(pass.failed.map((item) => item.error)).toEqual(['boom']);
		expect(pass.cancelled.map((item) => item.job_id)).toEqual(['c']);
		expect(pass.active.map((item) => item.job_id)).toEqual(['d']);
	});

	it('reads the stored ids, including the bare id from before the queue', () => {
		expect(parseTrackedJobs(null)).toEqual([]);
		expect(parseTrackedJobs('')).toEqual([]);
		expect(parseTrackedJobs('["a","b",3]')).toEqual(['a', 'b']);
		expect(parseTrackedJobs('{"a":1}')).toEqual([]);
		expect(parseTrackedJobs('3f2b8c1e-0000-4000-8000-000000000000')).toEqual([
			'3f2b8c1e-0000-4000-8000-000000000000'
		]);
	});

	it('times the render from when it left the queue and never goes negative', () => {
		expect(renderElapsedSeconds({ started_at: 130, created_at: 100 }, 190_500)).toBe(60);
		expect(renderElapsedSeconds({ started_at: null, created_at: 100 }, 190_500)).toBe(90);
		expect(renderElapsedSeconds({ started_at: 500, created_at: 100 }, 190_500)).toBe(0);
	});
});
