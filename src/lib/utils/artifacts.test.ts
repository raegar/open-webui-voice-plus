import { describe, expect, it, vi } from 'vitest';

import { getCodeBlockContents } from '$lib/utils';
import { collectArtifactContents, messageArtifacts, type ArtifactCache } from './artifacts';

const fence = (lang: string, code: string) => '```' + lang + '\n' + code + '\n```\n';

/**
 * The page the Artifacts pane is given, line by line, as Chat.svelte built it before the
 * scan moved here. The odd mix of spaces and tabs is part of it.
 */
const page = (html: string, css: string, js: string) =>
	[
		'',
		'                        <!DOCTYPE html>',
		'                        <html lang="en">',
		'                        <head>',
		'                            <meta charset="UTF-8">',
		'                            <meta name="viewport" content="width=device-width, initial-scale=1.0">',
		'\t\t\t\t\t\t\t<style>',
		'\t\t\t\t\t\t\t\tbody {',
		'\t\t\t\t\t\t\t\t\tbackground-color: white; /* Ensure the iframe has a white background */',
		'\t\t\t\t\t\t\t\t}',
		'',
		`\t\t\t\t\t\t\t\t${css}`,
		'\t\t\t\t\t\t\t</style>',
		'                        </head>',
		'                        <body>',
		`                            ${html}`,
		'',
		'\t\t\t\t\t\t\t<script>',
		`                            \t${js}`,
		'\t\t\t\t\t\t\t</script>',
		'                        </body>',
		'                        </html>',
		'                    '
	].join('\n');

const reply = (content: string) => ({ role: 'assistant', content });
const collect = (messages: any[]) => collectArtifactContents(messages, new WeakMap());

describe('collectArtifactContents', () => {
	it('builds one page from the html, css and js blocks of a reply', () => {
		const content =
			'Here it is.\n' +
			fence('html', '<p>Hello Alex</p>') +
			fence('css', 'p { color: red; }') +
			fence('js', 'console.log(1);');

		expect(collect([reply(content)])).toEqual([
			{ type: 'iframe', content: page('<p>Hello Alex</p>', 'p { color: red; }', 'console.log(1);') }
		]);
	});

	it('builds a page from an html block alone, and from a javascript block alone', () => {
		expect(collect([reply(fence('html', '<b>Sam</b>'))])).toEqual([
			{ type: 'iframe', content: page('<b>Sam</b>', '', '') }
		]);
		expect(collect([reply(fence('javascript', 'let a = 1;'))])).toEqual([
			{ type: 'iframe', content: page('', '', 'let a = 1;') }
		]);
	});

	it('joins several html blocks of one reply into one page', () => {
		const content = fence('html', '<p>one</p>') + 'and\n' + fence('html', '<p>two</p>');
		expect(collect([reply(content)])).toEqual([
			{ type: 'iframe', content: page('<p>one</p>\n\n<p>two</p>', '', '') }
		]);
	});

	it('lists an svg block, and an xml block that holds an svg', () => {
		const svg = '<svg><circle r="1" /></svg>';
		const content = fence('svg', svg) + fence('xml', svg) + fence('xml', '<note />');
		expect(collect([reply(content)])).toEqual([
			{ type: 'svg', content: svg + '\n' },
			{ type: 'svg', content: svg + '\n' }
		]);
	});

	it('leaves the svg out when the same reply has a page', () => {
		const content = fence('svg', '<svg></svg>') + fence('html', '<p>page</p>');
		expect(collect([reply(content)])).toEqual([
			{ type: 'iframe', content: page('<p>page</p>', '', '') }
		]);
	});

	it('reads an html document written straight into the reply', () => {
		expect(collect([reply('Look:\n<html><body>Hi</body></html>\nDone.')])).toEqual([
			{ type: 'iframe', content: page('<body>Hi</body>', '', '') }
		]);
	});

	it('finds nothing in prose, in other code, or in a reply with no text', () => {
		expect(collect([reply('Marek walked to the harbour.')])).toEqual([]);
		expect(collect([reply(fence('python', 'print(1)'))])).toEqual([]);
		expect(collect([reply(''), { role: 'assistant' }, undefined, null])).toEqual([]);
	});

	it('ignores what the user wrote', () => {
		expect(collect([{ role: 'user', content: fence('html', '<p>mine</p>') }])).toEqual([]);
	});

	it('ignores code inside a reasoning block', () => {
		const content =
			'<details type="reasoning" done="true">\n<summary>Thought</summary>\n' +
			'<html><body>draft</body></html>\n</details>\nNo page after all.';
		expect(collect([reply(content)])).toEqual([]);
	});

	it('keeps the order of the conversation', () => {
		const messages = [
			reply(fence('html', '<p>first</p>')),
			{ role: 'user', content: 'and a drawing' },
			reply(fence('svg', '<svg id="second"></svg>')),
			reply('Nothing here.'),
			reply(fence('css', 'a {}'))
		];
		expect(collect(messages)).toEqual([
			{ type: 'iframe', content: page('<p>first</p>', '', '') },
			{ type: 'svg', content: '<svg id="second"></svg>\n' },
			{ type: 'iframe', content: page('', 'a {}', '') }
		]);
	});

	it('gives the same answer with a warm cache as with none', () => {
		const messages = [
			reply(fence('html', '<p>first</p>')),
			reply(fence('svg', '<svg></svg>')),
			reply('Prose.')
		];
		const cache: ArtifactCache = new WeakMap();
		const cold = collectArtifactContents(messages, cache);
		const warm = collectArtifactContents(messages, cache);
		expect(warm).toEqual(cold);
		expect(warm).toEqual(collect(messages));
	});

	it('hands out a new list and new items every time', () => {
		const messages = [reply(fence('html', '<p>first</p>'))];
		const cache: ArtifactCache = new WeakMap();
		const first = collectArtifactContents(messages, cache);
		const second = collectArtifactContents(messages, cache);
		expect(second).not.toBe(first);
		expect(second[0]).not.toBe(first[0]);
		first[0].content = 'changed by the caller';
		expect(collectArtifactContents(messages, cache)[0].content).toBe(page('<p>first</p>', '', ''));
	});
});

