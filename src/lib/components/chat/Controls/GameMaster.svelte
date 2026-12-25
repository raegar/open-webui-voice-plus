<script lang="ts">
	import { getContext, onDestroy } from 'svelte';
	import { get } from 'svelte/store';
	import { toast } from 'svelte-sonner';

	import {
		consultGameMaster,
		getGameMaster,
		rerollGameMaster,
		updateGameMaster,
		type GameMasterConfig,
		type GameMasterIntensity,
		type GameMasterStatus
	} from '$lib/apis/gamemaster';
	import {
		getChatVideoCharacters,
		getVideoCharacterLibrary,
		type VideoCharacter
	} from '$lib/apis/videos';
	import {
		characterStateVersion,
		config,
		gameMasterTranscript,
		gameMasterPlanOpen,
		gameMasterVersion,
		gameMasterStartRequest,
		gameMasterStarting,
		models,
		pendingChatCharacterIds,
		pendingGameMaster,
		user
	} from '$lib/stores';
	import { apiErrorText } from '$lib/utils/apiError';
	import {
		GM_AGENDA_MAX,
		createStatusGate,
		isDrawing,
		milestoneProgress
	} from '$lib/utils/gameMaster';
	import GameMasterCast from './GameMasterCast.svelte';
	import GameMasterTalk from './GameMasterTalk.svelte';

	const i18n = getContext('i18n');

	export let chatId: string | null = null;

	const POLL_MS = 3000;

	let status: GameMasterStatus | null = null;
	// Answers come back out of order (polls, saves, a change of chat); the gate says
	// which of them may be shown.
	const gate = createStatusGate();
	// Why the status could not be read, for the line that offers to try again.
	let loadError = '';
	let characters: VideoCharacter[] = [];
	let loadedChatId: string | null | undefined = undefined;
	// Passes made before this panel opened are in the first load already.
	let seenVersion = get(gameMasterVersion);
	let seenCharacterVersion = 0;
	let saving = false;
	let consulting = false;
	let rerolling = false;
	let agenda = '';
	// Polling must not overwrite what is being typed, nor an agenda that is still unsaved.
	let editingAgenda = false;
	let agendaFocused = false;
	// The agenda in the box could not be saved; the box says so until it is.
	let agendaUnsaved = false;
	// Bumped when a save fails, to redraw the switches from what is really saved. The
	// browser goes on showing the player's choice, and the saved value never changed,
	// so nothing else would write it back.
	let formKey = 0;
	let pollTimer: ReturnType<typeof setTimeout> | null = null;

	// Spoilers stay covered until clicked, and cover again when a new pass lands.
	let revealedNoteFor = '';
	let revealedReasoningFor = '';

	$: hasChat = !!chatId && !chatId.startsWith('local:');
	$: pending = $pendingGameMaster;
	$: enabled = hasChat ? !!status?.enabled : !!pending?.enabled;
	$: intensity = (hasChat ? status?.config?.intensity : pending?.intensity) ?? 'firm';
	$: playerId =
		(hasChat ? status?.config?.player_character_id : pending?.player_character_id) ?? '';
	$: cadence = (hasChat ? status?.config?.cadence : pending?.cadence) ?? 1;
	$: autoPortraits = (hasChat ? status?.config?.auto_portraits : pending?.auto_portraits) ?? true;
	$: gmModel = (hasChat ? status?.config?.model : pending?.model) ?? '';
	// Workspace models are left out: the GM would strip one to its base model anyway.
	$: gmModels = ($models ?? []).filter(
		(m) =>
			!m?.info?.base_model_id &&
			!(m?.info?.meta?.hidden ?? false) &&
			(m as { pipeline?: { type?: string } })?.pipeline?.type !== 'filter'
	);
	$: current = status?.current ?? null;
	// Portraits run on the video pipeline, so they follow its switch and permission.
	$: canDraw =
		!!$config?.features?.enable_video_generation &&
		($user?.role === 'admin' || !!$user?.permissions?.features?.image_generation);
	$: drawing = isDrawing(status?.portraits);
	$: people = characters.filter((c) => (c.kind ?? 'character') === 'character');

	const loadCharacters = async () => {
		const forChat = chatId;
		try {
			let loaded: VideoCharacter[];
			if (hasChat && chatId) {
				loaded = await getChatVideoCharacters(localStorage.token, chatId);
			} else {
				const library = await getVideoCharacterLibrary(localStorage.token);
				loaded = library.filter((c) => $pendingChatCharacterIds.includes(c.id));
			}
			// An answer for a chat the panel has left is not this chat's cast.
			if (forChat === chatId) characters = loaded;
		} catch (error) {
			console.error(error);
		}
	};

	const schedulePoll = () => {
		if (pollTimer) clearTimeout(pollTimer);
		pollTimer = null;
		if (status?.running || isDrawing(status?.portraits)) {
			pollTimer = setTimeout(() => void refresh(), POLL_MS);
		}
	};

	// Chat keeps its own list of this chat's passes, for the "GM" markers on replies and
	// for /gm, and reloads it when the shared version changes. Only the pass after a reply
	// announces itself there. This is what that list was last known to agree with.
	let indexSignature = '';
	let indexSignatureFor: string | null = null;

	/** Every status that arrives for the chat on screen goes through here. */
	const adopt = (next: GameMasterStatus, forChat: string) => {
		status = next;
		const signature = `${next.enabled}:${next.entries}`;
		if (indexSignatureFor === forChat && signature !== indexSignature) {
			// The GM was switched on or off, or a pass landed unannounced (a consult, a
			// reroll, the plan after table talk). Bump the version so Chat reloads its
			// list, and count the bump as seen here so this panel does not load twice.
			gameMasterVersion.update((n) => {
				seenVersion = n + 1;
				return n + 1;
			});
		}
		indexSignature = signature;
		indexSignatureFor = forChat;
	};

	const refresh = async () => {
		if (!hasChat || !chatId) {
			status = null;
			return;
		}
		const forChat = chatId;
		const token = gate.read();
		try {
			const next = await getGameMaster(localStorage.token, forChat);
			if (gate.finish(token)) {
				adopt(next, forChat);
				loadError = '';
				if (!editingAgenda) agenda = next.config?.agenda ?? '';
			}
		} catch (error) {
			console.error(error);
			if (gate.finish(token)) loadError = apiErrorText(error);
		}
		// Also after an answer that was not used: the run of polls must not end on it.
		if (forChat === chatId) schedulePoll();
	};

	$: if (chatId !== loadedChatId) {
		loadedChatId = chatId;
		// Nothing of the last chat may be shown, or acted on, under this one.
		gate.reset(chatId ?? null);
		status = null;
		characters = [];
		loadError = '';
		// An agenda left unsaved in the last chat does not belong in this one.
		editingAgenda = false;
		agendaUnsaved = false;
		agenda = pending?.agenda ?? '';
		void refresh();
		void loadCharacters();
	}

	// Before a chat exists the pending settings are the only truth, so the box follows
	// them unless it is being typed in. "New Chat" clears them without a change of chat,
	// and the old agenda would otherwise stay on show without being used.
	$: if (!hasChat && !editingAgenda && agenda !== (pending?.agenda ?? '')) {
		agenda = pending?.agenda ?? '';
	}

	$: if ($gameMasterVersion !== seenVersion) {
		seenVersion = $gameMasterVersion;
		void refresh();
	}

	// Settings chosen before the first message are saved just after the chat is created,
	// and are cleared from the pending store once they are. Whatever was read when the
	// chat appeared is from before that and says the GM is off, here and in Chat's list
	// of passes, so both read again.
	let hadPending = false;
	$: {
		const has = !!pending;
		if (hadPending && !has && hasChat) gameMasterVersion.update((n) => n + 1);
		hadPending = has;
	}

	$: if ($characterStateVersion !== seenCharacterVersion) {
		seenCharacterVersion = $characterStateVersion;
		void loadCharacters();
	}

	onDestroy(() => {
		if (pollTimer) clearTimeout(pollTimer);
	});

	/** Saves settings. False when they could not be saved. */
	const change = async (
		changes: Partial<GameMasterConfig> & { enabled?: boolean }
	): Promise<boolean> => {
		if (!hasChat || !chatId) {
			// Before the first message there is no chat to save to; initChatHandler
			// applies this the moment the chat is created.
			pendingGameMaster.set({
				enabled: pending?.enabled ?? false,
				intensity: pending?.intensity ?? 'firm',
				agenda: pending?.agenda ?? '',
				player_character_id: pending?.player_character_id ?? '',
				cadence: pending?.cadence ?? 1,
				auto_portraits: pending?.auto_portraits ?? true,
				model: pending?.model ?? '',
				...changes
			});
			return true;
		}
		const forChat = chatId;
		const token = gate.write();
		saving = true;
		try {
			const next = await updateGameMaster(localStorage.token, forChat, changes);
			if (gate.finish(token)) {
				adopt(next, forChat);
				schedulePoll();
			}
			return true;
		} catch (error) {
			toast.error(apiErrorText(error));
			if (gate.finish(token)) {
				await refresh();
				formKey += 1;
			}
			return false;
		} finally {
			saving = false;
		}
	};

	const saveAgenda = async () => {
		const forChat = chatId;
		const saved = hasChat ? (status?.config?.agenda ?? '') : (pending?.agenda ?? '');
		if (agenda === saved) {
			editingAgenda = false;
			agendaUnsaved = false;
			return;
		}
		// From here the box stays "being edited" until its text is saved, so that a
		// refresh cannot replace what was typed with the old agenda.
		if (agenda.length > GM_AGENDA_MAX) {
			agendaUnsaved = true;
			toast.error(
				$i18n.t(
					'The agenda is {{length}} characters and the limit is {{max}}. Shorten it to save it.',
					{ length: agenda.length.toLocaleString(), max: GM_AGENDA_MAX.toLocaleString() }
				)
			);
			return;
		}
		const wasSaved = await change({ agenda });
		// The panel moved to another chat meanwhile: its box is not this agenda's.
		if (forChat !== chatId) return;
		if (wasSaved) {
			agendaUnsaved = false;
			// Back in the box already: the next blur saves what is typed now.
			if (!agendaFocused) editingAgenda = false;
		} else {
			agendaUnsaved = true;
		}
	};

	const consult = async () => {
		if (!chatId) return;
		const forChat = chatId;
		const token = gate.write();
		consulting = true;
		try {
			const next = await consultGameMaster(localStorage.token, forChat);
			if (gate.finish(token)) adopt(next, forChat);
		} catch (error) {
			gate.finish(token);
			toast.error(apiErrorText(error));
		} finally {
			consulting = false;
			if (forChat === chatId) schedulePoll();
		}
	};

	const reroll = async () => {
		if (!chatId) return;
		const forChat = chatId;
		const token = gate.write();
		rerolling = true;
		try {
			const next = await rerollGameMaster(localStorage.token, forChat);
			if (gate.finish(token)) adopt(next, forChat);
		} catch (error) {
			gate.finish(token);
			toast.error(apiErrorText(error));
		} finally {
			rerolling = false;
			if (forChat === chatId) schedulePoll();
		}
	};

	// From the table talk and the cast, which make their own requests and say which
	// chat they made them for: an answer can take long enough for the chat to change.
	const setStatus = (next: GameMasterStatus, forChat: string) => {
		if (forChat !== chatId) return;
		// A change like any other: a poll in flight may be from before it.
		gate.finish(gate.write());
		adopt(next, forChat);
		schedulePoll();
	};

	const ago = (ms: number) => {
		const seconds = Math.max(0, Math.round((Date.now() - ms) / 1000));
		if (seconds < 60) return $i18n.t('just now');
		const minutes = Math.round(seconds / 60);
		if (minutes < 60) return $i18n.t('{{minutes}} min ago', { minutes });
		const hours = Math.round(minutes / 60);
		if (hours < 48) return $i18n.t('{{hours}} h ago', { hours });
		return new Date(ms).toLocaleDateString();
	};
