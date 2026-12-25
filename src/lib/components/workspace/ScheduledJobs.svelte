<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import {
		getScheduledJobs,
		createScheduledJob,
		updateScheduledJob,
		deleteScheduledJob,
		runScheduledJob,
		setScheduledJobEnabled,
		type ScheduledJob,
		type ScheduledJobForm
	} from '$lib/apis/scheduled-jobs';
	import { getChatList } from '$lib/apis/chats';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import ScheduledJobEditor from './ScheduledJobEditor.svelte';
	import { WEBUI_NAME, hiddenChatIds } from '$lib/stores';
	import { scheduleSummary } from '$lib/utils/jobSchedule';

	const i18n = getContext('i18n');

	let jobs: ScheduledJob[] = [];
	let loaded = false;
	// Why the list could not be loaded. Shown in place of "no jobs yet", which a failed load
	// used to look like.
	let loadError = '';
	// Chat titles by id, for the rows: null until they have arrived.
	let chatTitles: Map<string, string> | null = null;
	let chatTitlesFailed = false;
	let showEditor = false;
	let editingJob: (ScheduledJobForm & { id?: string }) | null = null;
	let deletingId: string | null = null;
	let pendingDelete: ScheduledJob | null = null;
	let showDeleteConfirm = false;
	// Jobs whose "Run" request is on its way: a second tap must not send a second message.
	let runningIds: string[] = [];

	// In work mode a job on a private chat is not listed: its title and message would show.
	$: visibleJobs = jobs.filter((job) => !$hiddenChatIds.has(job.chat_id));

	// Work mode switched on while such a job is open in the form or in the delete question:
	// put it away, as its row is.
	$: if (showEditor && editingJob?.chat_id && $hiddenChatIds.has(editingJob.chat_id)) {
		showEditor = false;
	}
	$: if (pendingDelete && $hiddenChatIds.has(pendingDelete.chat_id)) {
		showDeleteConfirm = false;
		pendingDelete = null;
	}

	$: t = (key: string, options?: Record<string, unknown>) => $i18n.t(key, options);

	onMount(async () => {
		loadChatTitles();
		await loadJobs();
		loaded = true;
	});

	async function loadJobs() {
		try {
			jobs = await getScheduledJobs(localStorage.token);
			loadError = '';
		} catch (e) {
			loadError = `${e}`;
			// With rows on the page the old list stays up; say that it could not be refreshed.
			if (jobs.length) toast.error(loadError);
		}
	}

	// The rows name each job's chat. The list is only a lookup: when it cannot be loaded the
	// rows fall back to the start of the chat id.
	async function loadChatTitles() {
		try {
			// The two flags add pinned chats and chats in folders.
			const list = (await getChatList(localStorage.token, null, true, true)) ?? [];
			chatTitles = new Map(list.map((chat) => [chat.id, chat.title]));
			chatTitlesFailed = false;
		} catch (e) {
			console.error(e);
			chatTitlesFailed = true;
		}
	}

	async function retryLoad() {
		loaded = false;
		loadChatTitles();
		await loadJobs();
		loaded = true;
	}

	function formatLastRun(ts: number | null): string {
		if (!ts) return '—';
		return new Date(ts * 1000).toLocaleString();
	}

	function openNew() {
		editingJob = null;
		showEditor = true;
	}

	function openEdit(job: ScheduledJob) {
		editingJob = { ...job };
		showEditor = true;
	}

	async function handleSave(data: ScheduledJobForm) {
		try {
			if (editingJob?.id) {
				await updateScheduledJob(localStorage.token, editingJob.id, data);
				toast.success($i18n.t('Job updated'));
			} else {
				await createScheduledJob(localStorage.token, data);
				toast.success($i18n.t('Job created'));
			}
			showEditor = false;
			// The job may post to a chat made after this page was opened.
			loadChatTitles();
			await loadJobs();
		} catch (e) {
			toast.error(`${e}`);
		}
	}

	function askDelete(job: ScheduledJob) {
		pendingDelete = job;
		showDeleteConfirm = true;
	}

	async function handleDelete(id: string) {
		deletingId = id;
		try {
			await deleteScheduledJob(localStorage.token, id);
			toast.success($i18n.t('Job deleted'));
			await loadJobs();
		} catch (e) {
			toast.error(`${e}`);
		} finally {
			deletingId = null;
		}
	}

	async function handleRun(job: ScheduledJob) {
		if (runningIds.includes(job.id)) return;
		runningIds = [...runningIds, job.id];
		try {
			await runScheduledJob(localStorage.token, job.id);
			toast.success($i18n.t('Job triggered: {{title}}', { title: job.title }));
		} catch (e) {
			toast.error(`${e}`);
		} finally {
			runningIds = runningIds.filter((id) => id !== job.id);
		}
	}

	async function handleToggle(job: ScheduledJob) {
		try {
			await setScheduledJobEnabled(localStorage.token, job.id, !job.enabled);
			await loadJobs();
		} catch (e) {
			toast.error(`${e}`);
		}
	}
