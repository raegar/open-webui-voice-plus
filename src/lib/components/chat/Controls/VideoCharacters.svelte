<script lang="ts">
	import { getContext } from 'svelte';
	import { get } from 'svelte/store';
	import { toast } from 'svelte-sonner';

	import {
		attachVideoCharacter,
		detachVideoCharacter,
		getChatVideoCharacters,
		getVideoCharacterLibrary,
		setVideoCharacterOutfit,
		setVideoCharacterState,
		type VideoCharacter
	} from '$lib/apis/videos';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import {
		characterStateVersion,
		pendingChatCharacterIds,
		settings,
		temporaryChatEnabled
	} from '$lib/stores';
	import { updateUserSettings } from '$lib/apis/users';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { createMessagesList } from '$lib/utils';
	import { apiErrorText } from '$lib/utils/apiError';
	import { outfitStateText, syncCharacterState } from '$lib/utils/characterState';

	const i18n: any = getContext('i18n');

	export let chatId: string | null = null;
	// Supplied so a manual refresh can read the conversation it is summarising.
	export let history: any = undefined;
	export let modelId: string | null = null;

	// Ref2VA accepts at most 9 images in total, addressed as <Picture 1>..<Picture N>.
	const MAX_REFERENCE_IMAGES = 9;
	// Standalone ref_audios are capped at 3, far tighter than the image budget.
	const MAX_REFERENCE_AUDIOS = 3;

	let library: VideoCharacter[] = [];
	let attachedIds: string[] = [];
	let loading = false;
	// Why the last load failed, so a failure is not shown as an empty library.
	let loadError = '';
	// One entry per row being attached or detached, so two quick taps do not clear
	// each other's spinner.
	let busyIds = new Set<string>();
	// Starts as undefined, which no chat id equals, so the first load always happens.
	let loadedChatId: string | null | undefined = undefined;
	// Per-chat state of dress, keyed by character id. Held separately from the
	// library entry, whose description is the character's default look.
	let states: Record<string, string> = {};
	// What is typed into a "Currently wearing" box and not yet saved. Kept apart from
	// states so a reload behind the scenes does not wipe half-typed text.
	let stateDrafts: Record<string, string> = {};
	const dropDraft = (characterId: string) => {
		const { [characterId]: _dropped, ...rest } = stateDrafts;
		stateDrafts = rest;
	};
	let savingState: string | null = null;
	// Per-chat outfit worn by each attached character, keyed by character id.
	let outfitIds: Record<string, string> = {};
	let savingOutfit: string | null = null;
	// Starts at the current version: the first load already fetches what it stands for.
	let seenStateVersion = get(characterStateVersion);
	let refreshingStates = false;
	$: autoTrack = ($settings as any)?.autoTrackCharacterState !== false;
	// A temporary chat is never given the profiles or the clothing tracker; characters
	// attached to one are only used as references by scene video.
	$: temporary = !!chatId?.startsWith('local:') || (!chatId && !!$temporaryChatEnabled);
	const isOutfit = (c: VideoCharacter) => (c.kind ?? 'character') === 'outfit';
	// Work mode leaves private characters out of the picker, attached or not.
	$: visibleLibrary = $settings?.hidePrivate ? library.filter((c) => !c.private) : library;
	// Archived entries stay listed only while this chat is using them, so they can
	// still be detached or changed but are not offered anywhere new.
	$: inUse = new Set([...selectedIds, ...Object.values(outfitIds)]);
	$: offered = visibleLibrary.filter((c) => !c.archived || inUse.has(c.id));
	// Outfits are not attached on their own; each character picks one to wear.
	$: attachable = offered.filter((c) => !isOutfit(c));
	$: outfits = offered.filter(isOutfit);
	$: people = attachable.filter((c) => (c.kind ?? 'character') !== 'location');
	$: locations = attachable.filter((c) => c.kind === 'location');

	// A collapsed group still lists what this chat is using, so the scene stays in
	// view while the rest of a long library is tucked away. Remembered per device.
	type GroupKey = 'character' | 'location';
	const GROUPS_KEY = 'owui-character-groups-collapsed';
	let collapsed: Record<GroupKey, boolean> = { character: false, location: false };
	try {
		collapsed = { ...collapsed, ...JSON.parse(localStorage.getItem(GROUPS_KEY) ?? '{}') };
	} catch {
		// Storage unavailable or unreadable: every group starts open.
	}
	const toggleGroup = (key: GroupKey) => {
		collapsed = { ...collapsed, [key]: !collapsed[key] };
		try {
			localStorage.setItem(GROUPS_KEY, JSON.stringify(collapsed));
		} catch {
			// Not remembered, which only costs a tap next time.
		}
	};
	$: groups = [
		{ key: 'character' as GroupKey, label: $i18n.t('Characters'), items: people },
		{ key: 'location' as GroupKey, label: $i18n.t('Locations'), items: locations }
	].filter((group) => group.items.length > 0);

	// Before the first message a chat has no id, so the selection is buffered in a
	// store and flushed by initChatHandler the moment the chat is created.
	$: selectedIds = chatId ? attachedIds : $pendingChatCharacterIds;
	$: attached = library.filter((c) => selectedIds.includes(c.id));
	// An outfit worn by several characters is one set of reference images.
	$: wornOutfits = library.filter(
		(o) => isOutfit(o) && attached.some((c) => outfitIds[c.id] === o.id)
	);
	$: usedVoices = attached.filter((c) => c.voice_file_id).length;
	// Split the image budget so a location or outfit is not mistaken for cast headroom.
	$: usedByPeople = attached
		.filter((c) => (c.kind ?? 'character') === 'character')
		.reduce((s, c) => s + c.image_file_ids.length, 0);
	$: usedImages =
		attached.reduce((sum, c) => sum + c.image_file_ids.length, 0) +
		wornOutfits.reduce((sum, o) => sum + o.image_file_ids.length, 0);
	$: usedByRefs = usedImages - usedByPeople;

	const imageUrl = (fileId: string) => `${WEBUI_API_BASE_URL}/files/${fileId}/content`;

	// Counts the loads started, so an answer that arrives after a newer load began
	// (the chat was switched, or another reload overtook it) is thrown away instead of
	// showing one chat's roster in another.
	let loadSeq = 0;
	// A silent load refreshes the list where it stands. Only a load for a different
	// chat swaps the list for a spinner, since that chat's roster is not known yet.
	const load = async (id: string | null, silent = false) => {
		const seq = ++loadSeq;
		if (!silent) loading = true;
		try {
			const [lib, chatCharacters] = await Promise.all([
				getVideoCharacterLibrary(localStorage.token),
				id ? getChatVideoCharacters(localStorage.token, id) : Promise.resolve([])
			]);
			if (seq !== loadSeq) return;
			library = lib;
			attachedIds = chatCharacters.map((c) => c.id);
			states = Object.fromEntries(chatCharacters.map((c) => [c.id, c.state ?? '']));
			outfitIds = Object.fromEntries(chatCharacters.map((c) => [c.id, c.outfit?.id ?? '']));
			loadError = '';
		} catch (error) {
			if (seq !== loadSeq) return;
			// What was listed before stays on screen.
			loadError = apiErrorText(error, $i18n.t('Could not load characters.'));
			toast.error(loadError);
		} finally {
			// The newest load ends the spinner, whichever kind it was: a silent one may
			// have overtaken the load that started it.
			if (seq === loadSeq) loading = false;
		}
	};

	// Reload when the pane opens against a different chat, and load the library even
	// when there is no chat yet so characters can be picked before the first message.
	$: if (chatId !== loadedChatId) {
		loadedChatId = chatId;
		stateDrafts = {};
		void load(chatId);
	}

	// Characters picked before the first message are attached by the chat just after it
	// is created, which is after the load above has asked for that chat's roster. The
	// buffer emptying is the sign that those attaches are done, so read the roster again;
	// otherwise the picks would read "Add" although the server has them.
	let pendingCount = get(pendingChatCharacterIds).length;
	$: if ($pendingChatCharacterIds.length !== pendingCount) {
		const flushed = pendingCount > 0 && $pendingChatCharacterIds.length === 0;
		pendingCount = $pendingChatCharacterIds.length;
		if (flushed && chatId) void load(chatId, true);
	}

	// An attach, a detach or an automatic update bumps the version; reload quietly so
	// the fields show it without the list flashing or losing its scroll position.
	$: if ($characterStateVersion !== seenStateVersion) {
		seenStateVersion = $characterStateVersion;
		if (chatId) void load(chatId, true);
	}

	// Reads a far wider slice of the conversation than the per-turn pass, which is
	// what picks up changes that pass went past.
	const refreshStates = async () => {
		if (!chatId || !modelId || !history?.currentId) {
			toast.error($i18n.t('Send a message first.'));
			return;
		}
		refreshingStates = true;
		try {
			const messages = createMessagesList(history, history.currentId);
			const result = await syncCharacterState(chatId, modelId, messages, { manual: true });
			const updated = result?.updated ?? [];
			if (updated.length) {
				toast.success(`${$i18n.t('Updated')}: ${updated.join(', ')}`);
			} else {
				toast.info($i18n.t('No clothing changes found in the recent conversation.'));
			}
		} catch (error) {
			toast.error(apiErrorText(error));
		} finally {
			refreshingStates = false;
		}
	};

	const setAutoTrack = async (enabled: boolean) => {
		try {
			settings.set({ ...($settings as any), autoTrackCharacterState: enabled });
			await updateUserSettings(localStorage.token, { ui: $settings });
		} catch (error) {
			toast.error(apiErrorText(error));
		}
	};

	const saveState = async (characterId: string, value: string) => {
		if (!chatId) return;
		if (value === (states[characterId] ?? '')) {
			dropDraft(characterId);
			return;
		}
		savingState = characterId;
		try {
			await setVideoCharacterState(localStorage.token, chatId, characterId, value);
			states = { ...states, [characterId]: value };
			dropDraft(characterId);
		} catch (error) {
			// The draft is kept, so the text stays in the box to be saved again.
			toast.error(apiErrorText(error));
		} finally {
			savingState = null;
		}
	};

	const saveOutfit = async (characterId: string, select: HTMLSelectElement) => {
		const outfitId = select.value;
		// A refused or failed change puts the picker back on what is actually saved.
		const revert = () => (select.value = outfitIds[characterId] ?? '');
		if (!chatId || outfitId === (outfitIds[characterId] ?? '')) return;
		const outfit = library.find((o) => o.id === outfitId);
		// Images are counted once per outfit, so dressing a second character in an
		// outfit already worn here costs nothing.
		const alreadyWorn = wornOutfits.some((o) => o.id === outfitId);
		if (
			outfit &&
			!alreadyWorn &&
			usedImages + outfit.image_file_ids.length > MAX_REFERENCE_IMAGES
		) {
			toast.error($i18n.t('Reference video supports up to 9 images. Detach someone else first.'));
			revert();
			return;
		}
		savingOutfit = characterId;
		try {
			await setVideoCharacterOutfit(localStorage.token, chatId, characterId, outfitId);
			outfitIds = { ...outfitIds, [characterId]: outfitId };
			// A new outfit is a fresh start, written out in full: the chat model follows
			// "Currently wearing" far more reliably than the outfit reference alone, and a
			// note left from the old clothes would otherwise override the new ones.
			// Back to their own clothes clears it so their description shows through.
			const next = outfit ? outfitStateText(outfit) : '';
			if (next !== (states[characterId] ?? '')) {
				// The outfit is already saved, so a failure here must not revert the picker.
				await setVideoCharacterState(localStorage.token, chatId, characterId, next)
					.then(() => {
						states = { ...states, [characterId]: next };
						// Whatever was half-typed described the old clothes; show the new text.
						dropDraft(characterId);
					})
					.catch((error) => toast.error(apiErrorText(error)));
			} else {
				dropDraft(characterId);
			}
		} catch (error) {
			toast.error(apiErrorText(error));
			revert();
		} finally {
			savingOutfit = null;
		}
	};

	const toggle = async (character: VideoCharacter) => {
		const isAttached = selectedIds.includes(character.id);

		// Refuse an attach that would exceed what Ref2VA can accept.
		if (!isAttached && usedImages + character.image_file_ids.length > MAX_REFERENCE_IMAGES) {
			toast.error($i18n.t('Reference video supports up to 9 images. Detach someone else first.'));
			return;
		}
		if (!isAttached && character.voice_file_id && usedVoices >= MAX_REFERENCE_AUDIOS) {
			toast.error(
				$i18n.t('Only 3 voiced characters fit in one scene. Detach a voiced character first.')
			);
			return;
		}

		// No chat yet: buffer the choice instead of calling an API with no chat id.
		if (!chatId) {
			pendingChatCharacterIds.update((ids) =>
				isAttached ? ids.filter((id) => id !== character.id) : [...ids, character.id]
			);
			return;
		}

		busyIds = new Set(busyIds).add(character.id);
		try {
			if (isAttached) {
				await detachVideoCharacter(localStorage.token, chatId, character.id);
				attachedIds = attachedIds.filter((id) => id !== character.id);
				dropDraft(character.id);
			} else {
				await attachVideoCharacter(localStorage.token, chatId, character.id);
				attachedIds = [...attachedIds, character.id];
			}
			// The reload this starts is what clears a detached character's state and outfit
			// from the pane, so it is kept; it is silent.
			characterStateVersion.update((version) => version + 1);
		} catch (error) {
			toast.error(apiErrorText(error));
		} finally {
			const rest = new Set(busyIds);
			rest.delete(character.id);
			busyIds = rest;
		}
	};
