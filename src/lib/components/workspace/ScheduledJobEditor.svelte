<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { hiddenChatIds, models } from '$lib/stores';
	import { getChatList } from '$lib/apis/chats';
	import type { ScheduledJobForm } from '$lib/apis/scheduled-jobs';
	import {
		DAY_NAMES,
		TITLE_MAX,
		checkJobForm,
		formatTime,
		parseSchedule,
		type ScheduleType
	} from '$lib/utils/jobSchedule';

	const i18n = getContext('i18n');

	export let job: (ScheduledJobForm & { id?: string }) | null = null;
	export let onSave: (data: ScheduledJobForm) => Promise<void>;
	export let onCancel: () => void;

	// The fields are filled from the job at once, not after the chat list has arrived: the
	// form used to stay blank while that loaded, and for good when it failed.
	const stored = parseSchedule(job ? job.schedule : 'daily');

	let title = job?.title ?? '';
	let chat_id = job?.chat_id ?? '';
	// A new job starts on the first available model.
	let model_id = job?.model_id ?? $models?.[0]?.id ?? '';
	let prompt = job?.prompt ?? '';
	let scheduleType: ScheduleType = stored.type;
	let customDays: boolean[] = stored.days; // Mon=0..Sun=6
	let time = job ? formatTime(job.hour, job.minute) : '06:00';
	let enabled = job?.enabled ?? true;

	let allChats: { id: string; title: string }[] = [];
	let chatsState: 'loading' | 'ready' | 'failed' = 'loading';
	let chatQuery = '';
	let saving = false;

	// Work mode leaves private chats out, also when it is switched on while the form is open.
	$: chats = allChats.filter((chat) => !$hiddenChatIds.has(chat.id));

	$: filteredChats = chatQuery
		? chats.filter((c) => (c.title ?? '').toLowerCase().includes(chatQuery.toLowerCase()))
		: chats;

	$: selectedChatTitle = chats.find((c) => c.id === chat_id)?.title ?? '';

	// The job's chat is private (and hidden by work mode), archived or deleted. Its title is
	// deliberately not looked up.
	$: chatNotListed =
		chatsState === 'ready' && chat_id !== '' && !chats.some((c) => c.id === chat_id);

	// The server checks every save again; this only says early what it would refuse.
	$: check = checkJobForm(
		{ title, chat_id, model_id, prompt, scheduleType, days: customDays, time, enabled },
		(key, options) => $i18n.t(key, options)
	);

	async function loadChats() {
		chatsState = 'loading';
		try {
			// Without the two flags the list leaves out pinned chats and chats in folders.
			allChats = (await getChatList(localStorage.token, null, true, true)) ?? [];
			chatsState = 'ready';
		} catch (e) {
			console.error(e);
			chatsState = 'failed';
		}
	}

	onMount(() => {
		loadChats();
	});

	async function handleSave() {
		if (saving || !check.fields) return;
		saving = true;
		try {
			await onSave(check.fields);
		} finally {
			saving = false;
		}
	}
</script>

