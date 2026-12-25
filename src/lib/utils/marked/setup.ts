import { marked } from 'marked';

import markedExtension from '$lib/utils/marked/extension';
import markedKatexExtension from '$lib/utils/marked/katex-extension';
import citationExtension from '$lib/utils/marked/citation-extension';
import footnoteExtension from '$lib/utils/marked/footnote-extension';
import { disableSingleTilde } from '$lib/utils/marked/strikethrough-extension';
import { mentionExtension } from '$lib/utils/marked/mention-extension';

// `marked` is one shared object for the whole page and `marked.use` only ever adds:
// every call puts the extension's tokenizers in front of the ones already there and
// wraps the `del` tokenizer once more. Registering from each Markdown component made
// every parse slower with every message shown, until a page reload. So the chat
// extensions are registered here, once per page.

const options = {
	throwOnError: false,
	breaks: true
};

let chatExtensionsRegistered = false;
let copyExtensionsRegistered = false;

/**
 * Register the extensions chat messages are parsed with, on the shared `marked`.
 * Called by every Markdown component; only the first call does anything.
 * The order is the order Markdown.svelte always used and decides which tokenizer wins.
 */
export const setupMarked = () => {
	if (chatExtensionsRegistered) return;
	chatExtensionsRegistered = true;

	marked.use(markedKatexExtension(options));
	marked.use(markedExtension(options));
	marked.use(citationExtension(options));
	marked.use(footnoteExtension(options));
	marked.use(disableSingleTilde);
	marked.use({
		extensions: [
			mentionExtension({ triggerChar: '@' }),
			mentionExtension({ triggerChar: '#' }),
			mentionExtension({ triggerChar: '$' })
		]
	});
};

/**
 * The two extensions a formatted copy needs (maths and details blocks). Once a message
 * has been rendered they are already there; before that only these two are added, as
 * `copyToClipboard` always did, so pages without chat messages keep plain `marked`.
 */
export const setupMarkedForCopy = () => {
	if (chatExtensionsRegistered || copyExtensionsRegistered) return;
	copyExtensionsRegistered = true;

	marked.use(markedKatexExtension(options));
	marked.use(markedExtension(options));
};
