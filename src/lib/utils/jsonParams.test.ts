import { afterEach, describe, expect, it, vi } from 'vitest';

import { updateConfig } from '$lib/apis/images';

import { parseJsonObject, validationErrorText } from './jsonParams';

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('parseJsonObject', () => {
	it('reads a blank field as no parameters', () => {
		expect(parseJsonObject('')).toEqual({});
		expect(parseJsonObject('  \n\t')).toEqual({});
		expect(parseJsonObject(null)).toEqual({});
		expect(parseJsonObject(undefined)).toEqual({});
	});

	it('parses a JSON object', () => {
		expect(parseJsonObject('{"cfg_scale": 5, "sampler_name": "Euler a"}')).toEqual({
			cfg_scale: 5,
			sampler_name: 'Euler a'
		});
		expect(parseJsonObject(' {} ')).toEqual({});
		expect(parseJsonObject('{"override_settings": {"CLIP_stop_at_last_layers": 2}}')).toEqual({
			override_settings: { CLIP_stop_at_last_layers: 2 }
		});
	});

	it('returns null for text that is not valid JSON', () => {
		expect(parseJsonObject('{"a": 1,}')).toBeNull();
		expect(parseJsonObject('{a: 1}')).toBeNull();
		expect(parseJsonObject('cfg_scale=5')).toBeNull();
		expect(parseJsonObject('{')).toBeNull();
	});

	it('returns null for valid JSON that is not an object', () => {
		expect(parseJsonObject('[1]')).toBeNull();
		expect(parseJsonObject('"x"')).toBeNull();
		expect(parseJsonObject('3')).toBeNull();
		expect(parseJsonObject('true')).toBeNull();
		expect(parseJsonObject('null')).toBeNull();
	});

	it('passes an object through and refuses other values', () => {
		const params = { cfg_scale: 5 };
		expect(parseJsonObject(params)).toBe(params);
		expect(parseJsonObject([1])).toBeNull();
		expect(parseJsonObject(3)).toBeNull();
		expect(parseJsonObject(false)).toBeNull();
	});
});

describe('validationErrorText', () => {
	it('names the field of each problem', () => {
		const detail = [
			{
				type: 'int_parsing',
				loc: ['body', 'IMAGE_STEPS'],
				msg: 'Input should be a valid integer, unable to parse string as an integer',
				input: 'abc'
			},
			{ type: 'missing', loc: ['body', 'IMAGE_SIZE'], msg: 'Field required' }
		];
		expect(validationErrorText(detail)).toBe(
			'IMAGE_STEPS: Input should be a valid integer, unable to parse string as an integer, IMAGE_SIZE: Field required'
		);
	});

	it('joins a nested location with dots', () => {
		expect(
			validationErrorText([
				{ loc: ['body', 'COMFYUI_WORKFLOW_NODES', 0, 'type'], msg: 'Field required' }
			])
		).toBe('COMFYUI_WORKFLOW_NODES.0.type: Field required');
	});

	it('gives the message alone when there is no location', () => {
		expect(validationErrorText([{ msg: 'Value error' }])).toBe('Value error');
		expect(validationErrorText([{ loc: ['body'], msg: 'Value error' }])).toBe('Value error');
	});

	it('never shows [object Object]', () => {
		expect(validationErrorText(['plain text', { code: 7 }, null])).toBe(
			'plain text, {"code":7}, null'
		);
		expect(validationErrorText([])).toBe('');
	});
});

describe('saving the admin Images settings', () => {
	const answer = (body: unknown, status: number) => {
		vi.stubGlobal(
			'fetch',
			vi.fn(
				async () =>
					new Response(JSON.stringify(body), {
						status,
						headers: { 'Content-Type': 'application/json' }
					})
			)
		);
	};

	it('rejects with a sentence when the server refuses a field', async () => {
		answer(
			{
				detail: [
					{
						type: 'int_parsing',
						loc: ['body', 'IMAGE_STEPS'],
						msg: 'Input should be a valid integer',
						input: 'abc'
					}
				]
			},
			422
		);
		await expect(updateConfig('token', { IMAGE_STEPS: 'abc' })).rejects.toBe(
			'IMAGE_STEPS: Input should be a valid integer'
		);
	});

	it('still rejects with the server’s own message when it sends one', async () => {
		answer({ detail: 'Incorrect format (e.g., 512x512).' }, 400);
		await expect(updateConfig('token', {})).rejects.toBe('Incorrect format (e.g., 512x512).');
	});

	it('returns the saved settings', async () => {
		answer({ IMAGE_STEPS: 20 }, 200);
		await expect(updateConfig('token', { IMAGE_STEPS: 20 })).resolves.toEqual({
			IMAGE_STEPS: 20
		});
	});
});