</script>

<div class="flex flex-col gap-2 text-xs">
	{#if hasChat && loadError}
		<div class="text-red-600 dark:text-red-400">
			{$i18n.t('Could not load the Game Master for this chat.')}
			({loadError})
			<button class="underline" on:click={() => refresh()}>{$i18n.t('Retry')}</button>
		</div>
	{/if}
	{#key formKey}
		<label class="flex items-center gap-2 py-0.5">
			<input
				type="checkbox"
				class="size-3.5 accent-gray-700"
				checked={enabled}
				disabled={saving || (hasChat && (!status || !!loadError))}
				on:change={(e) => change({ enabled: e.currentTarget.checked })}
			/>
			<span>{$i18n.t('Game Master')}</span>
			{#if enabled && status?.running}
				<span class="ml-auto text-gray-500 animate-pulse">{$i18n.t('Planning…')}</span>
			{/if}
		</label>
	{/key}
	<div class="text-gray-500">
		{$i18n.t(
			'A hidden game master plans the story, runs NPCs and briefs the characters after each reply, so they hold to their own goals.'
		)}
	</div>

	{#if enabled}
		{#key formKey}
			<label class="flex items-center gap-2">
				<span class="w-24 shrink-0 text-gray-500">{$i18n.t('Intensity')}</span>
				<select
					class="flex-1 bg-transparent outline-hidden py-0.5"
					value={intensity}
					on:change={(e) => change({ intensity: e.currentTarget.value as GameMasterIntensity })}
				>
					<option value="light">{$i18n.t('Light: consistent characters')}</option>
					<option value="firm">{$i18n.t('Firm: characters hold their ground')}</option>
					<option value="ruthless">{$i18n.t('Ruthless: the world pushes back')}</option>
				</select>
			</label>

			<label class="flex items-center gap-2">
				<span class="w-24 shrink-0 text-gray-500">{$i18n.t('Played by me')}</span>
				<select
					class="flex-1 bg-transparent outline-hidden py-0.5"
					value={playerId}
					on:focus={loadCharacters}
					on:change={(e) => change({ player_character_id: e.currentTarget.value })}
				>
					<option value="">{$i18n.t('Nobody marked (the GM infers it)')}</option>
					{#each people as character (character.id)}
						<option value={character.id}>{character.name}</option>
					{/each}
				</select>
			</label>

			<label class="flex items-center gap-2">
				<span class="w-24 shrink-0 text-gray-500">{$i18n.t('Plans after')}</span>
				<select
					class="flex-1 bg-transparent outline-hidden py-0.5"
					value={String(cadence)}
					on:change={(e) =>
						change({ cadence: Number(e.currentTarget.value) as GameMasterConfig['cadence'] })}
				>
					<option value="1">{$i18n.t('Every reply')}</option>
					<option value="2">{$i18n.t('Every 2nd reply (cheaper)')}</option>
					<option value="3">{$i18n.t('Every 3rd reply (cheapest)')}</option>
				</select>
			</label>

			<label class="flex items-center gap-2">
				<span class="w-24 shrink-0 text-gray-500">{$i18n.t('GM model')}</span>
				<select
					class="flex-1 min-w-0 bg-transparent outline-hidden py-0.5"
					value={gmModel}
					on:change={(e) => change({ model: e.currentTarget.value })}
				>
					<option value="">{$i18n.t('Same as the chat (default)')}</option>
					{#if gmModel && !gmModels.some((m) => m.id === gmModel)}
						<option value={gmModel}
							>{gmModel} ({$i18n.t('unavailable, using the chat model')})</option
						>
					{/if}
					{#each gmModels as model (model.id)}
						<option value={model.id}>{model.name ?? model.id}</option>
					{/each}
				</select>
			</label>

			{#if canDraw}
				<label class="flex items-center gap-2">
					<input
						type="checkbox"
						class="size-3.5 accent-gray-700"
						checked={autoPortraits}
						on:change={(e) => change({ auto_portraits: e.currentTarget.checked })}
					/>
					<span>{$i18n.t('Draw a portrait of each NPC when they first appear')}</span>
				</label>
			{/if}
		{/key}

		<div>
			<div class="text-gray-500 mb-0.5">{$i18n.t('Agenda for the GM')}</div>
			<textarea
				bind:value={agenda}
				on:focus={() => {
					agendaFocused = true;
					editingAgenda = true;
				}}
				on:blur={() => {
					agendaFocused = false;
					void saveAgenda();
				}}
				class="w-full outline-hidden resize-vertical py-1 bg-transparent"
				rows="3"
				aria-label={$i18n.t('Agenda for the GM')}
				placeholder={$i18n.t('e.g. A slow-burn betrayal. Sam should never fully trust Alex.')}
			></textarea>
			{#if agenda.length > GM_AGENDA_MAX - 500}
				<div
					class="text-right {agenda.length > GM_AGENDA_MAX
						? 'text-red-600 dark:text-red-400'
						: 'text-gray-500'}"
				>
					{agenda.length.toLocaleString()} / {GM_AGENDA_MAX.toLocaleString()}
				</div>
			{/if}
			{#if agendaUnsaved}
				<div class="text-red-600 dark:text-red-400">
					{$i18n.t('This agenda is not saved yet.')}
				</div>
			{/if}
		</div>

		{#if hasChat}
			<div class="flex items-center gap-2 text-gray-500">
				{#if status?.running}
					<span>{$i18n.t('The GM is planning the next reply…')}</span>
				{:else if current}
					<span>
						{$i18n.t('Direction ready')} · {ago(current.created_at)}
						{#if current.tokens}· {current.tokens.toLocaleString()} {$i18n.t('tokens')}{/if}
						{#if current.duration_ms}· {(current.duration_ms / 1000).toFixed(1)}s{/if}
					</span>
				{:else}
					<span>{$i18n.t('No direction yet. It is written after the next reply.')}</span>
				{/if}
			</div>
			<div class="flex flex-wrap gap-1.5">
				<button
					class="px-2 py-0.5 rounded-lg bg-gray-100 dark:bg-gray-850 hover:bg-gray-200 dark:hover:bg-gray-800 disabled:opacity-50"
					title={$i18n.t('Have the GM look again at the story as it stands')}
					disabled={consulting || status?.running}
					on:click={consult}
				>
					{$i18n.t('Consult now')}
				</button>
				<button
					class="px-2 py-0.5 rounded-lg bg-gray-100 dark:bg-gray-850 hover:bg-gray-200 dark:hover:bg-gray-800 disabled:opacity-50"
					title={$i18n.t('Throw away the current direction and plan this moment again')}
					disabled={rerolling ||
						status?.running ||
						!current ||
						current.kind === 'table_talk' ||
						current.kind === 'talk_plan'}
					on:click={reroll}
				>
					{$i18n.t('Reroll direction')}
				</button>
				<button
					class="px-2 py-0.5 rounded-lg bg-gray-100 dark:bg-gray-850 hover:bg-gray-200 dark:hover:bg-gray-800 disabled:opacity-50"
					disabled={!status?.entries}
					on:click={() => gameMasterTranscript.set({})}
				>
					{$i18n.t('Transcript')}
				</button>
				<button
					class="px-2 py-0.5 rounded-lg bg-gray-100 dark:bg-gray-850 hover:bg-gray-200 dark:hover:bg-gray-800 disabled:opacity-50"
					title={$i18n.t("The GM's whole current plan, covered until you reveal it")}
					disabled={!current?.state}
					on:click={() => gameMasterPlanOpen.set(true)}
				>
					{$i18n.t('Plan')}
				</button>
			</div>
			{#if current?.state}
				{@const progress = milestoneProgress(current.state.arc)}
				{#if progress}
					<div class="text-gray-500">
						{$i18n.t('Story arc')}: {$i18n.t('milestone')}
						{progress.current}
						{$i18n.t('of')}
						{progress.total}
					</div>
				{:else}
					<div class="flex items-center gap-2 text-gray-500">
						<span>{$i18n.t('No story arc yet.')}</span>
						<button
							class="underline hover:text-gray-800 dark:hover:text-gray-200 disabled:opacity-50"
							disabled={status?.running}
							on:click={() => gameMasterPlanOpen.set(true)}>{$i18n.t('Plan one…')}</button
						>
					</div>
				{/if}
			{/if}

			{#if status?.last_error}
				<div class="text-red-600 dark:text-red-400">
					{$i18n.t('Last GM pass failed')} ({ago(status.last_error.created_at)}): {status.last_error
						.error}
				</div>
			{/if}

			{#if current}
				<div>
					<div class="text-gray-500 mb-0.5">{$i18n.t('Next direction')}</div>
					{#if revealedNoteFor === current.id}
						<button
							class="w-full text-left whitespace-pre-wrap rounded-lg bg-gray-50 dark:bg-gray-850 p-2"
							on:click={() => (revealedNoteFor = '')}
						>
							{current.note || $i18n.t('(no note this turn: hold your ground)')}
						</button>
					{:else}
						<button
							class="w-full rounded-lg bg-gray-50 dark:bg-gray-850 p-2 text-gray-500 hover:text-gray-800 dark:hover:text-gray-200"
							on:click={() => (revealedNoteFor = current?.id ?? '')}
						>
							{$i18n.t('Hidden: contains spoilers. Click to reveal.')}
						</button>
					{/if}
				</div>

				<div>
					<div class="text-gray-500 mb-0.5">{$i18n.t("The GM's thinking")}</div>
					{#if revealedReasoningFor === current.id}
						<div class="rounded-lg bg-gray-50 dark:bg-gray-850 p-2 flex flex-col gap-1.5">
							{#if current.observations?.length}
								<ul class="list-disc pl-4">
									{#each current.observations as observation}
										<li>{observation}</li>
									{/each}
								</ul>
							{/if}
							<div class="whitespace-pre-wrap">{current.reasoning}</div>
							{#if current.model_reasoning}
								<details>
									<summary class="cursor-pointer text-gray-500"
										>{$i18n.t("Model's own reasoning")}</summary
									>
									<div class="whitespace-pre-wrap text-gray-500 mt-1">
										{current.model_reasoning}
									</div>
								</details>
							{/if}
							<button
								class="self-start text-gray-500 hover:text-gray-800 dark:hover:text-gray-200"
								on:click={() => (revealedReasoningFor = '')}>{$i18n.t('Hide')}</button
							>
						</div>
					{:else}
						<button
							class="w-full rounded-lg bg-gray-50 dark:bg-gray-850 p-2 text-gray-500 hover:text-gray-800 dark:hover:text-gray-200"
							on:click={() => (revealedReasoningFor = current?.id ?? '')}
						>
							{$i18n.t('Hidden: contains spoilers. Click to reveal.')}
						</button>
					{/if}
				</div>
			{/if}

			<hr class="border-gray-50 dark:border-gray-700/10" />
			<div class="font-medium">{$i18n.t('Table talk')}</div>
			{#if chatId}
				<!-- Keyed, so a draft or a wait for an answer does not follow to another chat. -->
				{#key chatId}
					<GameMasterTalk {chatId} talk={status?.talk ?? []} onStatus={setStatus} />
				{/key}
			{/if}

			<hr class="border-gray-50 dark:border-gray-700/10" />
			<div class="font-medium">
				{$i18n.t('Cast')}
				{#if drawing}<span class="font-normal text-gray-500 animate-pulse">
						· {$i18n.t('drawing portraits…')}</span
					>{/if}
			</div>
			{#if chatId}
				{#key chatId}
					<GameMasterCast
						{chatId}
						state={current?.state ?? null}
						portraits={status?.portraits ?? []}
						{characters}
						{canDraw}
						onStatus={setStatus}
					/>
				{/key}
			{/if}
		{:else}
			<button
				class="w-full rounded-lg bg-gray-900 px-3 py-2 text-sm font-medium text-white hover:bg-gray-800 disabled:opacity-60 dark:bg-white dark:text-gray-900 dark:hover:bg-gray-100"
				disabled={$gameMasterStarting}
				on:click={() => gameMasterStartRequest.update((n) => n + 1)}
			>
				{$gameMasterStarting ? $i18n.t('The GM is setting the scene…') : $i18n.t('Start the story')}
			</button>
			<div class="text-gray-500">
				{$i18n.t(
					'The GM plans the story, writes the opening scene and starts it, so the first reply follows its direction. Attach your characters and mark yours first. Or type your own first message instead.'
				)}
			</div>
		{/if}
	{/if}
</div>
