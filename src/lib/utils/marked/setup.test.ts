import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';

import { Marked, marked } from 'marked';
import { beforeAll, describe, expect, it } from 'vitest';

import { processResponseContent, replaceTokens } from '$lib/utils';
import markedExtension from '$lib/utils/marked/extension';
import markedKatexExtension from '$lib/utils/marked/katex-extension';
import citationExtension from '$lib/utils/marked/citation-extension';
import footnoteExtension from '$lib/utils/marked/footnote-extension';
import { disableSingleTilde } from '$lib/utils/marked/strikethrough-extension';
import { mentionExtension } from '$lib/utils/marked/mention-extension';

import { setupMarked, setupMarkedForCopy } from './setup';

const FENCE = '```';
const lines = (...parts: string[]) => parts.join('\n');

// About 20 kB of varied prose, built the same way on every run.
const longText = () => {
	const paragraphs: string[] = [];
	for (let i = 1; paragraphs.join('\n\n').length < 20000; i++) {
		paragraphs.push(
			lines(
				`"Chapter ${i}—already?" Alex asked, turning the page. "We only started an hour ago."`,
				`Sam laughed — a short, tired sound. *It never feels like an hour*, she thought, and`,
				`counted the candles again: ${i} lit, ${i * 3} spare, **none** to waste [${i}].`
			),
			i % 4 === 0
				? lines(`- first thing for night ${i}`, `- second thing, with \`code ${i}\``, `  - nested`)
				: `Marek wrote it down: $t_${i} = ${i}^2$ minutes, give or take.`,
			i % 7 === 0
				? lines(`${FENCE}js`, `console.log(${i});`, FENCE)
				: `> A note in the margin, ${i}.`
		);
	}
	return paragraphs.join('\n\n');
};

