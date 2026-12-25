import { afterEach, describe, expect, it, vi } from 'vitest';
import {
	consultGameMaster,
	findSteeringEntry,
	getGameMaster,
	getGameMasterJournal,
	getSceneNpcs,
	regenerateNpcPortrait,
	talkToGameMaster,
	updateGameMaster,
	uploadNpcPortrait
} from './index';

afterEach(() => {
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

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

const STATUS = { enabled: true, running: false, entries: 0, portraits: [], talk: [] };

describe('Game Master requests', () => {
	it('reads a chat\u2019s status with the bearer token', async () => {
		const fetchMock = answer(STATUS);
		await expect(getGameMaster('token-1', 'chat-1')).resolves.toEqual(STATUS);
		const [url, init] = fetchMock.mock.calls[0];
		expect(url).toMatch(/\/chats\/chat-1$/);
		expect(init?.method).toBeUndefined();
		expect((init?.headers as Record<string, string>).authorization).toBe('Bearer token-1');
	});

	it('sends only the settings that changed', async () => {
		const fetchMock = answer(STATUS);
		await updateGameMaster('token-1', 'chat-1', { agenda: 'A slow betrayal.' });
		const [url, init] = fetchMock.mock.calls[0];
		expect(url).toMatch(/\/chats\/chat-1$/);
		expect(init?.method).toBe('POST');
		expect(JSON.parse(init?.body as string)).toEqual({ agenda: 'A slow betrayal.' });
	});

	it('keeps ids that hold odd characters inside their part of the address', async () => {
		const fetchMock = answer(STATUS);
		await regenerateNpcPortrait('token-1', 'chat/1', 'n 1', 'older');
		expect(fetchMock.mock.calls[0][0]).toMatch(/\/chats\/chat%2F1\/npcs\/n%201\/portrait$/);
		expect(JSON.parse(fetchMock.mock.calls[0][1]?.body as string)).toEqual({ direction: 'older' });

		await uploadNpcPortrait('token-1', 'chat-1', 'n1', 'file-1');
		expect(fetchMock.mock.calls[1][0]).toMatch(/\/chats\/chat-1\/npcs\/n1\/portrait\/upload$/);
		expect(JSON.parse(fetchMock.mock.calls[1][1]?.body as string)).toEqual({ file_id: 'file-1' });
	});

	it('reads an empty journal or scene as an empty list', async () => {
		answer(null);
		await expect(getGameMasterJournal('token-1', 'chat-1', 300)).resolves.toEqual([]);
		await expect(getSceneNpcs('token-1', 'chat-1', 'message-1')).resolves.toEqual([]);
	});
});

describe('a failed Game Master request', () => {
	it('rejects with the sentence the server gives', async () => {
		answer({ detail: 'The Game Master is off for this chat' }, 400);
		await expect(consultGameMaster('token-1', 'chat-1')).rejects.toBe(
			'The Game Master is off for this chat'
		);
	});

	it('passes on a provider\u2019s own words', async () => {
		answer({ detail: 'GM model error (402): Insufficient credits' }, 502);
		await expect(talkToGameMaster('token-1', 'chat-1', 'hello')).rejects.toBe(
			'GM model error (402): Insufficient credits'
		);
	});

	it('names the field of a setting the server refused, instead of "[object Object]"', async () => {
		answer(
			{
				detail: [
					{
						type: 'string_too_long',
						loc: ['body', 'agenda'],
						msg: 'String should have at most 4000 characters'
					}
				]
			},
			422
		);
		const failure = await updateGameMaster('token-1', 'chat-1', { agenda: 'x' }).catch((e) => e);
		expect(failure).toBe('agenda: String should have at most 4000 characters');
		expect(`${failure}`).not.toContain('[object Object]');
	});

	it('says which status came back when the error is not JSON', async () => {
		answer('<html>Bad Gateway</html>', 502);
		await expect(getGameMaster('token-1', 'chat-1')).rejects.toBe('The server answered 502');
	});

	it('says so when a successful answer cannot be read', async () => {
		answer('<html>Signed out</html>', 200);
		await expect(getGameMaster('token-1', 'chat-1')).rejects.toBe(
			'The server sent an answer the page could not read'
		);
	});

	it('says the server could not be reached when the request never got an answer', async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => {
				throw new TypeError('Failed to fetch');
			})
		);
		vi.spyOn(console, 'error').mockImplementation(() => {});
		await expect(getGameMaster('token-1', 'chat-1')).rejects.toBe('Could not reach the server');
	});

	it('always rejects with text', async () => {
		for (const body of [{}, { detail: {} }, { detail: [] }, { detail: null }, [], 5, null]) {
			answer(body, 500);
			const failure = await getGameMaster('token-1', 'chat-1').catch((e) => e);
			expect(failure).toBe('The server answered 500');
		}
	});
});

describe('findSteeringEntry', () => {
	it('is still exported from here for the reply markers', () => {
		const entry = {
			id: 'root',
			message_id: '',
			created_at: 1,
			error: '',
			has_state: true,
			kind: 'setup'
		};
		expect(findSteeringEntry([entry], {}, 'a1')).toBe(entry);
	});
});