<div class="flex flex-col gap-4 p-1">
	<div class="text-lg font-semibold">
		{job?.id ? $i18n.t('Edit Scheduled Job') : $i18n.t('New Scheduled Job')}
	</div>

	<!-- Title -->
	<div>
		<label class="block text-sm font-medium mb-1" for="job-title">{$i18n.t('Title')}</label>
		<input
			id="job-title"
			class="w-full px-3 py-2 rounded-lg bg-gray-100 dark:bg-gray-850 border border-gray-200 dark:border-gray-700 text-sm focus:outline-none"
			type="text"
			maxlength={TITLE_MAX}
			bind:value={title}
			placeholder={$i18n.t('e.g. Morning greeting')}
		/>
	</div>

	<!-- Chat picker -->
	<div>
		<label class="block text-sm font-medium mb-1" for="job-chat">{$i18n.t('Target Chat')}</label>
		<input
			id="job-chat-search"
			class="w-full px-3 py-2 rounded-lg bg-gray-100 dark:bg-gray-850 border border-gray-200 dark:border-gray-700 text-sm focus:outline-none mb-1"
			type="text"
			bind:value={chatQuery}
			placeholder={$i18n.t('Search chats...')}
			aria-label={$i18n.t('Search chats...')}
		/>
		<select
			id="job-chat"
			class="w-full px-3 py-2 rounded-lg bg-gray-100 dark:bg-gray-850 border border-gray-200 dark:border-gray-700 text-sm focus:outline-none"
			bind:value={chat_id}
			size="4"
		>
			{#each filteredChats as chat}
				<option value={chat.id}>{chat.title}</option>
			{/each}
		</select>
		{#if selectedChatTitle}
			<div class="text-xs text-gray-500 mt-1">{$i18n.t('Selected')}: {selectedChatTitle}</div>
		{:else if chatNotListed}
			<div class="text-xs text-gray-500 mt-1">
				{$i18n.t(
					"This job's chat is not in your list (private, archived or deleted). Choose another chat to change it."
				)}
			</div>
		{/if}
		{#if chatsState === 'loading'}
			<div class="text-xs text-gray-500 mt-1">{$i18n.t('Loading...')}</div>
		{:else if chatsState === 'failed'}
			<div class="text-xs text-red-600 dark:text-red-400 mt-1 flex items-center gap-2">
				<span>{$i18n.t('Could not load your chats')}</span>
				<button
					type="button"
					class="px-3 py-1.5 rounded-lg text-xs text-gray-900 dark:text-gray-100 bg-gray-100 dark:bg-gray-850 hover:bg-gray-200 dark:hover:bg-gray-700 transition"
					on:click={loadChats}
				>
					{$i18n.t('Retry')}
				</button>
			</div>
		{/if}
	</div>

	<!-- Model picker -->
	<div>
		<label class="block text-sm font-medium mb-1" for="job-model">{$i18n.t('Model')}</label>
		<select
			id="job-model"
			class="w-full px-3 py-2 rounded-lg bg-gray-100 dark:bg-gray-850 border border-gray-200 dark:border-gray-700 text-sm focus:outline-none"
			bind:value={model_id}
		>
			{#each $models ?? [] as model}
				<option value={model.id}>{model.name ?? model.id}</option>
			{/each}
		</select>
	</div>

	<!-- Prompt -->
	<div>
		<label class="block text-sm font-medium mb-1" for="job-prompt">{$i18n.t('Prompt')}</label>
		<textarea
			id="job-prompt"
			class="w-full px-3 py-2 rounded-lg bg-gray-100 dark:bg-gray-850 border border-gray-200 dark:border-gray-700 text-sm focus:outline-none resize-none"
			rows="4"
			bind:value={prompt}
			placeholder={$i18n.t('e.g. Good morning! Give me a brief uplifting greeting for today.')}
		/>
	</div>

	<!-- Schedule -->
	<div>
		<label class="block text-sm font-medium mb-1" for="job-schedule">{$i18n.t('Schedule')}</label>
		<select
			id="job-schedule"
			class="w-full px-3 py-2 rounded-lg bg-gray-100 dark:bg-gray-850 border border-gray-200 dark:border-gray-700 text-sm focus:outline-none"
			bind:value={scheduleType}
		>
			<option value="daily">{$i18n.t('Daily')}</option>
			<option value="weekdays">{$i18n.t('Weekdays (Mon–Fri)')}</option>
			<option value="weekends">{$i18n.t('Weekends (Sat–Sun)')}</option>
			<option value="custom">{$i18n.t('Custom days')}</option>
		</select>

		{#if scheduleType === 'custom'}
			<div class="flex gap-x-3 gap-y-1 mt-2 flex-wrap" role="group" aria-label={$i18n.t('Days')}>
				{#each DAY_NAMES as day, i}
					<label class="flex items-center gap-1.5 py-1.5 text-sm cursor-pointer">
						<input type="checkbox" bind:checked={customDays[i]} class="rounded" />
						{$i18n.t(day)}
					</label>
				{/each}
			</div>
		{/if}
	</div>

	<!-- Time: one field, which a phone shows as its own time picker -->
	<div>
		<label class="block text-sm font-medium mb-1" for="job-time">{$i18n.t('Time')}</label>
		<input
			id="job-time"
			class="w-full px-3 py-2 rounded-lg bg-gray-100 dark:bg-gray-850 border border-gray-200 dark:border-gray-700 text-sm focus:outline-none"
			type="time"
			step="60"
			bind:value={time}
		/>
	</div>

	<!-- Enabled -->
	<label class="flex items-center gap-3 cursor-pointer">
		<input type="checkbox" bind:checked={enabled} class="rounded" />
		<span class="text-sm font-medium">{$i18n.t('Enabled')}</span>
	</label>

	<!-- Buttons -->
	<div class="flex flex-wrap items-center gap-2 justify-end pt-1">
		{#if check.problem}
			<div id="job-form-problem" class="text-xs text-gray-500 mr-auto">{check.problem}</div>
		{/if}
		<button
			type="button"
			class="px-4 py-2 rounded-lg text-sm bg-gray-100 dark:bg-gray-850 hover:bg-gray-200 dark:hover:bg-gray-700 transition"
			on:click={onCancel}
		>
			{$i18n.t('Cancel')}
		</button>
		<button
			type="button"
			class="px-4 py-2 rounded-lg text-sm bg-black dark:bg-white text-white dark:text-black hover:opacity-80 transition disabled:opacity-50"
			disabled={saving || !check.fields}
			aria-describedby={check.problem ? 'job-form-problem' : undefined}
			on:click={handleSave}
		>
			{saving ? $i18n.t('Saving...') : $i18n.t('Save')}
		</button>
	</div>
</div>
