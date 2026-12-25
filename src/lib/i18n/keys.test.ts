import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createInstance } from 'i18next';
import { describe, expect, it } from 'vitest';

// The app uses English text as the translation key and leaves i18next's separators at their
// defaults (':' for namespaces, '.' for nested keys). i18next only skips splitting when a key
// "looks like natural language", so a key such as 'Warning:' or 'v1.2' is silently cut and the
// user sees an empty or mangled string. This test runs every literal key in src/ through
// i18next with the app's options and fails when one does not come back unchanged.
//
// If it fails on a key you added: reword the key so it has a space, comma, '?', '!' or ';'
// before its first '.', and is not a single word ending in ':' (put the colon in the markup).

const SRC = fileURLToPath(new URL('../../', import.meta.url));

// Keys that already come back changed in upstream Open WebUI. They are upstream's to fix; they
// are listed so the test stays green on them and still catches every new one.
const UPSTREAM_KNOWN_BROKEN = new Set([
	'lib/components/admin/Functions/FunctionEditor.svelte|Warning:',
	'lib/components/admin/Settings/Pipelines.svelte|Warning:',
	'lib/components/workspace/Tools/ToolkitEditor.svelte|Warning:',
	'lib/components/admin/Settings/Documents.svelte|https://mineru.net/api/v4',
	'lib/components/admin/Settings/Documents.svelte|http://localhost:8000'
]);

const KEY_PATTERN = /i18n\.t\(\s*(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)"|`((?:[^`\\$]|\\.)*)`)/g;

const sourceFiles = (dir: string): string[] =>
	readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
		const path = join(dir, entry.name);
		if (entry.isDirectory()) return sourceFiles(path);
		return /\.(svelte|ts|js)$/.test(entry.name) && !/\.test\.ts$/.test(entry.name) ? [path] : [];
	});

const unescape = (raw: string) =>
	raw.replace(/\\(.)/g, (_, char) => (char === 'n' ? '\n' : char === 't' ? '\t' : char));

/** Every literal `i18n.t('...')` key in a source text. */
export const literalKeys = (source: string): string[] =>
	[...source.matchAll(KEY_PATTERN)].map((match) => unescape(match[1] ?? match[2] ?? match[3]));

const translator = async () => {
	const instance = createInstance();
	// The same options as initI18n in ./index.ts, with no translations loaded: every key must
	// fall back to itself.
	await instance.init({
		lng: 'en-US',
		ns: 'translation',
		returnEmptyString: false,
		interpolation: { escapeValue: false },
		resources: { 'en-US': { translation: {} } }
	});
	return (key: string) => instance.t(key, { skipInterpolation: true });
};

describe('i18n keys', () => {
	it('finds keys in all three quote styles', () => {
		expect(
			literalKeys(
				"$i18n.t('One') + i18n.t(\"Two\", { a }) + $i18n.t(`Three`) + $i18n.t('It\\'s') + $i18n.t(name)"
			)
		).toEqual(['One', 'Two', 'Three', "It's"]);
	});

	it('shows that the check catches a key i18next would cut', async () => {
		const t = await translator();
		expect(t('Warning:')).not.toBe('Warning:');
		expect(t('Saved. Reload to see it')).toBe('Saved. Reload to see it');
	});

	it('every literal key in src/ comes back from i18next unchanged', async () => {
		const t = await translator();
		const broken: string[] = [];
		const stillBroken = new Set<string>();
		let count = 0;

		for (const path of sourceFiles(SRC)) {
			const file = relative(SRC, path).replace(/\\/g, '/');
			for (const key of literalKeys(readFileSync(path, 'utf8'))) {
				count += 1;
				if (t(key) === key) continue;
				const id = `${file}|${key}`;
				if (UPSTREAM_KNOWN_BROKEN.has(id)) stillBroken.add(id);
				else broken.push(`${file}: ${JSON.stringify(key)} is shown as ${JSON.stringify(t(key))}`);
			}
		}

		// Guards against the walk or the pattern quietly finding nothing.
		expect(count).toBeGreaterThan(3000);
		expect(broken).toEqual([]);
		// An entry that is no longer broken (or no longer there) should leave the list.
		expect([...UPSTREAM_KNOWN_BROKEN].filter((id) => !stillBroken.has(id))).toEqual([]);
	});
});
