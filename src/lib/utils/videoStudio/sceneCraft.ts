// Rules for writing a scene, given to the drafting model on top of each workflow's own format
// rules. They come from one MiniMax H3 user's month of same-seed comparisons across
// about 1,750 clips, kept to the findings a drafting model can act on:
//  - a clip reads as genuine when everything in it belongs to one small world, most
//    of all a reason for the camera to be there;
//  - a thin scene makes the model copy its reference picture;
//  - slow, floating motion comes from runtime the script leaves empty, and asking for
//    "real time" does not fix it;
//  - several lines of dialogue are all spoken, rushed, rather than any being dropped;
//  - unscripted background voices come out as gibberish;
//  - large short captions are spelled correctly, small signs and logos are not.

export const SCENE_CRAFT_RULES = `Writing the scene:
- One coherent world. Before writing, settle the small world this clip lives in and make every detail agree with it: why a camera is there and who or what holds it, who else is present and what they want, what was happening a moment before the first frame, why people are dressed as they are, and what the place sounds like. Take these from the creative direction and the filming style wherever they decide them; where they are silent, choose the most ordinary explanation that fits what happens and keep to it. Never change what happens to suit a premise. Show the world through concrete things seen and heard, never as backstory or explanation.
- A specific place. State where the scene is, what surrounds the people, the time of day and where the light comes from. A thinly described scene makes the video model copy its reference picture or first frame instead of staging the scene.
- No empty time. Every second has something concrete and visible happening, in order: a reach, a turn, a step, an interruption, a reaction. Runtime with nothing specified is filled with slow, floating motion. Pace comes from what happens, so never write "real time", "natural speed", "normal speed" or the like, and never add adjectives to rescue a vague action: write the action itself.
- Speech needs room. Keep to the number of spoken lines in the constraints and leave a beat after each for someone to react. Anyone else who can be heard, in the background or off screen, either has their exact words written or is stated to be silent. Never write chatter, murmuring or crowd talk: it comes out as gibberish.
- Readable text is large and short. Visible writing works only as a big caption, title or sign of a few words. Never depend on a small sign, label, logo or screen being readable: leave it out or keep it out of focus.`;

/**
 * How many separate spoken lines a clip has room for. The video model never leaves a
 * line out: given more than fit, it speaks all of them too fast. One line for each
 * five seconds leaves time for a reaction after it.
 */
export const dialogueLineBudget = (seconds: number): number => Math.max(1, Math.round(seconds / 5));

// The rules and the spoken-line limit are one option, off unless the owner ticks it.
// With it off both functions below add nothing, so the drafting request is exactly the
// one sent before the rules existed.

/** The rules as the tail of a drafting system prompt. */
export const sceneCraftSystemRules = (enabled: boolean): string =>
	enabled ? `\n\n${SCENE_CRAFT_RULES}` : '';

/** The hard-constraint line giving the spoken-line limit, with its line break. */
export const spokenLinesConstraint = (enabled: boolean, seconds: number): string =>
	enabled
		? `- Separate spoken lines: ${dialogueLineBudget(seconds)} at most, each short, with a beat left after it for a reaction\n`
		: '';

/**
 * Spoken lines in a brief: one per <d> tag. Timeline briefs carry speech as plain
 * prose, which cannot be counted reliably, so they count as none.
 */
export const countSpokenLines = (text: string): number =>
	[...(text ?? '').matchAll(/<d>([\s\S]*?)<\/d>/gi)].filter(([, inner]) =>
		inner.replace(/\[[^\]]*\]/g, ' ').trim()
	).length;