describe('collectArtifactContents: how often a message is read', () => {
	const spy = () => vi.fn((content: string) => getCodeBlockContents(content) as any);

	it('reads each reply once, and not again while nothing changed', () => {
		const parse = spy();
		const cache: ArtifactCache = new WeakMap();
		const messages = [
			reply('Prose.'),
			{ role: 'user', content: 'a question' },
			reply(fence('html', '<p>x</p>'))
		];

		collectArtifactContents(messages, cache, parse);
		expect(parse).toHaveBeenCalledTimes(2);

		collectArtifactContents(messages, cache, parse);
		collectArtifactContents(messages, cache, parse);
		expect(parse).toHaveBeenCalledTimes(2);
	});

	it('reads only the reply that is still being written', () => {
		const parse = spy();
		const cache: ArtifactCache = new WeakMap();
		const streaming = reply('```html\n<p>He');
		const messages = [reply(fence('svg', '<svg></svg>')), reply('Prose.'), streaming];

		expect(collectArtifactContents(messages, cache, parse)).toHaveLength(1);
		expect(parse).toHaveBeenCalledTimes(3);

		// Chat.svelte changes the message in place as the text arrives.
		streaming.content += 'llo</p>\n```\n';
		const found = collectArtifactContents(messages, cache, parse);
		expect(parse).toHaveBeenCalledTimes(4);
		expect(parse).toHaveBeenLastCalledWith(streaming.content);
		expect(found).toEqual([
			{ type: 'svg', content: '<svg></svg>\n' },
			{ type: 'iframe', content: page('<p>Hello</p>', '', '') }
		]);
	});

	it('notices an edit that removes the artifact', () => {
		const parse = spy();
		const cache: ArtifactCache = new WeakMap();
		const edited = reply(fence('html', '<p>x</p>'));

		expect(collectArtifactContents([edited], cache, parse)).toHaveLength(1);
		edited.content = 'Rewritten as prose.';
		expect(collectArtifactContents([edited], cache, parse)).toEqual([]);
		expect(parse).toHaveBeenCalledTimes(2);
	});

	it('reads a message that was replaced by a new one with the same text', () => {
		const parse = spy();
		const cache: ArtifactCache = new WeakMap();
		const content = fence('html', '<p>x</p>');

		collectArtifactContents([reply(content)], cache, parse);
		const again = collectArtifactContents([reply(content)], cache, parse);
		expect(parse).toHaveBeenCalledTimes(2);
		expect(again).toEqual([{ type: 'iframe', content: page('<p>x</p>', '', '') }]);
	});
});

describe('messageArtifacts', () => {
	it('answers for one reply on its own', () => {
		expect(messageArtifacts('Prose.')).toEqual([]);
		expect(messageArtifacts(fence('svg', '<svg></svg>'))).toEqual([
			{ type: 'svg', content: '<svg></svg>\n' }
		]);
	});
});
