// Following video generation jobs from the studio: which ids this browser tracks, and
// one pass over them against the server. Kept free of Svelte and of fetch so the
// rules can be tested: what counts as gone, what is only a dropped request, and what
// must not be asked about yet.

import type { VideoGenerationJob } from '$lib/apis/videos';

/** The tracked ids as stored. Before the queue the key held one bare id, not JSON. */
export const parseTrackedJobs = (raw: string | null): string[] => {
	if (!raw) return [];
	try {
		const parsed = JSON.parse(raw);
		return Array.isArray(parsed) ? parsed.filter((id) => typeof id === 'string') : [];
	} catch {
		return [raw];
	}
};

/** Seconds a job has been rendering: from when it left the queue, not from submission. */
export const renderElapsedSeconds = (
	job: Pick<VideoGenerationJob, 'started_at' | 'created_at'>,
	nowMs: number
): number => Math.max(0, Math.floor(nowMs / 1000 - (job.started_at ?? job.created_at)));

export type QueuePass = {
	/** Still waiting or rendering, in tracked order. */
	active: VideoGenerationJob[];
	completed: VideoGenerationJob[];
	failed: VideoGenerationJob[];
	cancelled: VideoGenerationJob[];
	/** The server has no record of these: pruned, or lost when it restarted. */
	missing: string[];
};

/**
 * Asks the server about each tracked job once.
 * - An id in `submitting` is skipped entirely: its POST has not returned, so the
 *   server may not know it yet and a 404 would mean nothing.
 * - A request that fails for any other reason keeps the job as it was last seen
 *   (browsers suspend requests while a phone is locked), so the queue does not blink.
 */
export const pollTrackedJobs = async (options: {
	ids: string[];
	submitting: ReadonlySet<string>;
	previous: VideoGenerationJob[];
	getJob: (jobId: string) => Promise<VideoGenerationJob>;
	isMissing: (error: unknown) => boolean;
}): Promise<QueuePass> => {
	const pass: QueuePass = { active: [], completed: [], failed: [], cancelled: [], missing: [] };
	for (const jobId of options.ids) {
		if (options.submitting.has(jobId)) continue;
		let job: VideoGenerationJob;
		try {
			job = await options.getJob(jobId);
		} catch (error) {
			if (options.isMissing(error)) {
				pass.missing.push(jobId);
			} else {
				const lastSeen = options.previous.find((item) => item.job_id === jobId);
				if (lastSeen) pass.active.push(lastSeen);
			}
			continue;
		}
		if (job.status === 'completed') pass.completed.push(job);
		else if (job.status === 'failed') pass.failed.push(job);
		else if (job.status === 'cancelled') pass.cancelled.push(job);
		else pass.active.push(job);
	}
	return pass;
};
