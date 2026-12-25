import { afterEach, describe, expect, it, vi } from 'vitest';

import { deleteMemories, errorMessage, getMemorySummary, lastPageOffset } from './index';

afterEach(() => {
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

const answer = (status: number, statusText: string, body: string) =>
	vi.fn(async () => new Response(body, { status, statusText }));

const thrownBy = async (call: () => Promise<unknown>) => {
	try {
		await call();
	} catch (error) {
		return error;
	}
	throw new Error('the call did not throw');
};

describe('lastPageOffset', () => {
	it('is where the last page of the list starts', () => {
		expect(lastPageOffset(100, 50)).toBe(50);
		expect(lastPageOffset(101, 50)).toBe(100);
		expect(lastPageOffset(50, 50)).toBe(0);
		expect(lastPageOffset(1, 50)).toBe(0);
	});

	it('is the first page for an empty list', () => {
		expect(lastPageOffset(0, 50)).toBe(0);
		expect(lastPageOffset(-3, 50)).toBe(0);
		expect(lastPageOffset(10, 0)).toBe(0);
	});
});

describe('errorMessage', () => {
	it('shows the sentence the server gives', () => {
		expect(errorMessage(503, 'Service Unavailable', { detail: 'No memory database at /x' })).toBe(
			'No memory database at /x'
		);
	});

	it('names the field of a malformed request instead of printing an object', () => {
		const text = errorMessage(422, 'Unprocessable Entity', {
			detail: [{ loc: ['body', 'ids'], msg: 'List should have at most 500 items' }]
		});
		expect(text).toBe('ids: List should have at most 500 items');
		expect(text).not.toContain('[object Object]');
	});

	it('falls back to the status when the body is not JSON or has no usable detail', () => {
		expect(errorMessage(500, 'Internal Server Error', null)).toBe(
			'The server answered 500 Internal Server Error.'
		);
		expect(errorMessage(502, '', null)).toBe('The server answered 502.');
		expect(errorMessage(500, '', { detail: '' })).toBe('The server answered 500.');
		expect(errorMessage(500, '', { detail: [] })).toBe('The server answered 500.');
		expect(errorMessage(500, '', { detail: { code: 7 } })).toBe('The server answered 500.');
	});
});

describe('memory browser requests', () => {
	it('return the parsed answer', async () => {
		vi.stubGlobal('fetch', answer(200, 'OK', '{"total": 4}'));
		expect(await getMemorySummary('token')).toEqual({ total: 4 });
	});

	it('throw a readable string for a plain-text server error', async () => {
		vi.spyOn(console, 'error').mockImplementation(() => {});
		vi.stubGlobal('fetch', answer(500, 'Internal Server Error', 'Internal Server Error'));
		const error = await thrownBy(() => getMemorySummary('token'));
		expect(error).toBe('The server answered 500 Internal Server Error.');
	});

	it('throw the detail sentence of a refused request', async () => {
		vi.spyOn(console, 'error').mockImplementation(() => {});
		vi.stubGlobal(
			'fetch',
			answer(400, 'Bad Request', '{"detail": "Search for at most 50 words at a time"}')
		);
		expect(await thrownBy(() => deleteMemories('token', ['m1']))).toBe(
			'Search for at most 50 words at a time'
		);
	});

	it('throw a sentence when the server cannot be reached', async () => {
		vi.spyOn(console, 'error').mockImplementation(() => {});
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => {
				throw new TypeError('Failed to fetch');
			})
		);
		expect(await thrownBy(() => getMemorySummary('token'))).toBe(
			'The server could not be reached (Failed to fetch).'
		);
	});

	it('throw a sentence when a successful answer is not JSON', async () => {
		vi.stubGlobal('fetch', answer(200, 'OK', '<html>'));
		expect(await thrownBy(() => getMemorySummary('token'))).toBe(
			'The server sent an answer that could not be read.'
		);
	});
});