/** Messages of the kinds the chat page renders. Names are placeholders. */
const samples: Record<string, string> = {
	dialogue: lines(
		'"Wait—" Alex said, lowering the lantern. "Did you hear that?"',
		'',
		"Sam didn't answer — not at first. *The corridor was too quiet*, she thought.",
		'“It’s nothing,” Marek muttered… but his hand stayed on the door–frame -- just in case.',
		'',
		'*She stepped closer.* "Then why are you whispering?" *A pause.* "Marek?"',
		'',
		'—"Because," he said, "it can hear us."—'
	),
	lists: lines(
		'Things to pack:',
		'',
		'- rope',
		'- lantern',
		'  - spare wick',
		'  - oil',
		'    1. a small flask',
		'    2. a funnel',
		'- [ ] map',
		'- [x] compass',
		'',
		'1. Open the door.',
		'2. Count to ten.',
		'',
		'   Wait for the echo.',
		'3. Close it again.',
		'* a star bullet',
		'+ a plus bullet'
	),
	table: lines(
		'| Name | Role | Notes |',
		'|:-----|:----:|------:|',
		'| Alex | guide | carries the `lantern` |',
		'| Sam | scout | **fast**, quiet |',
		'| Marek | cook | a \\| pipe, and $x^2$ |',
		'',
		'Text straight after the table.'
	),
	code: lines(
		'Three ways to say hello:',
		'',
		`${FENCE}js`,
		'const greet = (name) => `Hello, ${name}!`;',
		FENCE,
		'',
		`${FENCE}python title="hello.py"`,
		'def greet(name):',
		'    return f"Hello, {name}!"',
		FENCE,
		`${FENCE}sh`,
		'echo "Hello, $USER" | tr a-z A-Z',
		FENCE,
		'',
		'~~~html',
		'<p class="greeting">Hello</p>',
		'~~~',
		'',
		`${FENCE}${FENCE[0]}markdown`,
		'A fence inside a fence:',
		FENCE,
		'inner',
		FENCE,
		`${FENCE}${FENCE[0]}`,
		'',
		`${FENCE}mermaid`,
		'graph TD; A-->B;',
		FENCE,
		'',
		'    an indented block',
		'',
		'And `inline code`, ``double `tick` code`` and <code>html code</code>.'
	),
	unclosedFence: lines(
		'Here is the script so far:',
		'',
		`${FENCE}python`,
		'def main():',
		"    print('hel"
	),
	maths: lines(
		'Inline $x^2 + y^2 = z^2$ and \\(a + b\\), also \\ce{H2O} and \\pu{5 kg}.',
		'It costs $5 and then $10 more; 100% sure.',
		'',
		'$$',
		'\\int_0^1 x^2 \\, dx = \\frac{1}{3}',
		'$$',
		'',
		'\\[',
		'E = mc^2',
		'\\]',
		'',
		'\\begin{equation}',
		'a^2 + b^2 = c^2',
		'\\end{equation}',
		'',
		'On one line: $$e^{i\\pi} + 1 = 0$$ and \\[ x \\] done.'
	),
	reasoning: lines(
		'<details type="reasoning" done="true" duration="3">',
		'<summary>Thought for 3 seconds</summary>',
		'> Alex asked about the door.',
		'> It should stay shut.',
		'</details>',
		'Keep the door shut.',
		'',
		'<details type="tool_calls" done="true" id="call_1" name="search" arguments="&quot;door&quot;">',
		'<summary>Tool Executed</summary>',
		'</details>',
		'',
		'<details>',
		'<summary>More</summary>',
		'Outer text.',
		'<details type="code_interpreter" done="true">',
		'<summary>Analyzed</summary>',
		`${FENCE}python`,
		'print(1)',
		FENCE,
		'</details>',
		'</details>',
		'After the details.'
	),
	reasoningStreaming: lines(
		'<details type="reasoning" done="false">',
		'<summary>Thinking…</summary>',
		'> Sam is still at the'
	),
	citations: lines(
		'The door was built in 1840 [1]. Others disagree [2][3,4] or cite a section [5#history].',
		'A [link](https://example.test/a) is not a citation, nor is [text] or [^1].',
		'Edge cases: [10], [1, 2], [0#a-b], x[1]y.'
	),
	footnotes: lines(
		'A claim[^1] and another[^note], and one with spaces[^ n2 ].',
		'',
		'[^1]: The first source.',
		'[^note]: The second source.'
	),
	mentions: lines(
		'Ask <@model-a|Model A> or <@user:alex>, see <#general|General> and run <$summarise|Summarise>.',
		'Not mentions: <@>, < @model>, a <b> tag and 3 < 4 > 2.'
	),
	html: lines(
		'<div class="note">',
		'  <p>A block of html.</p>',
		'</div>',
		'',
		'Inline <kbd>Ctrl</kbd>+<kbd>C</kbd>, a <br> break, <span style="color:red">red</span>.',
		'',
		'<!-- a comment -->',
		'',
		'<video src="/api/v1/files/abc/content" controls></video>',
		'',
		'<file type="html" id="abc-123" />',
		'',
		'<iframe src="https://example.test/embed" width="300"></iframe>',
		'',
		'<summary>A summary on its own</summary>',
		'',
		'&amp; &lt;escaped&gt; &copy; entities'
	),
	emphasis: lines(
		'***bold italic*** and **bold *nested italic* bold** and _under *mixed* score_.',
		'~~struck **bold** out~~, ~single tilde~, H~2~O and ~~~ not a fence here.',
		'**"Quoted bold."** *"Quoted italic,"* snake_case_word, 2 * 3 * 4, a lone * star.',
		'**unclosed bold and *unclosed italic',
		'__dunder__ ___triple___ *a **b** c* **a *b* c**'
	),
	blocks: lines(
		'# Heading one',
		'## Heading *two*',
		'Setext heading',
		'---',
		'',
		'> A quote from Alex,',
		'> on two lines.',
		'>',
		'> > nested quote',
		'',
		'> [!NOTE]',
		'> An alert.',
		'',
		'***',
		'',
		'![a door](https://example.test/door.png "The door")',
		'',
		'Autolinks: https://example.test/path?q=1, <https://example.test>, alex@example.test.',
		'A hard break after two spaces  ',
		'and a backslash break\\',
		'and a plain new line',
		'that continues.'
	),
	chinese: lines('**中文名（English）**中文内容，以及*“引用”*文字。', '', '普通的一行，没有强调。'),
	placeholders: lines(
		'{{char}} looked at {{user}}. "{{User}}?"',
		'',
		`${FENCE}`,
		'{{char}} stays as written inside code',
		FENCE,
		'',
		'{{VIDEO_FILE_ID_0a1b2c3d-0000-4000-8000-000000000000}}',
		'',
		'{{HTML_FILE_ID_0a1b2c3d-0000-4000-8000-000000000001}}'
	),
	long: longText()
};

