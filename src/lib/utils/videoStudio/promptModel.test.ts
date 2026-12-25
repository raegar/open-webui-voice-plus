import { describe, expect, it } from 'vitest';

import { modelToPersist } from './promptModel';

describe('the prompt model saved as the default', () => {
	it('keeps the saved default while a chat’s model is in use', () => {
		expect(modelToPersist('chat-model', 'saved-model', true)).toBe('saved-model');
	});

	it('saves nothing new when there was no default and the chat’s model is in use', () => {
		expect(modelToPersist('chat-model', undefined, true)).toBeUndefined();
	});

	it('saves a model the user picked', () => {
		expect(modelToPersist('picked-model', 'saved-model', false)).toBe('picked-model');
	});
});
