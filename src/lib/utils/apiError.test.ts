import { describe, expect, it } from 'vitest';

import { apiErrorText } from './apiError';

describe('apiErrorText', () => {
	it('shows the sentence the server gives for a refused request', () => {
		expect(apiErrorText({ detail: 'This job is already running' })).toBe(
			'This job is already running'
		);
	});

	it('names each field of a wrongly typed request', () => {
		expect(
			apiErrorText({
				detail: [
					{ loc: ['body', 'hour'], msg: 'Input should be a valid integer' },
					{ loc: ['body', 'minute'], msg: 'Field required' }
				]
			})
		).toBe('hour: Input should be a valid integer, minute: Field required');
	});

	it('keeps a sentence that was thrown as it is', () => {
		expect(apiErrorText('Could not reach the server')).toBe('Could not reach the server');
	});

	it('uses the message of a request that never got an answer', () => {
		expect(apiErrorText(new TypeError('Failed to fetch'))).toBe('Failed to fetch');
	});

	it('never shows an object as text', () => {
		for (const err of [{}, { detail: {} }, { detail: [] }, { detail: '  ' }, '', null, undefined]) {
			expect(apiErrorText(err)).toBe('The request failed');
		}
	});

	it('lets the caller say what failed when the server gave no reason', () => {
		expect(apiErrorText(null, 'The server answered 502')).toBe('The server answered 502');
		expect(apiErrorText({ detail: 'Not found' }, 'The server answered 404')).toBe('Not found');
	});
});
