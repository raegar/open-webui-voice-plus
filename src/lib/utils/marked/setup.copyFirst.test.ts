import { marked } from 'marked';
import { describe, expect, it } from 'vitest';

import { setupMarked, setupMarkedForCopy } from './setup';

// In its own file because `marked` is one object per test file, and this needs one that
// no message has been rendered with yet.

const registered = () => {
	const extensions = marked.defaults.extensions as any;
	return { inline: extensions?.inline?.length ?? 0, block: extensions?.block?.length ?? 0 };
};

const inlineTypes = (text: string) =>
	(marked.lexer(text)[0] as any).tokens.map((token: any) => token.type);

const text = 'Maths $x^2$ and a source [1].';

describe('a formatted copy before any message is rendered', () => {
	it('adds maths and details only, and only once', () => {
		expect(registered()).toEqual({ inline: 0, block: 0 });

		for (let i = 0; i < 20; i++) setupMarkedForCopy();

		expect(registered()).toEqual({ inline: 1, block: 2 });
		expect(inlineTypes(text)).toEqual(['text', 'inlineKatex', 'text']);
	});

	it('leaves the chat extensions to be added once when a message is rendered', () => {
		for (let i = 0; i < 20; i++) setupMarked();
		for (let i = 0; i < 20; i++) setupMarkedForCopy();

		// The copy's two plus the full chat set, as before; never more.
		expect(registered()).toEqual({ inline: 7, block: 4 });
		expect(inlineTypes(text)).toEqual(['text', 'inlineKatex', 'text', 'citation', 'text']);
	});
});
