// Test fixture only. A frozen copy of the reference-sheet text as the Video Studio page
// built it inline before the builder was extracted, with the picture fetch replaced by
// `loads(fileId)`. It exists to prove the extracted builder writes the same text.
import { excludeAttachedNpcs } from '$lib/utils/sceneCast';
const MAX_REFERENCE_AUDIOS = 3;
export const legacySheet = (roster: any[], loads: (fileId: string) => boolean) => {
	const images: { origin?: string; fileId: string; key: number }[] = [];
	const voices: string[] = [];
	const NL = '\n';
	const cast: string[] = [];
	const castNames: string[] = [];
	const settingRefs: string[] = [];
	const wardrobe: string[] = [];
	const unpictured: string[] = [];
	const kindOf = (entry: { kind?: string }) => entry?.kind ?? 'character';
	const ordered = [
		...roster.filter((e) => kindOf(e) === 'character'),
		...roster.filter((e) => kindOf(e) !== 'character' && kindOf(e) !== 'npc'),
		...excludeAttachedNpcs(
			roster.filter((e) => kindOf(e) === 'npc'),
			roster
		)
	];
	ordered.forEach((entry, position) => {
		const fileIds = Array.isArray(entry?.imageFileIds) ? entry.imageFileIds : [];
		const indices: number[] = [];
		for (const fileId of fileIds) {
			if (images.length >= 9) break;
			if (!loads(fileId)) continue;
			images.push({ origin: entry?.name, fileId, key: position });
			indices.push(images.length);
		}
		if (indices.length === 0 && kindOf(entry) === 'npc' && entry?.name?.trim()) {
			if (fileIds.length > 0) unpictured.push(entry.name.trim());
			const description = entry?.description?.trim() || 'No written description provided.';
			cast.push(
				`${entry.name.trim()} — no reference picture and no voice recording. Describe them in full from this text: ${description}`
			);
			castNames.push(entry.name.trim());
			return;
		}
		if (indices.length === 0) return;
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
			let audioLabel = '';
			if (entry?.voiceFileId && voices.length < MAX_REFERENCE_AUDIOS) {
				voices.push(entry.voiceFileId);
				audioLabel = ` Their speaking voice is <Audio ${voices.length}>.`;
			} else {
				audioLabel = ' No voice recording.';
			}
			const outfit = entry?.outfit?.trim();
			const inWardrobe =
				!!outfit && roster.some((e) => e?.kind === 'outfit' && e?.name?.trim() === outfit);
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
	});
	const sections: string[] = [];
	if (cast.length) sections.push('CAST' + NL + cast.join(NL));
	if (settingRefs.length) sections.push('SETTING' + NL + settingRefs.join(NL));
	if (wardrobe.length) sections.push('WARDROBE' + NL + wardrobe.join(NL));
	return {
		images,
		voices,
		castNames: [...new Set(castNames)],
		summary: sections.length ? sections.join(NL + NL) : null,
		unpictured,
		// True when an outfit named on a cast line never got a WARDROBE entry.
		danglingWardrobe: cast.some((line) => line.includes('(see WARDROBE)')) && wardrobe.length === 0
	};
};
