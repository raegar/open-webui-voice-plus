import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
	captureReadingPosition,
	findWordRun,
	restoreReadingPosition,
	wordsIn
} from './readingPosition';

const words = (text: string) => wordsIn(text).map((match) => match[0]);

describe('wordsIn', () => {
	it('takes letters and digits of any script as words and skips punctuation', () => {
		expect(words('"Wait—" Alex said, at 3pm.')).toEqual(['Wait', 'Alex', 'said', 'at', '3pm']);
		expect(words('café déjà 東京 2026')).toEqual(['café', 'déjà', '東京', '2026']);
		expect(words('… — "" ?!')).toEqual([]);
	});

	it('splits a word at an apostrophe or hyphen', () => {
		expect(words("didn't well-known")).toEqual(['didn', 't', 'well', 'known']);
	});

	it('reports where each word starts', () => {
		expect(wordsIn('  one, two').map((match) => match.index)).toEqual([2, 7]);
	});
});

describe('findWordRun', () => {
	const text = words('the door was shut and the door was open and the door was gone');
	//                  0   1    2   3    4   5   6    7   8    9   10  11   12  13

	it('finds a run that has not moved', () => {
		expect(findWordRun(text, ['shut', 'and', 'the'], 3)).toBe(3);
	});

	it('finds a run that moved because words were added or removed before it', () => {
		expect(findWordRun(text, ['was', 'open'], 2)).toBe(7);
		expect(findWordRun(text, ['was', 'open'], 30)).toBe(7);
	});

	it('picks the nearest of several identical runs', () => {
		expect(findWordRun(text, ['the', 'door', 'was'], 0)).toBe(0);
		expect(findWordRun(text, ['the', 'door', 'was'], 4)).toBe(5);
		expect(findWordRun(text, ['the', 'door', 'was'], 9)).toBe(10);
		expect(findWordRun(text, ['the', 'door', 'was'], 99)).toBe(10);
	});

	it('keeps the earlier run when two are equally near', () => {
		// "a" is at 0 and at 2, and 1 is as far from one as from the other.
		expect(findWordRun(['a', 'b', 'a'], ['a'], 1)).toBe(0);
	});

	it('returns -1 when the run is gone', () => {
		expect(findWordRun(text, ['door', 'is'], 1)).toBe(-1);
		expect(findWordRun([], ['door'], 0)).toBe(-1);
	});

	it('returns -1 when there are fewer words now than in the run', () => {
		expect(findWordRun(['the', 'door'], ['the', 'door', 'was'], 0)).toBe(-1);
	});

	it('matches a run at the very end and a one-word run', () => {
		expect(findWordRun(text, ['was', 'gone'], 0)).toBe(12);
		expect(findWordRun(text, ['gone'], 0)).toBe(13);
	});

	it('is exact about case', () => {
		expect(findWordRun(['The', 'door'], ['the'], 0)).toBe(-1);
	});
});

// A page laid out by arithmetic, so the scrolling can be tested without a browser:
// every paragraph is one run of text, 40 characters to a 20px line.
const LINE = 20;
const CHARS = 40;

type FakeParagraph = ReturnType<typeof paragraphAt>;

const fakeDocument = {
	createTreeWalker(root: any) {
		const nodes = [...root.nodes];
		return { nextNode: () => nodes.shift() ?? null };
	},
	createRange() {
		let node: any = null;
		let start = 0;
		let end = 0;
		return {
			selectNodeContents(target: any) {
				node = target.nodes ? target.nodes[0] : target;
				start = 0;
				end = node.textContent.length;
			},
			setStart(target: any, offset: number) {
				node = target;
				start = offset;
			},
			setEnd(target: any, offset: number) {
				node = target;
				end = offset;
			},
			getBoundingClientRect() {
				const lastChar = Math.max(end - 1, start);
				return {
					top: node.top + Math.floor(start / CHARS) * LINE,
					bottom: node.top + (Math.floor(lastChar / CHARS) + 1) * LINE,
					width: end > start ? 100 : 0
				};
			},
			toString: () => node.textContent.slice(start, end)
		};
	}
};

/** A paragraph whose first line is `top` pixels below the top of the window. */
const paragraphAt = (top: number, text: string) => {
	const node: any = { textContent: text, top };
	const paragraph = {
		nodes: [node],
		isConnected: true,
		ownerDocument: fakeDocument,
		get textContent() {
			return node.textContent;
		},
		setText(next: string) {
			node.textContent = next;
		},
		moveBy(pixels: number) {
			node.top += pixels;
		}
	};
	node.parentElement = { closest: () => paragraph };
	return paragraph;
};

const contentOf = (...paragraphs: FakeParagraph[]) =>
	({
		nodes: paragraphs.flatMap((paragraph) => paragraph.nodes),
		ownerDocument: fakeDocument,
		contains: (element: any) => paragraphs.includes(element),
		getBoundingClientRect: () => ({
			top: Math.min(...paragraphs.map((paragraph) => paragraph.nodes[0].top)),
			bottom: Math.max(...paragraphs.map((paragraph) => paragraph.nodes[0].top + LINE))
		})
	}) as unknown as HTMLElement;

/** A scroll container showing the 400px from the top of the window, scrolled part-way. */
const containerAt = (scrollTop: number) =>
	({
		scrollTop,
		scrollHeight: 2000,
		clientHeight: 400,
		isConnected: true,
		getBoundingClientRect: () => ({ top: 0, bottom: 400 })
	}) as unknown as HTMLElement;

