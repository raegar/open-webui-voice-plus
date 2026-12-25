// Compile Svelte components one by one to catch syntax and compiler errors in
// seconds, without the full svelte-check or a production build.
//
//   node scripts/dev/compile_svelte.mjs "src/routes/(app)/video/+page.svelte" src/lib/components/...
//
// It does not type-check; it proves the file parses and compiles the way the
// build will compile it. Compiler warnings are printed but do not fail the run.
import { readFileSync } from 'node:fs';
import { compile } from 'svelte/compiler';

const files = process.argv.slice(2);
if (!files.length) {
	console.error('usage: node scripts/dev/compile_svelte.mjs <file.svelte> [...]');
	process.exit(2);
}

let failed = 0;
for (const file of files) {
	try {
		const source = readFileSync(file, 'utf8');
		const { warnings } = compile(source, { filename: file, generate: 'client' });
		const shown = warnings.filter((w) => !String(w.code).startsWith('a11y'));
		console.log(`ok    ${file}${warnings.length ? `  (${warnings.length} warnings, ${warnings.length - shown.length} a11y)` : ''}`);
		for (const w of shown.slice(0, 5)) console.log(`      ${w.code}: ${w.message.split('\n')[0]}`);
	} catch (error) {
		failed += 1;
		const where = error.start ? `:${error.start.line}:${error.start.column}` : '';
		console.error(`FAIL  ${file}${where}\n      ${error.message}`);
	}
}
process.exit(failed ? 1 : 0);
