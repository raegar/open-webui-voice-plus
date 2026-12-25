export type WorkflowMode = 'text' | 'first' | 'first-last' | 'reference';

/**
 * The studio mode a stored clip was made in. A finished job reports 'image' or
 * 'first-last'. A history item may only report the submitted 'text' or 'reference',
 * with the frames it used as separate flags, so both are read.
 */
/**
 * The cast sheet and voice recordings that apply in a mode. Only reference mode
 * sends pictures and audio, so in any other mode a sheet telling the drafting model
 * to cite <Picture N> and <Audio N> tags would describe things that are not sent.
 */
export const sceneReferencesInUse = (
	mode: WorkflowMode,
	sheet: string | null,
	voices: string[]
): { sheet: string | null; voices: string[] } =>
	mode === 'reference' ? { sheet, voices } : { sheet: null, voices: [] };

export const workflowModeOfVideo = (video: {
	mode?: string;
	has_first_frame?: boolean;
	has_last_frame?: boolean;
	reference_image_count?: number;
}): WorkflowMode => {
	if (video.mode === 'reference' || (video.reference_image_count ?? 0) > 0) return 'reference';
	if (video.mode === 'first-last' || video.has_last_frame) return 'first-last';
	if (video.mode === 'image' || video.has_first_frame) return 'first';
	return 'text';
};
