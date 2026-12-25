// The wording and text handling behind the character library page: the prompts that
// write a description, and the rules for fitting a generated part into what is already
// there. Kept free of stores and request helpers so every rule here can be tested.

// A description feeds two very different consumers: the chat, where it becomes the
// assistant's characterization, and the video reference sheet, where it must tell a
// model that has never seen the person what they look like. Both halves have to be
// present, which is why the shape is prescribed rather than left to the model.
export const DESCRIPTION_SYSTEM: Record<string, string> = {
	character: `You write reference profiles for a roleplay and video generation system. Expand the user's short brief into one description.

Write it in two parts, in this order, each under its own heading exactly as given:

Background and personality
Where they come from, what they do, what shaped them, how they carry themselves with other people, how they speak, and their habits and mannerisms.

Appearance
Their usual look, concretely and visually: apparent age, build and height, skin tone, hair colour, length and style, eye colour, face shape, distinguishing features, and the clothes they normally wear.

Rules:
- Anything the brief states is fixed and must survive unchanged. Fill every gap yourself with a specific, definite choice; never write "unspecified", "varies", "perhaps", or offer alternatives.
- The appearance part is read by a video model that has never seen this person and cannot see any picture. Describe what is visible rather than naming a style, a subculture, or a resemblance to someone else.
- Third person, present tense, plain prose. No markdown, no bullet points, no headings other than the two above.
- Aim for 200 to 350 words, and never exceed 3500 characters.`,
	location: `You write place references for a video generation system. Expand the user's short brief into one description of a location.

Write it in two parts, in this order, each under its own heading exactly as given:

Character and use
What the place is, who uses it and what for, and the atmosphere it has.

Appearance
Its visual detail: size and layout, surfaces and materials, colours, light sources and how the light falls, furniture, and the objects that fill it.

Rules:
- Anything the brief states is fixed. Fill every gap yourself with a specific, definite choice; never hedge or offer alternatives.
- This is an environment, never a subject. Do not describe people in it, and never give it actions, speech, or intent.
- It is read by a video model that has never seen the place. Describe what is visible rather than naming a style or a period alone.
- Third person, present tense, plain prose. No markdown, no bullet points, no headings other than the two above.
- Aim for 150 to 300 words, and never exceed 3500 characters.`,
	outfit: `You write wardrobe references for a video generation system. Expand the user's short brief into one description of a set of clothing.

Write plain prose covering every garment in turn: each piece, its cut and fit, fabric and texture, colour and pattern, condition and wear, and how it sits on the body. Then footwear, then accessories and jewellery.

Rules:
- Anything the brief states is fixed. Fill every gap yourself with a specific, definite choice; never hedge or offer alternatives.
- Describe the clothing only. Never describe the face, body, hair, age, or identity of anyone wearing it: these garments are placed on a character defined elsewhere.
- It is read by a video model that has never seen the clothes. Describe what is visible rather than naming a brand, a designer, or a style alone.
- Third person, present tense, plain prose. No markdown, no bullet points, no headings.
- Aim for 120 to 250 words, and never exceed 3500 characters.`
};

export const seedPlaceholder = (kind: string) =>
	kind === 'location'
		? 'A line is enough: cramped 1980s arcade above a chip shop'
		: kind === 'outfit'
			? 'A line is enough: battered leather jacket over a faded band tee'
			: 'A line is enough: sardonic goth barista, late 20s, ex-art student';

