// Voice mode speaks a reply one sentence at a time while the reply is still being
// written. Each sentence is sent for synthesis as it arrives; a loop then plays
// them in order. This is that loop's decision, kept apart so it can be tested.

export type SpeechStep = 'play' | 'skip' | 'wait' | 'done';

export type SpeechQueueState = {
	/** A sentence is waiting at the head of the queue. */
	hasSentence: boolean;
	/** Its audio has been made. */
	ready: boolean;
	/** Making its audio failed. */
	failed: boolean;
	/** The reply is complete: no more sentences will arrive. */
	finished: boolean;
};

/**
 * What the playback loop does next.
 * - play: speak the sentence at the head of the queue
 * - skip: drop it, because its audio could not be made and never will be
 * - wait: look again shortly (audio still being made, or more of the reply to come)
 * - done: the reply is over and everything speakable has been spoken
 */
export const nextSpeechStep = (state: SpeechQueueState): SpeechStep => {
	if (state.hasSentence) {
		if (state.ready) return 'play';
		return state.failed ? 'skip' : 'wait';
	}
	return state.finished ? 'done' : 'wait';
};
