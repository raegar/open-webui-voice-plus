import { describe, expect, it } from 'vitest';

import { createJobId } from './jobId';

const V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

describe('job ids', () => {
	it('makes a v4 UUID with the platform’s own source', () => {
		expect(createJobId()).toMatch(V4);
	});

	it('uses the native randomUUID when there is one', () => {
		expect(createJobId({ randomUUID: () => 'from-native' })).toBe('from-native');
	});

	it('composes one from getRandomValues on plain http, where randomUUID is missing', () => {
		const id = createJobId({
			getRandomValues: (array) => globalThis.crypto.getRandomValues(array)
		});
		expect(id).toMatch(V4);
		expect(createJobId({ getRandomValues: (array) => array.fill(255) })).toBe(
			'ffffffff-ffff-4fff-bfff-ffffffffffff'
		);
	});

	it('still makes a valid id with no crypto at all', () => {
		expect(createJobId(null)).toMatch(V4);
	});
});
