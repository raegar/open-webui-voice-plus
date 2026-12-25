// One sentence for whatever a request helper threw, so a toast never says "[object Object]".
import { validationErrorText } from './jsonParams';

/**
 * The text to show for a failed request. Accepts everything the fetch helpers throw:
 * a sentence, the server's JSON body ({ detail: "sentence" }, or { detail: [{ loc, msg }] }
 * for a wrongly typed field), or the Error of a request that never got an answer.
 */
export const apiErrorText = (err: unknown, fallback = 'The request failed'): string => {
	if (typeof err === 'string') return err.trim() ? err : fallback;
	const detail = (err as { detail?: unknown } | null)?.detail;
	if (typeof detail === 'string' && detail.trim()) return detail;
	if (Array.isArray(detail) && detail.length) return validationErrorText(detail);
	if (err instanceof Error && err.message) return err.message;
	return fallback;
};
