// What an admin settings form needs around the JSON it sends: reading a free-text "additional
// parameters" field, and turning the server's answer to a bad form into a sentence.

/**
 * Parse a settings field that must hold a JSON object. Blank means {}.
 * Returns null when the text is not valid JSON or is anything but an object.
 */
export const parseJsonObject = (value: unknown): Record<string, unknown> | null => {
	if (value === null || value === undefined) return {};
	if (typeof value === 'object') {
		return Array.isArray(value) ? null : (value as Record<string, unknown>);
	}
	if (typeof value !== 'string') return null;
	if (value.trim() === '') return {};
	try {
		const parsed = JSON.parse(value);
		return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : null;
	} catch {
		return null;
	}
};

/**
 * One line of text for the `detail` of a request the server refused as malformed (HTTP 422).
 * FastAPI sends a list of { loc, msg } there, which a toast would show as "[object Object]".
 * Each problem is named by its field: "IMAGE_STEPS: Input should be a valid integer".
 */
export const validationErrorText = (detail: unknown[]): string =>
	detail
		.map((item) => {
			if (typeof item === 'string') return item;
			const { loc, msg } = (item ?? {}) as { loc?: unknown; msg?: unknown };
			if (typeof msg !== 'string' || msg === '') return JSON.stringify(item);
			// loc is ["body", "FIELD", ...]; "body" tells the reader nothing.
			const field = Array.isArray(loc) ? loc.filter((part) => part !== 'body').join('.') : '';
			return field ? `${field}: ${msg}` : msg;
		})
		.join(', ');
