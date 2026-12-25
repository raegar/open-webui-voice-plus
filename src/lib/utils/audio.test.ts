import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AudioQueue } from './audio';

// The parts of an <audio> element the queue touches.
const fakeAudio = () => {
	const element: any = {
		paused: true,
		muted: true,
		src: '',
		currentTime: 0,
		playbackRate: 1,
		dataset: {},
		listeners: {} as Record<string, () => void>,
		addEventListener(type: string, listener: () => void) {
			element.listeners[type] = listener;
		},
		removeEventListener(type: string, listener: () => void) {
			if (element.listeners[type] === listener) delete element.listeners[type];
		},
		play() {
			element.paused = false;
			return Promise.resolve();
		},
		pause() {
			element.paused = true;
		},
		/** The clip that is playing reaches its end. */
		finish() {
			element.paused = true;
			element.listeners.ended?.();
		}
	};
	return element;
};

describe('AudioQueue', () => {
	let revoked: string[];

	beforeEach(() => {
		revoked = [];
		vi.spyOn(URL, 'revokeObjectURL').mockImplementation((url) => {
			revoked.push(url);
		});
		// The queue logs every URL it handles.
		vi.spyOn(console, 'log').mockImplementation(() => {});
	});

	afterEach(() => {
		vi.restoreAllMocks();
	});

	it('plays what it is given in order and lets go of each clip once it has finished', () => {
		const audio = fakeAudio();
		const queue: any = new AudioQueue(audio);
		const events: string[] = [];
		queue.onStopped = ({ event }: { event: string }) => events.push(event);

		queue.enqueue('blob:a');
		queue.enqueue('blob:b');
		expect(audio.src).toBe('blob:a');
		expect(revoked).toEqual([]);

		audio.finish();
		expect(audio.src).toBe('blob:b');
		// Only after the element has moved to the next clip.
		expect(revoked).toEqual(['blob:a']);

		audio.finish();
		expect(audio.src).toBe('');
		expect(revoked).toEqual(['blob:a', 'blob:b']);
		expect(events).toEqual(['stop', 'empty-queue']);
		expect(queue.current).toBeNull();
	});

	it('lets go of the clip that is playing and the ones still waiting when stopped', () => {
		const audio = fakeAudio();
		const queue: any = new AudioQueue(audio);

		queue.enqueue('blob:a');
		queue.enqueue('blob:b');
		queue.enqueue('blob:c');
		queue.stop();

		expect(revoked).toEqual(['blob:a', 'blob:b', 'blob:c']);
		expect(queue.queue).toEqual([]);
		expect(queue.current).toBeNull();
		expect(audio.src).toBe('');
		expect(audio.paused).toBe(true);

		// Nothing is held any more, so stopping again revokes nothing twice.
		queue.stop();
		expect(revoked).toHaveLength(3);
	});

	it('lets go of the old reply when another reply is read aloud', () => {
		const audio = fakeAudio();
		const queue: any = new AudioQueue(audio);

		queue.setId('first');
		queue.enqueue('blob:a');
		queue.enqueue('blob:b');

		queue.setId('first');
		expect(revoked).toEqual([]);

		queue.setId('second');
		expect(revoked).toEqual(['blob:a', 'blob:b']);
	});

	it('revokes only blob URLs', () => {
		const audio = fakeAudio();
		const queue: any = new AudioQueue(audio);

		queue.enqueue('https://example.test/a.mp3');
		queue.enqueue('data:audio/wav;base64,AAAA');
		queue.enqueue('/api/v1/audio/b.mp3');
		audio.finish();
		audio.finish();
		queue.stop();

		expect(revoked).toEqual([]);
	});

	it('does not let go of a clip that is queued twice in a row while it still plays', () => {
		const audio = fakeAudio();
		const queue: any = new AudioQueue(audio);

		queue.enqueue('blob:a');
		queue.enqueue('blob:a');
		audio.finish();

		expect(audio.src).toBe('blob:a');
		expect(revoked).toEqual([]);

		audio.finish();
		expect(revoked).toEqual(['blob:a']);
	});

	it('leaves the element alone when something else was playing through it', () => {
		const audio = fakeAudio();
		const queue: any = new AudioQueue(audio);

		// The call overlay plays its own clips through the same element.
		audio.src = 'blob:overlay';
		audio.finish();

		expect(audio.src).toBe('blob:overlay');
		expect(revoked).toEqual([]);
		expect(queue.current).toBeNull();
	});

	it('lets go of everything and stops listening when destroyed', () => {
		const audio = fakeAudio();
		const queue: any = new AudioQueue(audio);

		queue.enqueue('blob:a');
		queue.enqueue('blob:b');
		queue.destroy();

		expect(revoked).toEqual(['blob:a', 'blob:b']);
		expect(audio.listeners.ended).toBeUndefined();
		expect(queue.audio).toBeNull();
	});

	it('stops and lets go of everything when the browser refuses to play', async () => {
		const audio = fakeAudio();
		audio.dataset.unlocked = 'true';
		audio.play = () =>
			Promise.reject(Object.assign(new Error('blocked'), { name: 'NotAllowedError' }));
		vi.spyOn(console, 'error').mockImplementation(() => {});
		const queue: any = new AudioQueue(audio);

		queue.enqueue('blob:a');
		queue.enqueue('blob:b');
		await Promise.resolve();
		await Promise.resolve();

		expect(revoked).toEqual(['blob:a', 'blob:b']);
		expect(audio.dataset.unlocked).toBeUndefined();
		expect(queue.current).toBeNull();
	});
});
