// The reference sheet tells the drafting model which <Picture N> shows whom. The
// numbering is positional, so the sheet is worked out from the pictures as they are
// attached right now: removing one renumbers every picture after it, and a sheet
// written once at load time would then put the wrong face to a name.

import { excludeAttachedNpcs } from '$lib/utils/sceneCast';

export const MAX_REFERENCE_IMAGES = 9;
// MiniMaxH3ReferenceToVideo caps standalone ref_audios at 3.
export const MAX_REFERENCE_AUDIOS = 3;

export type RosterEntry = {
	name?: string;
	description?: string;
	imageFileIds?: string[];
	voiceFileId?: string;
	kind?: string;
	appliesTo?: string;
	outfit?: string;
	outfitDescription?: string;
	state?: string;
};

/** A roster entry in sheet order, with the key its pictures are tagged with. */
export type SheetEntry = RosterEntry & { key: string };

export type ReferenceSheet = {
	/** CAST / SETTING / WARDROBE text for the drafting model, or null when empty. */
	summary: string | null;
	/** Voice file ids, in the same order as the <Audio N> labels in the summary. */
	voices: string[];
	/** Names of the people on the sheet, for the POV subject picker. */
	castNames: string[];
};

const kindOf = (entry: { kind?: string }) => entry?.kind ?? 'character';

/**
 * Characters first, then scene references, then the Game Master's NPCs, keeping the
 * order within each group. NPCs come last so they only take the slots the chat's own
 * characters and references leave free.
 */
export const orderRoster = (roster: RosterEntry[]): SheetEntry[] =>
	[
		...roster.filter((entry) => kindOf(entry) === 'character'),
		...roster.filter((entry) => kindOf(entry) !== 'character' && kindOf(entry) !== 'npc'),
		...excludeAttachedNpcs(
			roster.filter((entry) => kindOf(entry) === 'npc'),
			roster
		)
	].map((entry, index) => ({ ...entry, key: `roster-${index}` }));

/**
 * `pictureKeys[i]` is the key of the entry that <Picture i+1> stands for, or
 * undefined for a picture the user added by hand.
 */
export const buildReferenceSheet = (
	entries: SheetEntry[],
	pictureKeys: (string | undefined)[]
): ReferenceSheet => {
	const NL = '\n';
	const indicesOf = (entry: SheetEntry) =>
		pictureKeys.flatMap((key, index) => (key === entry.key ? [index + 1] : []));
	// Only an outfit that still has a picture gets a WARDROBE entry to point at.
	const pictured = (name: string) =>
		entries.some(
			(entry) =>
				entry?.kind === 'outfit' && entry?.name?.trim() === name && indicesOf(entry).length > 0
		);

	const voices: string[] = [];
	const cast: string[] = [];
	const castNames: string[] = [];
	const settingRefs: string[] = [];
	const wardrobe: string[] = [];

	for (const entry of entries) {
		const indices = indicesOf(entry);
		// An NPC without a picture is still in the scene: describe them from text.
		if (indices.length === 0 && kindOf(entry) === 'npc' && entry?.name?.trim()) {
			const description = entry?.description?.trim() || 'No written description provided.';
			cast.push(
				`${entry.name.trim()} — no reference picture and no voice recording. Describe them in full from this text: ${description}`
			);
			castNames.push(entry.name.trim());
			continue;
		}
		if (indices.length === 0) continue;

		const pictures = indices.map((index) => `<Picture ${index}>`).join(', ');
		const name = entry?.name ?? 'Unnamed';
		const description =
			entry?.description?.trim() || 'No written description provided; rely on the images.';
		const kind = entry?.kind ?? 'character';

		if (kind === 'location') {
			settingRefs.push(
				`${name} — ${pictures}. Mark fully_preserved. This is the environment the scene takes place in, not a person: it never speaks, moves of its own accord, or is treated as a subject. ${description}`
			);
		} else if (kind === 'outfit') {
			const target = entry?.appliesTo || 'whichever person wears it';
			wardrobe.push(
				`${name} — ${pictures}. Mark attribute_transfer onto ${target}: take the garments only. Never take the face or body of whoever is pictured wearing them, or the background, room, lighting, pose, camera angle or framing of these pictures: they are a clothing catalogue, not a frame of the scene. ${description}`
			);
		} else {
			// A voice only earns an <Audio N> label if the character is actually shown.
			let audioLabel = '';
			// The server reads the voice by id, so it is never downloaded here.
			if (entry?.voiceFileId && voices.length < MAX_REFERENCE_AUDIOS) {
				voices.push(entry.voiceFileId);
				audioLabel = ` Their speaking voice is <Audio ${voices.length}>.`;
			} else {
				audioLabel = ' No voice recording.';
			}
			// Clothing is layered: a chosen outfit replaces the clothing in the library
			// description, and present state overrides both, since it records what has
			// changed during the scene.
			const outfit = entry?.outfit?.trim();
			const inWardrobe = !!outfit && pictured(outfit);
			const outfitDetail = entry?.outfitDescription?.trim();
			const outfitLine = outfit
				? ` They are wearing ${outfit}${inWardrobe ? ' (see WARDROBE)' : outfitDetail ? `: ${outfitDetail}` : ''} — this replaces any clothing in the description.`
				: '';
			const state = entry?.state?.trim();
			const stateLine = state
				? ` Right now they are: ${state} — this overrides any clothing in the description${outfit ? ' and the outfit' : ''}.`
				: '';
			cast.push(`${name} — ${pictures}.${audioLabel} ${description}${outfitLine}${stateLine}`);
			if (entry?.name?.trim()) castNames.push(entry.name.trim());
		}
	}

	const sections: string[] = [];
	if (cast.length) sections.push('CAST' + NL + cast.join(NL));
	if (settingRefs.length) sections.push('SETTING' + NL + settingRefs.join(NL));
	if (wardrobe.length) sections.push('WARDROBE' + NL + wardrobe.join(NL));
	return {
		summary: sections.length ? sections.join(NL + NL) : null,
		voices,
		castNames: [...new Set(castNames)]
	};
};

/** The highest <Picture N> a brief cites, or 0 when it cites none. */
export const highestPictureCited = (brief: string): number =>
	Math.max(
		0,
		...[...(brief ?? '').matchAll(/<Picture\s*(\d+)>/gi)].map((match) => Number(match[1]))
	);

/**
 * Whether removing the picture at `index` (0-based) from `count` pictures changes the
 * number of any picture that stays. Removing the last one does not.
 */
export const removalShiftsNumbers = (index: number, count: number): boolean =>
	index >= 0 && index < count - 1;
