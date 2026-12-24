import { describe, expect, it } from 'vitest';

import { savedChatIsAhead } from './chatSync';

const history = (...ids: string[]) => ({
	messages: Object.fromEntries(ids.map((id) => [id, { role: 'assistant' }])),
	currentId: ids.at(-1) ?? null
});

describe('taking the saved copy of a chat', () => {
	it('takes it when only the server gained messages', () => {
		expect(savedChatIsAhead(history('a'), history('a', 'b'))).toBe(true);
	});
	it('leaves an up-to-date page alone', () => {
		expect(savedChatIsAhead(history('a', 'b'), history('a', 'b'))).toBe(false);
	});
	it('never drops a message that only this page has', () => {
		expect(savedChatIsAhead(history('a', 'mine'), history('a', 'b', 'c'))).toBe(false);
	});
	it('copes with a chat that failed to load', () => {
		expect(savedChatIsAhead(history('a'), undefined)).toBe(false);
	});
});
