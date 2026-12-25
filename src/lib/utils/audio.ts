// 10ms of silence. Played during a tap, it unlocks an <audio> element on iOS Safari,
// which otherwise refuses any play() that does not come straight from a user gesture.
// Spoken replies are fetched first and played afterwards, outside the tap, so without
// this they were blocked silently.
const SILENT_WAV =
	'data:audio/wav;base64,UklGRsQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YaAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA';

/** Call synchronously inside a click or tap handler, before any await. */
export const unlockAudioElement = (el: HTMLAudioElement | null | undefined) => {
	if (!el || el.dataset.unlocked === 'true') return;
	try {
		el.muted = false;
		el.src = SILENT_WAV;
		el.dataset.unlocked = 'true';
		el.play()
			?.then(() => {
				if (el.src === SILENT_WAV) el.pause();
			})
			.catch((error) => {
				// AbortError just means real audio replaced the silence, which is fine.
				if (error?.name === 'NotAllowedError') delete el.dataset.unlocked;
			});
	} catch (error) {
		delete el.dataset.unlocked;
	}
};

/** Mark an element as locked again after the browser refused to play it. */
export const markAudioElementLocked = (el: HTMLAudioElement | null | undefined) => {
	if (el) delete el.dataset.unlocked;
};

// A blob: URL keeps its audio in memory until it is revoked or the page unloads. The
// queue is the only holder of the URLs it is given and never plays one twice, so it
// lets each go once the element has moved off it. Other kinds of URL are left alone.
const revokeBlobUrl = (url) => {
	if (typeof url === 'string' && url.startsWith('blob:')) URL.revokeObjectURL(url);
};

export class AudioQueue {
	constructor(audioElement) {
		this.audio = audioElement;
		this.queue = [];
		this.current = null;
		this.id = null;

		// The call overlay plays through this same element; only advance our own queue.
		this._onEnded = () => {
			if (this.current) this.next();
		};
		this.audio.addEventListener('ended', this._onEnded);

		this.onStopped = null; // optional callback
	}

	setId(newId) {
		console.log('Setting audio queue ID to:', newId);
		if (this.id !== newId) {
			this.stop();
			this.id = newId;
			if (this.onStopped) this.onStopped({ event: 'id-change', id: newId });
		}
	}

	setPlaybackRate(rate) {
		console.log('Setting audio playback rate to:', rate);
		this.audio.playbackRate = rate;
	}

	enqueue(url) {
		console.log('Enqueuing audio URL:', url);
		this.queue.push(url);

		// Auto-play if nothing is currently playing or loaded
		if (this.audio.paused && !this.current) {
			this.next();
		}
	}

	play() {
		if (!this.current && this.queue.length > 0) {
			this.next();
		} else {
			this._play();
		}
	}

	_play() {
		this.audio.muted = false;
		this.audio.play()?.catch((error) => {
			console.error('Audio playback failed:', error);
			if (error?.name === 'NotAllowedError') {
				markAudioElementLocked(this.audio);
				this.stop();
			}
		});
	}

	next() {
		const previous = this.current;
		this.current = this.queue.shift();
		if (this.current) {
			this.audio.src = this.current;
			this._play();
			console.log('Playing audio URL:', this.current);
			if (previous !== this.current) revokeBlobUrl(previous);
		} else {
			this.stop();
			// stop() no longer knows the URL that just finished.
			revokeBlobUrl(previous);
			if (this.onStopped) this.onStopped({ event: 'empty-queue', id: this.id });
		}
	}

	stop() {
		const held = [this.current, ...this.queue];
		this.audio.pause();
		this.audio.currentTime = 0;
		this.audio.src = '';
		this.queue = [];
		this.current = null;
		held.forEach(revokeBlobUrl);
		if (this.onStopped) this.onStopped({ event: 'stop', id: this.id });
	}

	destroy() {
		this.audio.removeEventListener('ended', this._onEnded);
		this.stop();
		this.onStopped = null;
		this.audio = null;
	}
}