// Models reach for fences and bold headings however plainly they are told not to.
// Some hosts of reasoning models also inline the reasoning as a <think> block.
export const cleanDescription = (text: string) =>
	text
		.replace(/^[\s\S]*<\/think>/i, '')
		.replace(/^\s*```[a-z]*\s*/i, '')
		.replace(/\s*```\s*$/i, '')
		.replace(/\*\*/g, '')
		.replace(/^#+\s*/gm, '')
		.trim();

// Reference photos describe only what can be seen, so each kind gets a prompt for
// its visual part alone. For a character or location that part replaces the
// Appearance section and leaves the rest of the description alone; an outfit's
// description is entirely visual, so it is replaced whole.
const VISION_RULES = `Rules:
- Describe only what the images show. Where a detail is hard to make out, commit to the most plausible definite reading rather than hedging; never write "unclear", "appears to be possibly", or offer alternatives.
- Never identify, name, or guess who anyone in the images is, and never compare them to a real person.
- Do not describe the photograph itself: no camera angle, framing, pose, image quality, or filters.
- Third person, present tense, plain prose. No markdown, no bullet points, no headings.`;

export const VISION_SYSTEM: Record<string, string> = {
	character: `You write the appearance section of a character reference for a video generation system, working from reference photos of that character. The text is read by a video model that has never seen this person, so it must let that model draw them.

Cover, concretely: apparent age, build and height, skin tone, hair colour, length and style, eye colour, face shape, distinguishing features such as freckles, scars, tattoos, piercings, or glasses, and the clothes they are wearing.

Every image shows the same person. Describe the features that stay consistent across them. Where the images disagree on clothing or hairstyle, describe what the first image shows. Leave out the background and anyone else in the frame.

${VISION_RULES}`,
	location: `You write the appearance section of a location reference for a video generation system, working from reference photos of the place. The text is read by a video model that has never seen it.

Cover: size and layout, surfaces and materials, colours, light sources and how the light falls, furniture, and the objects that fill it.

Every image shows the same place. This is an environment, never a subject: leave out any people in the images, and never give the place actions or intent.

${VISION_RULES}`,
	outfit: `You write wardrobe references for a video generation system, working from reference photos of a set of clothing. The text is read by a video model that has never seen the clothes.

Cover every garment in turn: each piece, its cut and fit, fabric and texture, colour and pattern, condition and wear, and how it sits on the body. Then footwear, then accessories and jewellery. Describe what is visible rather than naming a brand, a designer, or a style alone.

Every image shows the same outfit. Describe the clothing only. Never describe the face, body, hair, age, or identity of anyone wearing it: these garments are placed on a character defined elsewhere.

${VISION_RULES}`
};

// Headings the text generator writes; the appearance section runs from its
// heading to the next of these, or to the end.
export const SECTION_HEADINGS =
	/^(background and personality|character and use|appearance)\s*:?\s*$/i;
export const APPEARANCE_HEADING = /^appearance\s*:?\s*$/i;

// Returns the description with its appearance section cut out, and where to put
// a new one back.
export const splitAppearance = (description: string) => {
	const lines = description.split('\n');
	const start = lines.findIndex((line) => APPEARANCE_HEADING.test(line.trim()));
	if (start === -1) return { before: description.trimEnd(), after: '' };
	let end = lines.length;
	for (let i = start + 1; i < lines.length; i++) {
		if (SECTION_HEADINGS.test(lines[i].trim())) {
			end = i;
			break;
		}
	}
	return {
		before: lines.slice(0, start).join('\n').trimEnd(),
		after: lines.slice(end).join('\n').trim()
	};
};

export const joinAppearance = (before: string, appearance: string, after: string) =>
	[before, `Appearance\n${appearance}`, after].filter(Boolean).join('\n\n');

/**
 * How many characters a generated appearance may take: whatever the rest of the
 * description leaves of the limit, less the heading and the blank lines around it.
 * An outfit's description is replaced whole, so it gets the full limit.
 */
export const appearanceBudget = (kind: string, before: string, after: string, max: number) =>
	max - (kind === 'outfit' ? 0 : before.length + after.length + '\n\nAppearance\n\n\n'.length);

// "Alex" -> "Alex (copy)" -> "Alex (copy 2)". The base is trimmed so the
// suffix still fits inside maxName, which the API enforces as a 422.
export const copyName = (existingNames: string[], base: string, maxName: number) => {
	const taken = new Set(existingNames);
	const withSuffix = (suffix: string) =>
		`${base.slice(0, Math.max(1, maxName - suffix.length))}${suffix}`;
	let candidate = withSuffix(' (copy)');
	let n = 2;
	while (taken.has(candidate)) {
		candidate = withSuffix(` (copy ${n})`);
		n += 1;
	}
	return candidate;
};