// A reply as it looks at many points while it streams in: every prefix that is a
// multiple of 23 characters long, which cuts through fences, tables, emphasis and tags.
const streamed = [samples.reasoning, samples.dialogue, samples.table, samples.code, samples.maths]
	.join('\n\n')
	.trimEnd();
const streamingPrefixes: string[] = [];
for (let end = 23; end < streamed.length; end += 23) {
	streamingPrefixes.push(streamed.slice(0, end));
}

/** The tokens Markdown.svelte hands to MarkdownTokens for a message. */
const tokensFor = (content: string) =>
	marked.lexer(replaceTokens(processResponseContent(content), 'Marek', 'Alex'));

const digest = (value: unknown) =>
	createHash('sha256').update(JSON.stringify(value)).digest('hex').slice(0, 20);

const digests = () => {
	const result: Record<string, string> = {};
	for (const [name, content] of Object.entries(samples)) {
		result[name] = digest(tokensFor(content));
	}
	result.streaming = digest(streamingPrefixes.map(tokensFor));
	return result;
};

// Token output recorded from the code as it was when every Markdown component still
// registered the extensions itself. A change here means messages render differently:
// do not update these to make a test pass without knowing why the tokens moved.
const BASELINE = {
	// marked's default options
	plain: {
		dialogue: '4573e87bea2cd6459b80',
		lists: '71e2c531963e5d5255e4',
		table: 'd0d79baf133ff37dc115',
		code: '67924ee4e21b05df5bc8',
		unclosedFence: 'dcd23716f791b434e461',
		maths: 'c199960cd2b21fa6027e',
		reasoning: 'cf1c948af4e4f23dac90',
		reasoningStreaming: '4285562887c1ca3f343d',
		citations: '69fcccbd6f24555506ae',
		footnotes: 'f3e513f1359b320f5515',
		mentions: 'd11ac18e650c4191cbdd',
		html: '6663ccfc05b00ac66499',
		emphasis: '82c3eb9069e43813bcdf',
		blocks: 'e0d30182da6f61bbf32e',
		chinese: '5bdd0a26a3f6f5261784',
		placeholders: '37cfbc0c785f452750df',
		long: '7f22c293e3be291f66cc',
		streaming: 'ad51b90bd8ba2d04f548'
	},
	// after the message input has mounted, which turns `breaks` on for the whole page
	breaks: {
		dialogue: 'bebe66cd26d66e68cc82',
		lists: '71e2c531963e5d5255e4',
		table: 'd0d79baf133ff37dc115',
		code: '67924ee4e21b05df5bc8',
		unclosedFence: 'dcd23716f791b434e461',
		maths: '1f995d70bbbae4fb75cb',
		reasoning: 'cf1c948af4e4f23dac90',
		reasoningStreaming: '4285562887c1ca3f343d',
		citations: '815231de0849655edc2d',
		footnotes: '2b25ed3b89b140293771',
		mentions: '01803bf62b7575512c14',
		html: '6663ccfc05b00ac66499',
		emphasis: 'a189697f98b8991a8e37',
		blocks: '2a163395877e74ac96f5',
		chinese: '5bdd0a26a3f6f5261784',
		placeholders: '37cfbc0c785f452750df',
		long: 'cf013f16b9353f51ade8',
		streaming: '4820fe6397c9246144c2'
	}
};

/** Every token type in a token tree, including list items and table cells. */
const typesIn = (tokens: any[]): string[] =>
	(tokens ?? []).flatMap((token) => [
		token.type,
		...typesIn(token.tokens),
		...typesIn(token.items),
		...(token.header ?? []).flatMap((cell: any) => typesIn(cell.tokens)),
		...(token.rows ?? []).flat().flatMap((cell: any) => typesIn(cell.tokens))
	]);

/** What each Markdown component used to run for itself, on a `marked` of its own here. */
const registerAsEachMessageDid = (target: Marked) => {
	const options = {
		throwOnError: false,
		breaks: true
	};

	target.use(markedKatexExtension(options));
	target.use(markedExtension(options));
	target.use(citationExtension());
	target.use(footnoteExtension());
	target.use(disableSingleTilde);
	target.use({
		extensions: [
			mentionExtension({ triggerChar: '@' }),
			mentionExtension({ triggerChar: '#' }),
			mentionExtension({ triggerChar: '$' })
		]
	});
};

