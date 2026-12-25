<script lang="ts">
	import { getContext } from 'svelte';

	const i18n = getContext('i18n');

	// A spoiler covered until clicked. Off when `spoiler` is false, so callers can use
	// it for every item and let the data decide which ones hide.
	export let spoiler = true;
	let revealed = false;
</script>

{#if spoiler && !revealed}
	<!-- Named by its label, so a screen reader does not read the covered text out. -->
	<button
		type="button"
		class="blur-sm hover:blur-[3px] select-none text-left"
		title={$i18n.t('Spoiler: click to reveal')}
		aria-label={$i18n.t('Spoiler: click to reveal')}
		on:click={() => (revealed = true)}><slot /></button
	>
{:else}
	<slot />
{/if}