</script>

<div class="mt-1.5 flex flex-col gap-2">
	<div class="text-xs text-gray-500">
		{$i18n.t(
			'Attached profiles reinforce the AI personality on every reply and guide reference video scenes.'
		)}
	</div>
	{#if temporary}
		<div class="text-[11px] text-gray-500">
			{$i18n.t(
				'In a temporary chat, profiles guide reference video but are not applied to replies.'
			)}
		</div>
	{:else if !chatId && $pendingChatCharacterIds.length > 0}
		<div class="text-[11px] text-gray-500">
			{$i18n.t('Applied as soon as you send the first message.')}
		</div>
	{/if}

	{#if loading}
		<div class="flex justify-center py-3"><Spinner className="size-4" /></div>
	{:else if loadError && library.length === 0}
		<div class="text-xs text-gray-500">
			{$i18n.t('Could not load characters.')}
			<button type="button" class="font-medium underline" on:click={() => load(chatId)}
				>{$i18n.t('Retry')}</button
			>
		</div>
	{:else if library.length === 0}
		<div class="text-xs text-gray-500">
			{$i18n.t('No characters yet.')}
			<a href="/characters" class="font-medium underline">{$i18n.t('Create one')}</a>
		</div>
	{:else}
		{#each groups as group (group.key)}
			{@const inScene = group.items.filter((c) => selectedIds.includes(c.id)).length}
			<button
				class="mt-1 flex items-center justify-between text-left text-[11px] font-medium text-gray-500 first:mt-0"
				on:click={() => toggleGroup(group.key)}
			>
				<span>{group.label} · {inScene}/{group.items.length}</span>
				<span>
					{collapsed[group.key]
						? $i18n.t('Show all')
						: inScene > 0
							? $i18n.t('Show attached only')
							: $i18n.t('Hide')}
				</span>
			</button>
			{#each collapsed[group.key] ? group.items.filter( (c) => selectedIds.includes(c.id) ) : group.items as character (character.id)}
				{@const isAttached = selectedIds.includes(character.id)}
				<button
					type="button"
					class="flex items-center gap-2 rounded-lg border p-1.5 text-left transition {isAttached
						? 'border-gray-300 bg-gray-50 dark:border-gray-600 dark:bg-gray-850'
						: 'border-gray-100 dark:border-gray-850'}"
					aria-pressed={isAttached}
					disabled={busyIds.has(character.id)}
					on:click={() => toggle(character)}
				>
					{#if character.image_file_ids.length > 0}
						<img
							src={imageUrl(character.image_file_ids[0])}
							alt={character.name}
							class="size-8 shrink-0 rounded-md object-cover"
						/>
					{:else}
						<div class="size-8 shrink-0 rounded-md bg-gray-100 dark:bg-gray-900"></div>
					{/if}
					<div class="min-w-0 flex-1">
						<div class="truncate text-xs font-medium">{character.name}</div>
						<div class="truncate text-[11px] text-gray-500">
							{#if character.image_file_ids.length === 0}
								{$i18n.t('No reference images')}
							{:else}
								{character.image_file_ids.length}
								{$i18n.t('images')}{character.voice_file_id ? ` · ${$i18n.t('voice')}` : ''}
							{/if}
						</div>
					</div>
					{#if busyIds.has(character.id)}
						<Spinner className="size-3" />
					{:else}
						<span class="shrink-0 text-xs text-gray-500">
							{isAttached ? (chatId ? $i18n.t('Attached') : $i18n.t('Pending')) : $i18n.t('Add')}
						</span>
					{/if}
				</button>
				{#if isAttached && (character.kind ?? 'character') === 'character' && chatId && outfits.length > 0}
					<select
						class="-mt-1 w-full rounded-none border border-t-0 border-gray-100 bg-transparent px-1.5 py-1 text-[11px] outline-none focus:border-gray-400 dark:border-gray-850"
						value={outfitIds[character.id] ?? ''}
						disabled={savingOutfit === character.id}
						on:change={(e) => saveOutfit(character.id, e.currentTarget)}
					>
						<option value="">{$i18n.t('Own clothes (from their description)')}</option>
						{#each outfits as outfit (outfit.id)}
							<option value={outfit.id}>{$i18n.t('Wearing')}: {outfit.name}</option>
						{/each}
					</select>
				{/if}
				<!-- Only once the chat exists: text typed before that had nowhere to be saved. -->
				{#if isAttached && (character.kind ?? 'character') === 'character' && chatId}
					<!-- Several lines tall: a chosen outfit is written out here in full. -->
					<textarea
						class="-mt-1 w-full resize-y rounded-b-lg border border-t-0 border-gray-100 bg-transparent px-2 py-1 text-[11px] outline-none focus:border-gray-400 dark:border-gray-850"
						rows={states[character.id] ? 3 : 1}
						placeholder={$i18n.t('Currently wearing… (kept for this chat)')}
						value={stateDrafts[character.id] ?? states[character.id] ?? ''}
						disabled={savingState === character.id}
						on:input={(e) =>
							(stateDrafts = { ...stateDrafts, [character.id]: e.currentTarget.value })}
						on:blur={(e) => saveState(character.id, e.currentTarget.value)}
					></textarea>
				{/if}
			{/each}
		{/each}

		<div class="flex items-center justify-between text-[11px] text-gray-500">
			<span
				>{usedImages}/{MAX_REFERENCE_IMAGES}
				{$i18n.t('images')}{usedByRefs > 0 ? ` (${usedByPeople} cast, ${usedByRefs} scene)` : ''}
				· {usedVoices}/{MAX_REFERENCE_AUDIOS}
				{$i18n.t('voices')}</span
			>
			<a href="/characters" class="underline">{$i18n.t('Manage')}</a>
		</div>
		<label class="flex items-center gap-1.5 text-[11px] text-gray-500">
			<input
				type="checkbox"
				class="size-3 accent-gray-700"
				checked={autoTrack}
				on:change={(e) => setAutoTrack(e.currentTarget.checked)}
			/>
			{$i18n.t('Track what they are wearing automatically')}
		</label>
		<button
			class="w-full rounded-lg border border-gray-200 px-2 py-1.5 text-[11px] font-medium hover:bg-gray-50 disabled:opacity-40 dark:border-gray-700 dark:hover:bg-gray-850"
			disabled={refreshingStates || !chatId || temporary}
			on:click={refreshStates}
		>
			{refreshingStates
				? $i18n.t('Checking the conversation…')
				: $i18n.t('Update outfits from conversation')}
		</button>
	{/if}
</div>
