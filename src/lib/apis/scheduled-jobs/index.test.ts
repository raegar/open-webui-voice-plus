import { describe, expect, it } from 'vitest';
import { errorText } from './index';

describe('errorText', () => {
	it('shows the sentence the backend gives for a refused job', () => {
		expect(errorText({ detail: 'The hour must be a whole number from 0 to 23' })).toBe(
			'The hour must be a whole number from 0 to 23'
		);
		expect(errorText({ detail: 'This job is already running' })).toBe(
			'This job is already running'
		);
	});

	it('joins the messages of a wrongly typed request', () => {
		expect(
			errorText({
				detail: [
					{ loc: ['body', 'hour'], msg: 'Input should be a valid integer' },
					{ loc: ['body', 'minute'], msg: 'Field required' }
				]
			})
		).toBe('Input should be a valid integer; Field required');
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
