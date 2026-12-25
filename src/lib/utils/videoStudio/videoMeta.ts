export type WorkflowMode = 'text' | 'first' | 'first-last' | 'reference';

/**
 * The studio mode a stored clip was made in. A finished job reports 'image' or
 * 'first-last'. A history item may only report the submitted 'text' or 'reference',
 * with the frames it used as separate flags, so both are read.
 */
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
