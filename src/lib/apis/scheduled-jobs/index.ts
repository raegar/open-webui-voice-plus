import { WEBUI_API_BASE_URL } from '$lib/constants';
import { apiErrorText } from '$lib/utils/apiError';

export type ScheduledJobForm = {
	title: string;
	chat_id: string;
	model_id: string;
	prompt: string;
	schedule: string;
	hour: number;
	minute: number;
	enabled: boolean;
};

export type ScheduledJob = ScheduledJobForm & {
	id: string;
	user_id: string;
	last_run_at: number | null;
	created_at: number;
	updated_at: number;
};

/** The sentence to show for a failed request. It lives in utils/apiError.ts now. */
export const errorText = apiErrorText;

// Every call goes through here. It always throws a sentence (a string): the page shows
// what it catches in a toast as it is.
const request = async <T>(
	token: string,
	path: string,
	method: string = 'GET',
	body?: unknown
): Promise<T> => {
	let res: Response;
	try {
		res = await fetch(`${WEBUI_API_BASE_URL}/scheduled-jobs${path}`, {
			method,
			headers: {
				Accept: 'application/json',
				'Content-Type': 'application/json',
				authorization: `Bearer ${token}`
			},
			...(body !== undefined && { body: JSON.stringify(body) })
		});
	} catch (err) {
		console.error(err);
		throw 'Could not reach the server';
	}

	// An error page from a proxy, or the answer of a server that is restarting, is not JSON.
	let data: unknown = null;
	let readable = true;
	try {
		data = await res.json();
	} catch {
		readable = false;
	}
	if (!res.ok) {
		console.error(data);
		throw apiErrorText(data, `The server answered ${res.status}`);
	}
	if (!readable) throw 'The server sent an answer the page could not read';
	return data as T;
};

export const getScheduledJobs = (token: string): Promise<ScheduledJob[]> => request(token, '/');

export const createScheduledJob = (token: string, job: ScheduledJobForm): Promise<ScheduledJob> =>
	request(token, '/', 'POST', job);

export const updateScheduledJob = (
	token: string,
	id: string,
	job: ScheduledJobForm
): Promise<ScheduledJob> => request(token, `/${id}`, 'PUT', job);

export const deleteScheduledJob = async (token: string, id: string): Promise<boolean> => {
	const res = await request<{ ok?: boolean } | null>(token, `/${id}`, 'DELETE');
	return res?.ok ?? true;
};

export const setScheduledJobEnabled = (
	token: string,
	id: string,
	enabled: boolean
): Promise<ScheduledJob> => request(token, `/${id}/enabled`, 'POST', { enabled });

/** Start a run now. Refused with "This job is already running" while one is under way. */
export const runScheduledJob = (
	token: string,
	id: string
): Promise<{ ok: boolean; message?: string }> => request(token, `/${id}/run`, 'POST');