</script>

<svelte:head>
	<title>
		{$i18n.t('Scheduled Jobs')} • {$WEBUI_NAME}
	</title>
</svelte:head>

<ConfirmDialog
	bind:show={showDeleteConfirm}
	title={$i18n.t('Delete scheduled job?')}
	confirmLabel={$i18n.t('Delete')}
	on:confirm={() => {
		if (pendingDelete) handleDelete(pendingDelete.id);
	}}
>
	<!-- Plain text in the slot: the dialog's own message is run through Markdown. -->
	<div class="text-sm text-gray-500">
		<div class="font-medium truncate">{pendingDelete?.title ?? ''}</div>
		<div class="mt-1">
			{$i18n.t('This job will stop running. Messages it already sent stay in their chat.')}
		</div>
	</div>
</ConfirmDialog>

<div class="flex flex-col gap-4">
	{#if showEditor}
		<div class="bg-white dark:bg-gray-900 rounded-xl border border-gray-200 dark:border-gray-700 p-4 shadow-sm">
			<ScheduledJobEditor
				job={editingJob}
				onSave={handleSave}
				onCancel={() => (showEditor = false)}
			/>
		</div>
	{:else}
		<div class="flex items-center justify-between gap-3">
			<div class="min-w-0">
				<h2 class="text-xl font-semibold">{$i18n.t('Scheduled Jobs')}</h2>
				<p class="text-sm text-gray-500 mt-0.5">
					{$i18n.t('Automatically send messages to chats on a schedule.')}
				</p>
			</div>
			<button
				type="button"
				class="flex-shrink-0 whitespace-nowrap px-4 py-2 rounded-lg text-sm bg-black dark:bg-white text-white dark:text-black hover:opacity-80 transition"
				on:click={openNew}
			>
				<span aria-hidden="true">+</span>
				{$i18n.t('New Job')}
			</button>
		</div>

		{#if !loaded}
			<div class="text-sm text-gray-400">{$i18n.t('Loading...')}</div>
		{:else if loadError && jobs.length === 0}
			<div class="text-sm text-gray-500 py-8 text-center">
				<div>{$i18n.t('Could not load scheduled jobs')}</div>
				<div class="text-xs mt-1">{loadError}</div>
				<button
					type="button"
					class="mt-3 px-4 py-2 rounded-lg text-sm text-gray-900 dark:text-gray-100 bg-gray-100 dark:bg-gray-850 hover:bg-gray-200 dark:hover:bg-gray-700 transition"
					on:click={retryLoad}
				>
					{$i18n.t('Retry')}
				</button>
			</div>
		{:else if visibleJobs.length === 0}
			<div class="text-sm text-gray-400 py-8 text-center">
				{$i18n.t('No scheduled jobs yet. Click "New Job" to create one.')}
			</div>
		{:else}
			<div class="flex flex-col gap-2">
				{#each visibleJobs as job (job.id)}
					<!-- On a phone the buttons sit under the text instead of squeezing it. -->
					<div
						class="flex flex-col gap-3 sm:flex-row sm:items-start p-4 rounded-xl bg-gray-50 dark:bg-gray-850 border border-gray-200 dark:border-gray-700"
					>
						<div class="flex items-start gap-3 min-w-0 flex-1">
							<!-- Enabled toggle. The after: box widens the area a finger can hit. -->
							<button
								type="button"
								role="switch"
								aria-checked={job.enabled ? 'true' : 'false'}
								aria-label={$i18n.t('Run {{title}} on its schedule', { title: job.title })}
								class="relative mt-0.5 w-9 h-5 rounded-full transition-colors flex-shrink-0 outline-none focus-visible:ring-2 focus-visible:ring-gray-400 after:absolute after:-inset-3 after:content-[''] {job.enabled
									? 'bg-green-500'
									: 'bg-gray-300 dark:bg-gray-600'}"
								title={job.enabled ? $i18n.t('Disable') : $i18n.t('Enable')}
								on:click={() => handleToggle(job)}
							>
								<span
									class="block w-4 h-4 rounded-full bg-white shadow transition-transform mx-0.5 {job.enabled
										? 'translate-x-4'
										: 'translate-x-0'}"
								/>
							</button>

							<!-- Info -->
							<div class="flex-1 min-w-0">
								<div class="font-medium text-sm truncate">{job.title}</div>
								<div class="text-xs text-gray-500 mt-0.5 flex flex-wrap gap-x-3 gap-y-0.5">
									<span>
										<span aria-hidden="true">🕐</span>
										{scheduleSummary(job.schedule, job.hour, job.minute, t)}
									</span>
									<span><span aria-hidden="true">🤖</span> {job.model_id}</span>
									{#if chatTitles}
										{#if chatTitles.has(job.chat_id)}
											<a class="max-w-full truncate underline" href="/c/{job.chat_id}">
												<span aria-hidden="true">💬</span>
												{chatTitles.get(job.chat_id)}
											</a>
										{:else}
											<!-- Archived or deleted. An archived chat still receives the job's messages. -->
											<span>
												<span aria-hidden="true">💬</span>
												{$i18n.t('Chat not in your list (archived or deleted)')}
											</span>
										{/if}
									{:else if chatTitlesFailed}
										<span><span aria-hidden="true">💬</span> {job.chat_id.slice(0, 8)}…</span>
									{/if}
									<span>{$i18n.t('Last run')}: {formatLastRun(job.last_run_at)}</span>
								</div>
								<div class="text-xs text-gray-400 mt-1 italic truncate">"{job.prompt}"</div>
							</div>
						</div>

						<!-- Actions: larger on a phone, where they are pressed with a finger. -->
						<div class="flex items-center gap-2 sm:gap-1 sm:flex-shrink-0">
							<button
								type="button"
								class="px-3 py-2 sm:px-2 sm:py-1 rounded text-sm sm:text-xs bg-blue-100 dark:bg-blue-900 text-blue-700 dark:text-blue-300 hover:opacity-80 transition disabled:opacity-40"
								title={$i18n.t('Run now')}
								disabled={runningIds.includes(job.id)}
								on:click={() => handleRun(job)}
							>
								<span aria-hidden="true">▶</span>
								{$i18n.t('Run')}
							</button>
							<button
								type="button"
								class="px-3 py-2 sm:px-2 sm:py-1 rounded text-sm sm:text-xs bg-gray-100 dark:bg-gray-700 hover:opacity-80 transition"
								on:click={() => openEdit(job)}
							>
								{$i18n.t('Edit')}
							</button>
							<button
								type="button"
								class="px-3 py-2 sm:px-2 sm:py-1 rounded text-sm sm:text-xs bg-red-100 dark:bg-red-900 text-red-700 dark:text-red-300 hover:opacity-80 transition disabled:opacity-40"
								disabled={deletingId === job.id}
								on:click={() => askDelete(job)}
							>
								{deletingId === job.id ? '…' : $i18n.t('Delete')}
							</button>
						</div>
					</div>
				{/each}
			</div>
		{/if}
	{/if}
</div>
