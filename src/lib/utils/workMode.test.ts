import { describe, expect, it } from 'vitest';

import { applyPrivateChange, refreshDue, shouldAnnounce, withoutHidden } from './workMode';

const chat = (id: string) => ({ id, title: `Chat ${id}` });

describe('withoutHidden', () => {
	it('keeps a list that is still loading as null', () => {
		expect(withoutHidden(null, new Set(['a']))).toBeNull();
	});

	it('returns the same list when nothing is hidden', () => {
		const items = [chat('a'), chat('b')];
		expect(withoutHidden(items, new Set())).toBe(items);
	});

	it('leaves hidden chats out and keeps the order of the rest', () => {
		const items = [chat('a'), chat('b'), chat('c'), chat('d')];
		expect(withoutHidden(items, new Set(['b', 'd']))).toEqual([chat('a'), chat('c')]);
	});

	it('does not change the list it was given', () => {
		const items = [chat('a'), chat('b')];
		withoutHidden(items, new Set(['a']));
		expect(items).toHaveLength(2);
	});

	it('ignores hidden ids that match no chat', () => {
		expect(withoutHidden([chat('a')], new Set(['gone']))).toEqual([chat('a')]);
	});
});

describe('shouldAnnounce', () => {
	const hidden = new Set(['private-chat']);

	it('stays quiet about a chat that work mode hides', () => {
		expect(shouldAnnounce('private-chat', hidden, true)).toBe(false);
	});

	it('announces a finished reply in a chat that is not hidden', () => {
		expect(shouldAnnounce('other-chat', hidden, true)).toBe(true);
	});

	it('announces everything when work mode is off and nothing is hidden', () => {
		expect(shouldAnnounce('private-chat', new Set(), true)).toBe(true);
	});

	it('does not announce a reply that is still being written', () => {
		expect(shouldAnnounce('other-chat', hidden, false)).toBe(false);
		expect(shouldAnnounce('other-chat', new Set(), false)).toBe(false);
	});

	it('treats a missing done flag as not finished', () => {
		expect(shouldAnnounce('other-chat', hidden, undefined as unknown as boolean)).toBe(false);
	});

	it('announces an event that names no chat', () => {
		expect(shouldAnnounce(null, hidden, true)).toBe(true);
		expect(shouldAnnounce(undefined, hidden, true)).toBe(true);
	});
});

describe('applyPrivateChange', () => {
	it('adds a chat that was marked private', () => {
		expect([...applyPrivateChange(new Set(['a']), 'b', true)]).toEqual(['a', 'b']);
	});

	it('removes a chat that was unmarked', () => {
		expect([...applyPrivateChange(new Set(['a', 'b']), 'a', false)]).toEqual(['b']);
	});

	it('returns a new set and leaves the one it was given alone', () => {
		const ids = new Set(['a']);
		const next = applyPrivateChange(ids, 'b', true);
		expect(next).not.toBe(ids);
		expect([...ids]).toEqual(['a']);
	});

	it('is safe to apply twice, as when the page and the server both report a change', () => {
		const once = applyPrivateChange(new Set<string>(), 'a', true);
		expect([...applyPrivateChange(once, 'a', true)]).toEqual(['a']);
		expect([...applyPrivateChange(new Set<string>(), 'a', false)]).toEqual([]);
	});
});

describe('refreshDue', () => {
	it('is due on a page that has never loaded the ids', () => {
		expect(refreshDue(0, 1_700_000_000_000)).toBe(true);
	});

	it('is not due again within the interval', () => {
		expect(refreshDue(1000, 1000)).toBe(false);
		expect(refreshDue(1000, 30_999)).toBe(false);
	});

	it('is due once the interval has passed', () => {
		expect(refreshDue(1000, 31_000)).toBe(true);
	});
});