const registered = () => {
	const extensions = marked.defaults.extensions as any;
	return {
		inline: extensions?.inline?.length ?? 0,
		block: extensions?.block?.length ?? 0,
		startInline: extensions?.startInline?.length ?? 0,
		startBlock: extensions?.startBlock?.length ?? 0
	};
};

const sourceOf = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8');

describe('setupMarked', () => {
	it('registers the chat extensions once, however many messages are shown', () => {
		expect(registered()).toEqual({ inline: 0, block: 0, startInline: 0, startBlock: 0 });

		setupMarked();
		// Inline: maths, citation, footnote and three kinds of mention. Block: maths, details.
		const once = { inline: 6, block: 2, startInline: 6, startBlock: 2 };
		expect(registered()).toEqual(once);
		const del = (marked.defaults.tokenizer as any).del;
		const sample = JSON.stringify(tokensFor(samples.emphasis + '\n\n' + samples.maths));

		// One call per Markdown component on the page.
		for (let i = 0; i < 200; i++) setupMarked();

		expect(registered()).toEqual(once);
		// Each registration used to wrap the strikethrough tokenizer once more.
		expect((marked.defaults.tokenizer as any).del).toBe(del);
		expect(JSON.stringify(tokensFor(samples.emphasis + '\n\n' + samples.maths))).toBe(sample);
	});

	it('adds nothing for a formatted copy once messages have been rendered', () => {
		const before = registered();
		for (let i = 0; i < 20; i++) setupMarkedForCopy();
		expect(registered()).toEqual(before);
	});

	it('is the only place the chat registers extensions', () => {
		const markdown = sourceOf('../../components/chat/Messages/Markdown.svelte');
		expect(markdown).toContain('setupMarked();');
		expect(markdown).not.toContain('marked.use(');
		expect(sourceOf('../index.ts')).not.toContain('marked.use(');
	});
});

describe('chat markdown tokens', () => {
	beforeAll(() => {
		setupMarked();
	});

	it('has samples that reach every extension', () => {
		expect(samples.long.length).toBeGreaterThan(20000);
		expect(streamingPrefixes.length).toBeGreaterThan(60);

		const seen = new Set(Object.values(samples).flatMap((content) => typesIn(tokensFor(content))));
		for (const type of [
			'inlineKatex',
			'blockKatex',
			'details',
			'citation',
			'footnote',
			'mention',
			'del',
			'code',
			'codespan',
			'table',
			'list',
			'html',
			'em',
			'strong',
			'blockquote',
			'br'
		]) {
			expect(seen, type).toContain(type);
		}
	});

	it('keeps a single tilde as text and strikes only a double one', () => {
		const [paragraph] = tokensFor('~one~ and ~~two~~') as any[];
		expect(paragraph.tokens.map((token: any) => [token.type, token.raw])).toEqual([
			['text', '~one~ and '],
			['del', '~~two~~']
		]);
	});

	it('match the recorded output with default options', () => {
		expect(digests()).toEqual(BASELINE.plain);
	});

	it('are the tokens a page got after rendering 50 messages the old way', () => {
		const old = new Marked();
		for (let i = 0; i < 50; i++) registerAsEachMessageDid(old);

		for (const content of [...Object.values(samples), ...streamingPrefixes]) {
			const processed = replaceTokens(processResponseContent(content), 'Marek', 'Alex');
			expect(marked.lexer(processed)).toEqual(old.lexer(processed));
		}
	});

	it('are the same when a formatted copy had put maths and details first', () => {
		// Before, a formatted copy registered those two again in front of the rest, until
		// the next message mounted. Now it adds nothing. The order never mattered: each
		// inline tokenizer only matches at its own first character.
		const copied = new Marked();
		registerAsEachMessageDid(copied);
		copied.use(markedKatexExtension({}));
		copied.use(markedExtension({}));

		for (const content of [...Object.values(samples), ...streamingPrefixes]) {
			const processed = replaceTokens(processResponseContent(content), 'Marek', 'Alex');
			expect(marked.lexer(processed)).toEqual(copied.lexer(processed));
		}
	});

	it('match the recorded output once line breaks are on', () => {
		// RichTextInput.svelte does this when the message input mounts.
		marked.use({ breaks: true, gfm: true });
		expect(digests()).toEqual(BASELINE.breaks);
	});
});
