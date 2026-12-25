import { describe, expect, it } from 'vitest';

import { getMessageContentParts, removeMarkdownCodeBlocks } from './index';

describe('removeMarkdownCodeBlocks', () => {
	it('removes fenced code while preserving surrounding prose', () => {
		const content = [
			'Before the example.',
			'```ts',
			'const greeting = "hello";',
			'```',
			'After the example.'
		].join('\n');

		expect(removeMarkdownCodeBlocks(content)).toBe(
			['Before the example.', 'After the example.'].join('\n')
		);
	});

	it('supports tilde fences and longer closing fences', () => {
		const content = ['Keep this.', '~~~~python', 'print("skip me")', '~~~~~', 'Keep this too.'].join(
			'\n'
		);

		expect(removeMarkdownCodeBlocks(content)).toBe(['Keep this.', 'Keep this too.'].join('\n'));
	});

	it('skips an unfinished fenced block', () => {
		expect(removeMarkdownCodeBlocks('Speak this.\n```\nnot this')).toBe('Speak this.');
	});

	it('keeps a line that starts with inline triple-backtick code, and the lines after it', () => {
		const content = [
			'Run this first.',
			'```npm run build``` then restart.',
			'After that, open the page.',
			'Done.'
		].join('\n');

		expect(removeMarkdownCodeBlocks(content)).toBe(content);
	});

	it('still removes a fence whose info string has no backtick', () => {
		const content = [
			'Before.',
			'   ```js title="a.js"',
			'const a = `template`;',
			'```',
			'After.'
		].join('\n');

		expect(removeMarkdownCodeBlocks(content)).toBe('Before.\nAfter.');
	});

	it('still removes a tilde fence whose info string has a backtick', () => {
		const content = ['Before.', '~~~sh `quoted`', 'echo hi', '~~~', 'After.'].join('\n');

		expect(removeMarkdownCodeBlocks(content)).toBe('Before.\nAfter.');
	});

	it('speaks the rest of a reply that has inline triple-backtick code at a line start', () => {
		const parts = getMessageContentParts(
			'First sentence.\n```ls -la``` lists the files.\nFinal sentence.',
			'none'
		);

		// The code itself is left out, as code always is; the words around it are spoken.
		expect(parts).toEqual(['First sentence.\n lists the files.\nFinal sentence.']);
	});

	it('removes code before preparing TTS parts', () => {
		const parts = getMessageContentParts(
			'First sentence.\n```js\nconsole.log("not spoken");\n```\nFinal sentence.',
			'none'
		);

		expect(parts).toEqual(['First sentence.\nFinal sentence.']);
	});
});
