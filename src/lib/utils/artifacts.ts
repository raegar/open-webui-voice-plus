import { getCodeBlockContents } from '$lib/utils';

export type ArtifactContent = { type: string; content: string };

type CodeBlockContents = {
	codeBlocks: { lang: string; code: string }[];
	html: string;
	css: string;
	js: string;
};

type Parse = (content: string) => CodeBlockContents;

/** For each message, the text it was last read with and the artifacts found in it. */
export type ArtifactCache = WeakMap<object, { content: string; items: ArtifactContent[] }>;

/**
 * The artifacts in one reply: a single page built from its html, css and js blocks, or
 * else each svg drawing. The page is the document the Artifacts pane shows as it is.
 */
export const messageArtifacts = (
	content: string,
	parse: Parse = getCodeBlockContents as Parse
): ArtifactContent[] => {
	const {
		codeBlocks: codeBlocks,
		html: htmlContent,
		css: cssContent,
		js: jsContent
	} = parse(content);

	if (htmlContent || cssContent || jsContent) {
		// Moved from Chat.svelte unchanged, so the page is the same to the last space.
		// `<${''}style>` is how a Svelte file has to spell that tag.
		const renderedContent = `
                        <!DOCTYPE html>
                        <html lang="en">
                        <head>
                            <meta charset="UTF-8">
                            <meta name="viewport" content="width=device-width, initial-scale=1.0">
							<${''}style>
								body {
									background-color: white; /* Ensure the iframe has a white background */
								}

								${cssContent}
							</${''}style>
                        </head>
                        <body>
                            ${htmlContent}

							<${''}script>
                            	${jsContent}
							</${''}script>
                        </body>
                        </html>
                    `;
		return [{ type: 'iframe', content: renderedContent }];
	}

	// Check for SVG content
	const drawings: ArtifactContent[] = [];
	for (const block of codeBlocks) {
		if (block.lang === 'svg' || (block.lang === 'xml' && block.code.includes('<svg'))) {
			drawings.push({ type: 'svg', content: block.code });
		}
	}
	return drawings;
};

/**
 * The artifacts of a conversation, in order, from its messages oldest first.
 *
 * This runs on every frame while a reply streams, and only the streaming reply can have
 * changed since the frame before. So each message is read once and its artifacts are
 * kept in `cache` until its text changes. The list and its items are new every time.
 */
export const collectArtifactContents = (
	messages: any[],
	cache: ArtifactCache,
	parse: Parse = getCodeBlockContents as Parse
): ArtifactContent[] => {
	const contents: ArtifactContent[] = [];
	for (const message of messages) {
		if (message?.role !== 'user' && message?.content) {
			let entry = cache.get(message);
			if (!entry || entry.content !== message.content) {
				entry = { content: message.content, items: messageArtifacts(message.content, parse) };
				cache.set(message, entry);
			}
			for (const item of entry.items) {
				contents.push({ ...item });
			}
		}
	}
	return contents;
};