const SENTENCE = 'Sam counted the candles again while Alex held the door and Marek kept watch';

describe('captureReadingPosition', () => {
	beforeEach(() => {
		vi.stubGlobal('NodeFilter', { SHOW_TEXT: 4 });
	});

	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it('has nothing to keep without a reply or a scroll container', () => {
		expect(captureReadingPosition(null, containerAt(100))).toBeNull();
		expect(captureReadingPosition(undefined, containerAt(100))).toBeNull();
		expect(captureReadingPosition(contentOf(paragraphAt(50, SENTENCE)), null)).toBeNull();
	});

	it('leaves a reader at the bottom to follow the reply', () => {
		const content = contentOf(paragraphAt(50, SENTENCE));
		expect(captureReadingPosition(content, containerAt(1600))).toBeNull();
		// Within 5px of the bottom still counts as at the bottom.
		expect(captureReadingPosition(content, containerAt(1595))).toBeNull();
		expect(captureReadingPosition(content, containerAt(1594))).not.toBeNull();
	});

	it('ignores a reply that is wholly off screen', () => {
		expect(
			captureReadingPosition(contentOf(paragraphAt(-300, SENTENCE)), containerAt(500))
		).toBeNull();
		expect(
			captureReadingPosition(contentOf(paragraphAt(400, SENTENCE)), containerAt(500))
		).toBeNull();
	});

	it('remembers the first word on screen, with the words after it', () => {
		const above = paragraphAt(-30, SENTENCE);
		const reading = paragraphAt(50, SENTENCE);
		const container = containerAt(500);

		const position = captureReadingPosition(contentOf(above, reading), container);

		expect(position).toMatchObject({
			container,
			paragraph: reading,
			wordIndex: 0,
			top: 50,
			words: ['Sam', 'counted', 'the', 'candles', 'again', 'while', 'Alex', 'held']
		});
	});

	it('starts part-way through a paragraph whose first line is above the screen', () => {
		// The first line is at -10; the second, from character 40, is the first one in view.
		const reading = paragraphAt(-10, SENTENCE);

		const position = captureReadingPosition(contentOf(reading), containerAt(500));

		expect(SENTENCE.slice(40)).toBe(' held the door and Marek kept watch');
		expect(position).toMatchObject({
			wordIndex: 7,
			top: 10,
			words: ['held', 'the', 'door', 'and', 'Marek', 'kept', 'watch']
		});
	});
});

describe('restoreReadingPosition', () => {
	beforeEach(() => {
		vi.stubGlobal('NodeFilter', { SHOW_TEXT: 4 });
	});

	afterEach(() => {
		vi.unstubAllGlobals();
	});

	const reading = () => {
		const paragraph = paragraphAt(50, SENTENCE);
		const container = containerAt(500);
		const position = captureReadingPosition(contentOf(paragraph), container)!;
		return { paragraph, container, position };
	};

	it('does nothing without a position', () => {
		expect(() => restoreReadingPosition(null)).not.toThrow();
	});

	it('scrolls by as much as the line moved, so it stays where the reader had it', () => {
		const { paragraph, container, position } = reading();

		paragraph.moveBy(60);
		restoreReadingPosition(position);
		expect(container.scrollTop).toBe(560);
	});

	it('follows the line up as well as down', () => {
		const { paragraph, container, position } = reading();

		paragraph.moveBy(-35);
		restoreReadingPosition(position);
		expect(container.scrollTop).toBe(465);
	});

	it('finds the words again when text before them in the paragraph changed', () => {
		const paragraph = paragraphAt(-10, SENTENCE);
		const container = containerAt(500);
		const position = captureReadingPosition(contentOf(paragraph), container)!;
		expect(position.words[0]).toBe('held');

		// 41 more characters in front push "held" from the second line to the third.
		paragraph.setText('It was late, and nobody had said a word. ' + SENTENCE);
		restoreReadingPosition(position);
		expect(container.scrollTop).toBe(500 + LINE);
	});

	it('leaves the scroll alone when the line did not move', () => {
		const { paragraph, container, position } = reading();

		paragraph.moveBy(0.5);
		restoreReadingPosition(position);
		expect(container.scrollTop).toBe(500);
	});

	it('leaves the scroll alone when the words are no longer there', () => {
		const { paragraph, container, position } = reading();

		paragraph.setText('Something else entirely.');
		paragraph.moveBy(60);
		restoreReadingPosition(position);
		expect(container.scrollTop).toBe(500);
	});

	it('leaves the scroll alone when the paragraph or the container has left the page', () => {
		const gone = reading();
		gone.paragraph.isConnected = false;
		gone.paragraph.moveBy(60);
		restoreReadingPosition(gone.position);
		expect(gone.container.scrollTop).toBe(500);

		const closed = reading();
		(closed.container as any).isConnected = false;
		closed.paragraph.moveBy(60);
		restoreReadingPosition(closed.position);
		expect(closed.container.scrollTop).toBe(500);
	});

	it('leaves the scroll alone when no words were remembered', () => {
		const { paragraph, container, position } = reading();

		paragraph.moveBy(60);
		restoreReadingPosition({ ...position, words: [] });
		expect(container.scrollTop).toBe(500);
	});
});
