type RandomSource = {
	randomUUID?: () => string;
	getRandomValues?: (array: Uint8Array) => unknown;
};

/**
 * A v4 UUID for a new generation job. crypto.randomUUID() only exists in secure
 * contexts, and the app is regularly opened over the LAN on plain http, where it is
 * undefined; getRandomValues is available there, so fall back to composing the UUID
 * by hand. The backend validates job_id as a UUID, so the shape has to stay exact.
 */
export const createJobId = (
	source: RandomSource | null | undefined = globalThis.crypto as RandomSource | undefined
): string => {
	if (source && typeof source.randomUUID === 'function') return source.randomUUID();
	const bytes = new Uint8Array(16);
	if (source && typeof source.getRandomValues === 'function') {
		source.getRandomValues(bytes);
	} else {
		for (let index = 0; index < bytes.length; index += 1) {
			bytes[index] = Math.floor(Math.random() * 256);
		}
	}
	bytes[6] = (bytes[6] & 0x0f) | 0x40;
	bytes[8] = (bytes[8] & 0x3f) | 0x80;
	const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
	return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
};
