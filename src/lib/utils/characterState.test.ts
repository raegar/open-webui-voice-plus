import { get } from 'svelte/store';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({
	generateOpenAIChatCompletion: vi.fn(),
	getChatVideoCharacters: vi.fn(),
	setVideoCharacterState: vi.fn()
}));

vi.mock('$lib/apis/openai', () => ({
	generateOpenAIChatCompletion: api.generateOpenAIChatCompletion
}));
vi.mock('$lib/apis/videos', () => ({
	getChatVideoCharacters: api.getChatVideoCharacters,
	setVideoCharacterState: api.setVideoCharacterState
}));
vi.mock('$lib/stores', async () => {
	const { writable } = await import('svelte/store');
	return {
		characterStateVersion: writable(0),
		models: writable([]),
		settings: writable({})
	};
});

import { characterStateVersion, settings } from '$lib/stores';

import { syncCharacterState } from './characterState';

const alex = {
	id: 'a',
	name: 'Alex',
	kind: 'character',
	description: 'Tall.',
	state: 'a grey coat'
};
const answer = (content: string) => ({ choices: [{ message: { content } }] });
const messages = [
	{ role: 'user', content: 'Alex swaps the coat for a raincoat.' },
	{
		role: 'assistant',
		content:
			'<details type="reasoning" done="true">\n<summary>Thought</summary>\n> A ball gown might suit her.\n</details>\nShe zips the raincoat up.'
	}
];

beforeEach(() => {
	vi.stubGlobal('localStorage', { token: 't' });
	vi.spyOn(console, 'error').mockImplementation(() => {});
	for (const mock of Object.values(api)) mock.mockReset();
	api.getChatVideoCharacters.mockResolvedValue([alex]);
	api.setVideoCharacterState.mockResolvedValue({});
	characterStateVersion.set(0);
	settings.set({});
});

afterEach(() => {
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

describe('syncCharacterState', () => {
	it('sends the story without the reasoning, and records the change', async () => {
		api.generateOpenAIChatCompletion.mockResolvedValue(answer('{"Alex": "a yellow raincoat"}'));

		expect(await syncCharacterState('chat-1', 'model-1', messages)).toEqual({ updated: ['Alex'] });

		const request = api.generateOpenAIChatCompletion.mock.calls[0][1];
		const prompt = request.messages[1].content;
		expect(prompt).toContain(
			'Recent messages:\n---\nUser: Alex swaps the coat for a raincoat.\n\nAssistant: She zips the raincoat up.\n---\n\nJSON only.'
		);
		expect(prompt).not.toContain('<details');
		expect(prompt).not.toContain('ball gown');
		expect(api.setVideoCharacterState).toHaveBeenCalledWith(
			't',
			'chat-1',
			'a',
			'a yellow raincoat'
		);
		expect(get(characterStateVersion)).toBe(1);
	});

	it('reads an answer that has the thinking of the model in front of it', async () => {
		api.generateOpenAIChatCompletion.mockResolvedValue(
			answer('<think>{maybe} a hat?</think>{"Alex": "a yellow raincoat"}')
		);

		expect(await syncCharacterState('chat-1', 'model-1', messages)).toEqual({ updated: ['Alex'] });
	});

	it('does not write over a state typed by hand while the model was answering', async () => {
		api.getChatVideoCharacters
			.mockResolvedValueOnce([alex])
			.mockResolvedValueOnce([{ ...alex, state: 'a red scarf' }]);
		api.generateOpenAIChatCompletion.mockResolvedValue(answer('{"Alex": "a yellow raincoat"}'));

		expect(await syncCharacterState('chat-1', 'model-1', messages)).toEqual({ updated: [] });
		expect(api.setVideoCharacterState).not.toHaveBeenCalled();
		expect(get(characterStateVersion)).toBe(0);
	});

	it('does not read the roster a second time when nothing changed', async () => {
		api.generateOpenAIChatCompletion.mockResolvedValue(answer('{}'));

		expect(await syncCharacterState('chat-1', 'model-1', messages)).toEqual({ updated: [] });
		expect(api.getChatVideoCharacters).toHaveBeenCalledTimes(1);
	});

	it('stays silent on an unusable answer when it ran by itself', async () => {
		api.generateOpenAIChatCompletion.mockResolvedValue(answer('{Alex: raincoat}'));

		expect(await syncCharacterState('chat-1', 'model-1', messages)).toEqual({ updated: [] });
		expect(api.setVideoCharacterState).not.toHaveBeenCalled();
	});

	it('says so in plain words on an unusable answer when it was asked for', async () => {
		api.generateOpenAIChatCompletion.mockResolvedValue(answer('{Alex: raincoat}'));

		await expect(
			syncCharacterState('chat-1', 'model-1', messages, { manual: true })
		).rejects.toThrow('The model did not return a usable answer. Try again.');
	});

	it('does nothing in a temporary chat or with tracking switched off', async () => {
		expect(await syncCharacterState('local:abc', 'model-1', messages)).toBeNull();
		settings.set({ autoTrackCharacterState: false });
		expect(await syncCharacterState('chat-1', 'model-1', messages)).toBeNull();
		expect(api.generateOpenAIChatCompletion).not.toHaveBeenCalled();
	});
});
