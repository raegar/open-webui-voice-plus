<script lang="ts">
	import { config, models, settings, showCallOverlay, TTSWorker } from '$lib/stores';
	import { onMount, tick, getContext, onDestroy, createEventDispatcher } from 'svelte';

	const dispatch = createEventDispatcher();

	import { blobToFile } from '$lib/utils';
	import { generateEmoji } from '$lib/apis';
	import { synthesizeOpenAISpeech, transcribeAudio } from '$lib/apis/audio';
	import { unlockAudioElement, markAudioElementLocked } from '$lib/utils/audio';
	import { hallucinationReason } from '$lib/utils/whisperHallucination';
	import { nextSpeechStep } from '$lib/utils/speechQueue';

	import { toast } from 'svelte-sonner';

	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import VideoInputMenu from './CallOverlay/VideoInputMenu.svelte';
	import { KokoroWorker } from '$lib/workers/KokoroWorker';
	import { WEBUI_API_BASE_URL } from '$lib/constants';

	const i18n = getContext('i18n');

	export let eventTarget: EventTarget;
	export let submitPrompt: Function;
	export let stopResponse: Function;
	export let files;
	export let chatId;
	export let modelId;
	export let generatedImageUrl: string | null = null;

	let wakeLock = null;
	let destroyed = false;       // set first thing in onDestroy; late callbacks check it
	// The store alone is not enough: a call screen that has been destroyed still reads
	// it, and it is true again as soon as the next chat's call screen opens. Without
	// this the old one restarted its microphone and sent everything a second time.
	const active = () => !destroyed && $showCallOverlay;
	let model = null;
	let loading = false;
	let pendingTranscriptions = 0; // recordings sent for transcription and not yet answered
	let confirmed = false;
	let interrupted = false;
	let assistantSpeaking = false;
	let emoji = null;
	let camera = false;
	let cameraStream = null;
	let chatStreaming = false;
	let rmsLevel = 0;
	let hasStartedSpeaking = false;
	let mediaRecorder: MediaRecorder | false;
	let audioStream = null;
	let audioChunks = [];
	let videoInputDevices = [];
	let selectedVideoInputDeviceId = null;

	// ── Noise-adaptive threshold state ──────────────────────────────────────
	let noisePeak = -65;         // slow-moving average of background noise PEAKS (not floor)
	let thresholdDb = -35;       // dB level above which we consider it voice
	let useManualThreshold = false;
	const NOISE_OFFSET = 8;      // threshold sits this many dB above the noise peak ceiling
	const CALIB_FRAMES = 60;     // ~1.5s of calibration at rAF rate
	let calibFrames = 0;
	let isCalibrating = true;

	// Meter display values (reactive, updated each frame)
	let meterDb = -65;
	let noiseFloorDb = -65;      // tracks noisePeak for meter display
	let thresholdMarkerDb = -35;
	let peakDb = -65;

	// Threshold panel state
	let showThreshPanel = false;
	let panelThreshValue = -35;

	// Send countdown
	let silencePct = 0;
	let showCountdown = false;

	// Avatar pulse values driven by JS each frame
	let avatarScale = 1;
	let avatarGlow = 0;
	let ripple1Opacity = 0;
	let ripple2Opacity = 0;
	let ripple2Scale = 1;
	let ripple2Phase = 0;

	let isMuted = false;         // user-toggled mic mute (pauses silence detection)

	// ── Push to talk ─────────────────────────────────────────────────────────
	// Hands-free records whenever it hears speech and sends after 2s of silence.
	// Push to talk records only while the talk button (or Space) is held, and sends on
	// release. The choice is remembered per device.
	const CALL_MODE_KEY = 'voiceCallMode';
	let pushToTalk = typeof localStorage !== 'undefined' && localStorage.getItem(CALL_MODE_KEY) === 'ptt';
	let pttHolding = false;
	let pttPressedAt = 0;
	const PTT_MIN_MS = 300;      // shorter presses are taken as accidental taps

	// Each analyseAudio call starts a frame loop and an AudioContext. Only the newest
	// may run: older loops stop at their next frame and their context is closed.
	let analyserGeneration = 0;
	let analyserContext: AudioContext | null = null;

	// Analyser ref so we can share it between startRecording and meter loop
	let sharedAnalyser = null;
	let sharedTimeDomainData: Uint8Array = null;
	let sharedFreqData: Uint8Array = null;

	const DB_MIN = -65;
	const DB_MAX = 0;

	function dbToPct(db: number): number {
		return Math.max(0, Math.min(100, (db - DB_MIN) / (DB_MAX - DB_MIN) * 100));
	}

	// ── Camera helpers (unchanged) ───────────────────────────────────────────
	const getVideoInputDevices = async () => {
		const devices = await navigator.mediaDevices.enumerateDevices();
		videoInputDevices = devices.filter((device) => device.kind === 'videoinput');
		if (!!navigator.mediaDevices.getDisplayMedia) {
			videoInputDevices = [...videoInputDevices, { deviceId: 'screen', label: 'Screen Share' }];
		}
		if (selectedVideoInputDeviceId === null && videoInputDevices.length > 0) {
			selectedVideoInputDeviceId = videoInputDevices[0].deviceId;
		}
	};

	const startCamera = async () => {
		await getVideoInputDevices();
		if (cameraStream === null) {
			camera = true;
			await tick();
			try { await startVideoStream(); } catch (err) { console.error('Error accessing webcam: ', err); }
		}
	};

	const startVideoStream = async () => {
		const video = document.getElementById('camera-feed');
		if (video) {
			if (selectedVideoInputDeviceId === 'screen') {
				cameraStream = await navigator.mediaDevices.getDisplayMedia({ video: { cursor: 'always' }, audio: false });
			} else {
				cameraStream = await navigator.mediaDevices.getUserMedia({ video: { deviceId: selectedVideoInputDeviceId ? { exact: selectedVideoInputDeviceId } : undefined } });
			}
			if (cameraStream) {
				await getVideoInputDevices();
				video.srcObject = cameraStream;
				await video.play();
			}
		}
	};

	const stopVideoStream = async () => {
		if (cameraStream) { cameraStream.getTracks().forEach((t) => t.stop()); }
		cameraStream = null;
	};

	const takeScreenshot = () => {
		const video = document.getElementById('camera-feed');
		const canvas = document.getElementById('camera-canvas');
		if (!canvas) return;
		const context = canvas.getContext('2d');
		canvas.width = video.videoWidth;
		canvas.height = video.videoHeight;
		context.drawImage(video, 0, 0, video.videoWidth, video.videoHeight);
		return canvas.toDataURL('image/png');
	};

	const stopCamera = async () => { await stopVideoStream(); camera = false; };

	// ── Audio / recording (structure preserved, threshold logic replaced) ───
	const MIN_DECIBELS = -55;

	// A short line in the status text, used when what was recorded is not sent.
	let notice = '';
	let noticeTimer: ReturnType<typeof setTimeout> | null = null;
	const showNotice = (text: string) => {
		notice = text;
		if (noticeTimer) clearTimeout(noticeTimer);
		noticeTimer = setTimeout(() => { notice = ''; noticeTimer = null; }, 2500);
	};

	const transcribeHandler = async (audioBlob, mimeType = 'audio/webm', screenshot = null) => {
		await tick();
		const ext = mimeType.split('/')[1]?.split(';')[0] || 'webm';
		const file = blobToFile(audioBlob, `recording.${ext}`);
		const res = await transcribeAudio(localStorage.token, file, $settings?.audio?.stt?.language).catch((error) => {
			toast.error(`${error}`);
			return null;
		});
		if (res) {
			// Whisper turns noise into stock phrases and number runs; those are not sent.
			const reason = res.text === '' ? 'empty' : hallucinationReason(res.text);
			if (reason === null) {
				// The camera frame is attached only now, so an utterance that is not sent
				// does not leave a picture behind in the chat input.
				if (screenshot) {
					files = [{ type: 'image', url: screenshot }];
					await tick();
				}
				await submitPrompt(res.text, { _raw: true });
			} else {
				// Without this the screen just returned to "Listening..." and the
				// speaker could not tell being filtered from not being heard.
				showNotice($i18n.t("Didn't catch that"));
			}
		}
	};

	const stopRecordingCallback = async (_continue = true) => {
		if (active()) {
			console.log('%c%s', 'color: red; font-size: 20px;', '🚨 stopRecordingCallback 🚨');
			const _audioChunks = audioChunks.slice(0);
			const _mimeType = (mediaRecorder && typeof mediaRecorder !== 'boolean') ? mediaRecorder.mimeType : 'audio/webm';
			audioChunks = [];
			mediaRecorder = false;
			// Taken and cleared now, not after transcription: the next recording is
			// already starting and sets this flag for itself. Clearing it later threw
			// that recording away if this one's transcription finished in between.
			const shouldSend = confirmed;
			confirmed = false;
			if (_continue) { startRecording(); }
			if (shouldSend) {
				pendingTranscriptions += 1;
				loading = true;
				emoji = null;
				try {
					const screenshot = cameraStream ? takeScreenshot() : null;
					const mimeType = _mimeType || 'audio/webm';
					const audioBlob = new Blob(_audioChunks, { type: mimeType });
					console.log('[recording]', { chunks: _audioChunks.length, bytes: audioBlob.size, mimeType });
					if (audioBlob.size === 0) {
						// The recorder produced no data, which usually means the microphone track
						// had stopped. Don't upload it; the next startRecording gets a fresh stream.
						toast.error('No audio was captured. Check the microphone and try again.');
					} else {
						await transcribeHandler(audioBlob, mimeType, screenshot);
					}
				} finally {
					// Also on an error, or "Thinking..." would stay up for good.
					pendingTranscriptions -= 1;
					loading = pendingTranscriptions > 0;
				}
			}
		} else {
			audioChunks = [];
			mediaRecorder = false;
			if (audioStream) { audioStream.getTracks().forEach((t) => t.stop()); }
			audioStream = null;
		}
	};

	const startRecording = async () => {
		if (active()) {
			// Reuse the stream only while its microphone track is still live: a track the
			// browser has ended (device change, app backgrounded) records nothing at all.
			const liveTrack = audioStream?.getAudioTracks().some((t) => t.readyState === 'live');
			if (!liveTrack) {
				if (audioStream) {
					console.log('[recording] microphone track ended; requesting a new stream');
					audioStream.getTracks().forEach((t) => t.stop());
				}
				const stream = await navigator.mediaDevices.getUserMedia({
					audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }
				});
				// Closed while the browser was opening the microphone: give it straight back.
				if (!active()) { stream.getTracks().forEach((t) => t.stop()); return; }
				audioStream = stream;
			}
			mediaRecorder = new MediaRecorder(audioStream);
			mediaRecorder.onstart = () => { console.log('Recording started'); audioChunks = []; };
			mediaRecorder.ondataavailable = (event) => { if (hasStartedSpeaking) { audioChunks.push(event.data); } };
			mediaRecorder.onstop = (e) => { console.log('Recording stopped', audioStream, e); stopRecordingCallback(); };
			analyseAudio(audioStream);
		}
	};

	const stopAudioStream = async () => {
		try { if (mediaRecorder) { mediaRecorder.stop(); } } catch (error) { console.log('Error stopping audio stream:', error); }
		if (!audioStream) return;
		audioStream.getAudioTracks().forEach((track) => track.stop());
		audioStream = null;
	};

	const calculateRMS = (data: Uint8Array) => {
		let sumSquares = 0;
		for (let i = 0; i < data.length; i++) {
			const normalizedValue = (data[i] - 128) / 128;
			sumSquares += normalizedValue * normalizedValue;
		}
		return Math.sqrt(sumSquares / data.length);
	};

	// ── Manual send (called by Send button) ─────────────────────────────────
	const manualSend = () => {
		// Nothing recorded yet (Send pressed before speaking): stopping does nothing,
		// and the flag below would be left set for some later recording.
		if (isCalibrating || !mediaRecorder || mediaRecorder.state === 'inactive') return;
		console.log('%c%s', 'color: blue; font-size: 20px;', '✉️ Manual send triggered');
		confirmed = true;
		mediaRecorder.stop();
		// Reset silence tracking
		showCountdown = false;
		silencePct = 0;
	};

	// ── Mute ─────────────────────────────────────────────────────────────────
	// Muting pauses a recording already in progress, so what is said while muted is
	// left out; what was said before it is still sent after unmuting.
	const setMuted = (next: boolean) => {
		if (next === isMuted) return;
		isMuted = next;
		showCountdown = false;
		silencePct = 0;
		if (!mediaRecorder) return;
		try {
			if (next && mediaRecorder.state === 'recording') mediaRecorder.pause();
			else if (!next && mediaRecorder.state === 'paused') mediaRecorder.resume();
		} catch (err) {
			// A browser that cannot pause keeps recording, as it did before.
		}
	};

	// ── Push to talk controls ────────────────────────────────────────────────
	const setCallMode = (ptt: boolean) => {
		if (ptt === pushToTalk || pttHolding) return;
		pushToTalk = ptt;
		try { localStorage.setItem(CALL_MODE_KEY, ptt ? 'ptt' : 'handsfree'); } catch {}
		showCountdown = false;
		silencePct = 0;
		// Drop anything the other mode had started recording (paused, if muted).
		if (mediaRecorder && mediaRecorder.state !== 'inactive') {
			confirmed = false;
			mediaRecorder.stop();
		} else {
			hasStartedSpeaking = false;
		}
	};

	const pttStart = () => {
		if (!pushToTalk || pttHolding || !mediaRecorder || mediaRecorder.state === 'recording') return;
		pttHolding = true;
		pttPressedAt = Date.now();
		hasStartedSpeaking = true;
		stopAllAudio(); // pressing to talk interrupts the reply, like speaking does hands-free
		try {
			mediaRecorder.start();
		} catch (err) {
			// The recorder cannot start, usually because its microphone track has ended.
			// Left alone, every later press failed the same way; ask for a new one.
			pttHolding = false;
			hasStartedSpeaking = false;
			mediaRecorder = false;
			startRecording();
			toast.error($i18n.t('Could not start recording, try again'));
		}
	};

	const pttEnd = () => {
		if (!pttHolding) return;
		pttHolding = false;
		confirmed = Date.now() - pttPressedAt >= PTT_MIN_MS;
		if (!confirmed) toast.info('Hold the button while you talk, then let go to send.');
		if (mediaRecorder && mediaRecorder.state === 'recording') mediaRecorder.stop();
	};

	const isTypingTarget = (t: EventTarget | null) => {
		const el = t as HTMLElement | null;
		return !!el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable);
	};

	// Desktop: hold Space to talk.
	const onPttKeyDown = (e: KeyboardEvent) => {
		if (!active() || !pushToTalk || e.code !== 'Space' || isTypingTarget(e.target)) return;
		e.preventDefault();
		if (e.repeat) return;
		unlockAudioElement(document.getElementById('audioElement') as HTMLAudioElement);
		pttStart();
		pttKeyHeld = pttHolding;
	};

	const onPttKeyUp = (e: KeyboardEvent) => {
		if (e.code === 'Space') pttKeyHeld = false;
		if (e.code !== 'Space' || !pttHolding) return;
		e.preventDefault(); // or the focused button would be clicked on release
		pttEnd();
	};

	// Space held when the window loses focus (Alt+Tab): the key-up never arrives, so
	// the hold is ended here and what was said is sent. Holds on the talk button are
	// left alone; they have their own pointerup and pointercancel.
	let pttKeyHeld = false;
	const onWindowBlur = () => {
		if (!pttKeyHeld) return;
		pttKeyHeld = false;
		if (pttHolding) pttEnd();
	};

	// ── Core audio analysis — replaces the original analyseAudio ────────────
	const analyseAudio = (stream) => {
		const loopId = ++analyserGeneration;
		if (analyserContext) { analyserContext.close().catch(() => {}); }
		const audioContext = new AudioContext();
		analyserContext = audioContext;
		const audioStreamSource = audioContext.createMediaStreamSource(stream);
		const analyser = audioContext.createAnalyser();
		analyser.minDecibels = MIN_DECIBELS;
		analyser.fftSize = 512;
		analyser.smoothingTimeConstant = 0.5;
		audioStreamSource.connect(analyser);

		sharedAnalyser = analyser;

		const bufferLength = analyser.frequencyBinCount;
		const domainData = new Uint8Array(bufferLength);
		const timeDomainData = new Uint8Array(analyser.fftSize);
		sharedTimeDomainData = timeDomainData;
		sharedFreqData = domainData;

		// Silence tracking
		let lastSoundTime = Date.now();
		hasStartedSpeaking = false;

		// Noise floor calibration accumulators
		let noiseAccum = 0;
		let noiseCount = 0;

		console.log('🔊 Sound detection started', lastSoundTime, hasStartedSpeaking);

		const detectSound = () => {
			const processFrame = () => {
				if (loopId !== analyserGeneration || !mediaRecorder || !active()) return;

				if (assistantSpeaking && !($settings?.voiceInterruption ?? false)) {
					analyser.maxDecibels = 0;
					analyser.minDecibels = -1;
				} else {
					analyser.minDecibels = MIN_DECIBELS;
					analyser.maxDecibels = -30;
				}

				analyser.getByteTimeDomainData(timeDomainData);
				analyser.getByteFrequencyData(domainData);

				rmsLevel = calculateRMS(timeDomainData);

				// Convert RMS to dB — proper log scale, same as the original uses internally
				const currentDb = rmsLevel > 0
					? Math.max(DB_MIN, 20 * Math.log10(rmsLevel))
					: DB_MIN;

				// ── Noise peak ceiling + threshold tracking ──────────────────
				// Instead of tracking the quietest moments (floor), we track
				// the average PEAK level of background noise during silence.
				// This gives us the top of the noise band, so threshold sits
				// just above where background noise actually reaches.
				// Only updates when user is not speaking.

				const userIsSpeaking = currentDb > thresholdDb;

				if (calibFrames < CALIB_FRAMES) {
					calibFrames++;
					// During calibration: fast EMA tracking peaks
					// rises quickly to catch real noise ceiling, falls slowly
					if (currentDb > noisePeak) noisePeak = noisePeak * 0.5 + currentDb * 0.5;
					else                       noisePeak = noisePeak * 0.85 + currentDb * 0.15;
					if (!useManualThreshold) {
						thresholdDb = noisePeak + NOISE_OFFSET;
						panelThreshValue = Math.round(thresholdDb);
					}
					if (calibFrames >= CALIB_FRAMES) {
						isCalibrating = false;
					}
				} else if (!userIsSpeaking) {
					// Post-calibration, silence only:
					// rises fairly readily to follow increasing noise (e.g. motorway)
					// falls slowly when it gets quieter
					if (currentDb > noisePeak) noisePeak = noisePeak * 0.97 + currentDb * 0.03;
					else                       noisePeak = noisePeak * 0.998 + currentDb * 0.002;
					if (!useManualThreshold) {
						thresholdDb = noisePeak + NOISE_OFFSET;
						panelThreshValue = Math.round(thresholdDb);
					}
				}
				// If userIsSpeaking: noisePeak and threshold frozen — voice can't corrupt baseline

				// Update peak
				if (currentDb > peakDb) peakDb = currentDb;
				else peakDb = peakDb * 0.991 + currentDb * 0.009;

				// Update reactive meter values (Svelte will update DOM)
				meterDb = currentDb;
				noiseFloorDb = noisePeak;   // meter shows noise peak ceiling, not the floor
				thresholdMarkerDb = thresholdDb;

				// ── Voice / silence detection (adaptive) ─────────────────────
				const hasSound = domainData.some((value) => value > 0);
				const aboveThreshold = currentDb > thresholdDb;

				if (pushToTalk) {
					// Push to talk: the button starts and stops recording; no voice detection.
					lastSoundTime = Date.now();
				} else if (isMuted) {
					// While muted: keep the frame loop alive but reset silence clock
					// so we don't auto-send the moment user unmutes
					lastSoundTime = Date.now();
					showCountdown = false;
					silencePct = 0;
				} else if (hasSound && !isCalibrating) {
					if (aboveThreshold) {
						console.log('%c%s', 'color: green; font-size: 16px;', '🔊 Sound detected');
						// 'paused' only happens while muted; starting a paused recorder throws.
						if (mediaRecorder && mediaRecorder.state === 'inactive') {
							mediaRecorder.start();
						}
						if (!hasStartedSpeaking) {
							hasStartedSpeaking = true;
							stopAllAudio();
						}
						lastSoundTime = Date.now();
						showCountdown = false;
						silencePct = 0;
					}
				}

				// ── Adaptive silence detection ────────────────────────────────
				if (!pushToTalk && !isMuted && hasStartedSpeaking && !isCalibrating) {
					const silenceMs = Date.now() - lastSoundTime;
					if (!aboveThreshold) {
						// Show countdown and fire when 2000ms of silence
						showCountdown = true;
						silencePct = Math.min(100, (silenceMs / 2000) * 100);
						if (silenceMs > 2000) {
							confirmed = true;
							showCountdown = false;
							silencePct = 0;
							console.log('%c%s', 'color: red; font-size: 20px;', '🔇 Silence detected (adaptive)');
							if (mediaRecorder) {
								mediaRecorder.stop();
								return;
							}
						}
					} else {
						showCountdown = false;
						silencePct = 0;
					}
				}

				// ── Avatar pulse (reactive vars updated, template uses them) ──
				const voiceActive = pushToTalk ? pttHolding : (!isCalibrating && !isMuted);
				const voiceIntensity = (voiceActive && aboveThreshold)
					? Math.min(1, (currentDb - thresholdDb) / 18)
					: 0;

				avatarScale = avatarScale + (( 1 + voiceIntensity * 0.12) - avatarScale) * (aboveThreshold ? 0.35 : 0.07);
				avatarGlow  = avatarGlow  + (voiceIntensity * 0.22 - avatarGlow)          * (aboveThreshold ? 0.35 : 0.07);
				ripple1Opacity = ripple1Opacity + (voiceIntensity * 0.7 - ripple1Opacity)  * (aboveThreshold ? 0.3 : 0.06);
				ripple2Phase += 0.04;
				const r2Target = aboveThreshold ? Math.max(0, Math.sin(ripple2Phase) * 0.4 * voiceIntensity) : 0;
				ripple2Opacity = ripple2Opacity * 0.93 + r2Target * 0.07;
				ripple2Scale = 1 + ripple2Opacity * 0.18;

				window.requestAnimationFrame(processFrame);
			};

			window.requestAnimationFrame(processFrame);
		};

		detectSound();
	};

	// ── Threshold panel controls ─────────────────────────────────────────────
	const applyThreshold = (db: number) => {
		thresholdDb = db;
		panelThreshValue = db;
		useManualThreshold = true;
	};

	// ── TTS / audio playback (100% unchanged from original) ─────────────────
	let finishedMessages = {};
	let currentMessageId = null;
	let currentUtterance = null;

	const getVoiceId = () => {
		if (model?.info?.meta?.tts?.voice) return model.info.meta.tts.voice;
		if ($settings?.audio?.tts?.defaultVoice === $config.audio.tts.voice) {
			return $settings?.audio?.tts?.voice ?? $config?.audio?.tts?.voice;
		}
		return $config?.audio?.tts?.voice;
	};

	const speakSpeechSynthesisHandler = (content) => {
		if (active()) {
			return new Promise((resolve) => {
				let voices = [];
				const getVoicesLoop = setInterval(async () => {
					voices = await speechSynthesis.getVoices();
					if (voices.length > 0) {
						clearInterval(getVoicesLoop);
						const voiceId = getVoiceId();
						const voice = voices?.filter((v) => v.voiceURI === voiceId)?.at(0) ?? undefined;
						currentUtterance = new SpeechSynthesisUtterance(content);
						currentUtterance.rate = $settings.audio?.tts?.playbackRate ?? 1;
						if (voice) { currentUtterance.voice = voice; }
						speechSynthesis.speak(currentUtterance);
						currentUtterance.onend = async (e) => { await new Promise((r) => setTimeout(r, 200)); resolve(e); };
					}
				}, 100);
			});
		} else { return Promise.resolve(); }
	};

	const playAudio = (audio) => {
		if (active()) {
			return new Promise((resolve) => {
				// The chat page's element, unlocked when the voice mode button was tapped.
				const audioElement = document.getElementById('audioElement') as HTMLAudioElement;
				if (!audioElement) { resolve(null); return; }
				audioElement.src = audio.src;
				audioElement.muted = false;
				audioElement.playbackRate = $settings.audio?.tts?.playbackRate ?? 1;
				audioElement.onended = async (e) => { await new Promise((r) => setTimeout(r, 100)); resolve(e); };
				audioElement.play().catch((error) => {
					// Never leave the reply queue waiting for an 'ended' that won't come.
					console.error('[call] reply playback failed:', error);
					if (error?.name === 'NotAllowedError') {
						markAudioElementLocked(audioElement);
						toast.error('The browser blocked the spoken reply. Tap the screen to allow sound.');
					}
					resolve(null);
				});
			});
		} else { return Promise.resolve(); }
	};

	const stopAllAudio = async () => {
		assistantSpeaking = false;
		interrupted = true;
		if (chatStreaming) { stopResponse(); }
		if (currentUtterance) { speechSynthesis.cancel(); currentUtterance = null; }
		const audioElement = document.getElementById('audioElement');
		if (audioElement) { audioElement.muted = true; audioElement.pause(); audioElement.currentTime = 0; }
	};

	let audioAbortController = new AbortController();
	const audioCache = new Map();
	const emojiCache = new Map();
	// Sentences whose audio could not be made, so playback skips them instead of
	// waiting for them. A sentence leaves the set when it is tried again.
	const failedAudio = new Set();

	const fetchAudio = async (content) => {
		if (!audioCache.has(content)) {
			failedAudio.delete(content);
			try {
				if ($settings?.showEmojiInCall ?? false) {
					// A failed emoji must not cost the sentence its voice.
					const e = await generateEmoji(localStorage.token, modelId, content, chatId).catch((err) => { console.error(err); return null; });
					if (e) { emojiCache.set(content, e); }
				}
				if ($settings.audio?.tts?.engine === 'browser-kokoro') {
					const url = await $TTSWorker.generate({ text: content, voice: getVoiceId() }).catch((e) => { console.error(e); toast.error(`${e}`); });
					if (url) { audioCache.set(content, new Audio(url)); }
				} else if ($config.audio.tts.engine !== '') {
					const res = await synthesizeOpenAISpeech(localStorage.token, getVoiceId(), content).catch((e) => { console.error(e); return null; });
					if (res) { const blob = await res.blob(); audioCache.set(content, new Audio(URL.createObjectURL(blob))); }
				} else {
					audioCache.set(content, true);
				}
			} catch (error) { console.error('Error synthesizing speech:', error); }
			if (!audioCache.has(content)) { failedAudio.add(content); }
		}
		return audioCache.get(content);
	};

	let messages = {};

	const monitorAndPlayAudio = async (id, signal) => {
		let failureReported = false;
		while (!signal.aborted) {
			const queue = messages[id] ?? [];
			const hasSentence = queue.length > 0;
			const step = nextSpeechStep({
				hasSentence,
				ready: hasSentence && audioCache.has(queue[0]),
				failed: hasSentence && failedAudio.has(queue[0]),
				finished: !!finishedMessages[id]
			});
			if (step === 'play') {
				const content = queue.shift();
				if (($settings?.showEmojiInCall ?? false) && emojiCache.has(content)) { emoji = emojiCache.get(content); } else { emoji = null; }
				if ($config.audio.tts.engine !== '') {
					try {
						console.log('%c%s', 'color: red; font-size: 20px;', `Playing audio for content: ${content}`);
						await playAudio(audioCache.get(content));
						await new Promise((r) => setTimeout(r, 200));
					} catch (error) { console.error('Error playing audio:', error); }
				} else {
					await speakSpeechSynthesisHandler(content);
				}
			} else if (step === 'skip') {
				// The speech request for this sentence failed. It used to be put back
				// and waited for without end, which kept the microphone closed.
				queue.shift();
				if (!failureReported) {
					failureReported = true;
					toast.error($i18n.t('Part of the reply could not be spoken'));
				}
			} else if (step === 'done') {
				// Also reached by a reply with nothing to speak (an image, say), which
				// never gets a queue.
				assistantSpeaking = false;
				break;
			} else {
				await new Promise((r) => setTimeout(r, 200));
			}
		}
		console.log(`Audio monitoring and playing stopped for message ID ${id}`);
	};

	const chatStartHandler = async (e) => {
		const { id } = e.detail;
		chatStreaming = true;
		if (currentMessageId !== id) {
			console.log(`Received chat start event for message ID ${id}`);
			currentMessageId = id;
			if (audioAbortController) { audioAbortController.abort(); }
			audioAbortController = new AbortController();
			assistantSpeaking = true;
			monitorAndPlayAudio(id, audioAbortController.signal);
		}
	};

	const chatEventHandler = async (e) => {
		const { id, content } = e.detail;
		if (currentMessageId === id) {
			console.log(`Received chat event for message ID ${id}: ${content}`);
			try {
				if (messages[id] === undefined) { messages[id] = [content]; } else { messages[id].push(content); }
				fetchAudio(content);
			} catch (error) { console.error('Failed to fetch or play audio:', error); }
		}
	};

	const chatFinishHandler = async (e) => {
		const { id } = e.detail;
		finishedMessages[id] = true;
		chatStreaming = false;
	};

	// The screen stays awake during a call. The browser drops the lock whenever the
	// page is hidden, so it is asked for again when the page comes back, and it is
	// given up when the call screen closes.
	const acquireWakeLock = async () => {
		if (destroyed || !('wakeLock' in navigator)) return;
		if (wakeLock && wakeLock.released === false) return;
		try {
			const sentinel = await navigator.wakeLock.request('screen');
			if (destroyed) { sentinel.release().catch(() => {}); return; }
			wakeLock = sentinel;
		} catch (err) {
			// Refused, or the page is not visible. Voice mode works without it.
		}
	};

	const onVisibilityChange = () => {
		if (document.visibilityState === 'visible') { acquireWakeLock(); }
	};

	onMount(async () => {
		if ('wakeLock' in navigator) {
			await acquireWakeLock();
			// Closed while the request was pending: nothing below may start.
			if (destroyed) return;
			document.addEventListener('visibilitychange', onVisibilityChange);
		}
		model = $models.find((m) => m.id === modelId);
		window.addEventListener('keydown', onPttKeyDown);
		window.addEventListener('keyup', onPttKeyUp);
		window.addEventListener('blur', onWindowBlur);
		startRecording();
		eventTarget.addEventListener('chat:start', chatStartHandler);
		eventTarget.addEventListener('chat', chatEventHandler);
		eventTarget.addEventListener('chat:finish', chatFinishHandler);
		return async () => {
			await stopAllAudio();
			stopAudioStream();
			eventTarget.removeEventListener('chat:start', chatStartHandler);
			eventTarget.removeEventListener('chat', chatEventHandler);
			eventTarget.removeEventListener('chat:finish', chatFinishHandler);
			audioAbortController.abort();
			await tick();
			await stopAllAudio();
			await stopRecordingCallback(false);
			await stopCamera();
		};
	});

	onDestroy(async () => {
		destroyed = true;
		document.removeEventListener('visibilitychange', onVisibilityChange);
		try { wakeLock?.release().catch(() => {}); } catch (err) {}
		wakeLock = null;
		if (noticeTimer) { clearTimeout(noticeTimer); noticeTimer = null; }
		window.removeEventListener('keydown', onPttKeyDown);
		window.removeEventListener('keyup', onPttKeyUp);
		window.removeEventListener('blur', onWindowBlur);
		analyserGeneration++;
		if (analyserContext) { analyserContext.close().catch(() => {}); analyserContext = null; }
		await stopAllAudio();
		await stopRecordingCallback(false);
		await stopCamera();
		await stopAudioStream();
		eventTarget.removeEventListener('chat:start', chatStartHandler);
		eventTarget.removeEventListener('chat', chatEventHandler);
		eventTarget.removeEventListener('chat:finish', chatFinishHandler);
		audioAbortController.abort();
		await tick();
		await stopAllAudio();
	});
</script>

{#if $showCallOverlay}
<!-- svelte-ignore a11y-no-static-element-interactions -->
<div class="max-w-lg w-full h-full max-h-[100dvh] flex flex-col justify-between"
	 style="background:#000;position:relative;"
	 on:touchend={() => unlockAudioElement(document.getElementById('audioElement') as HTMLAudioElement)}
	 on:click={() => unlockAudioElement(document.getElementById('audioElement') as HTMLAudioElement)}>
	<div style="position:absolute;top:8px;right:12px;font-size:9px;letter-spacing:0.05em;color:rgba(255,255,255,0.12);z-index:10;pointer-events:none;">v1.3.1</div>

	<!-- ── Status top ─────────────────────────────────────────────────────── -->
	<div class="flex flex-col items-center pt-14 pb-0 gap-1.5">
		<button
			type="button"
			class="text-xs tracking-widest transition-colors duration-500"
			style="color: {loading ? 'rgba(255,255,255,0.8)' : assistantSpeaking ? 'rgba(255,255,255,0.8)' : isCalibrating ? 'rgba(255,255,255,0.35)' : 'rgba(255,255,255,0.5)'}; letter-spacing:0.08em; text-transform:uppercase;"
			on:click={() => {
				if (assistantSpeaking) stopAllAudio();
				else if (isMuted && !pushToTalk && !isCalibrating && !loading) setMuted(false);
			}}
		>
			{#if pushToTalk && pttHolding}
				Recording — let go to send
			{:else if pushToTalk && loading}
				{$i18n.t('Thinking...')}
			{:else if pushToTalk && assistantSpeaking}
				Hold to talk, or tap to interrupt
			{:else if pushToTalk}
				{notice || 'Hold the button to talk'}
			{:else if isCalibrating}
				Calibrating…
			{:else if loading}
				{$i18n.t('Thinking...')}
			{:else if assistantSpeaking}
				{$i18n.t('Tap to interrupt')}
			{:else if isMuted}
				Muted — tap to unmute
			{:else}
				{notice || $i18n.t('Listening...')}
			{/if}
		</button>

		<!-- Silence countdown strip -->
		<div class="w-10 rounded-full overflow-hidden transition-opacity duration-300"
			 style="height:1.5px; background:rgba(255,255,255,0.1); opacity:{showCountdown ? 1 : 0};">
			<div class="h-full rounded-full" style="width:{silencePct}%; background:rgba(255,255,255,0.55);"></div>
		</div>

		<!-- Mode switch: hands-free (voice detection) or push to talk -->
		<div class="flex items-center rounded-full p-0.5 mt-2" role="group" aria-label="Voice mode"
			 style="background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.1);">
			<button type="button" aria-pressed={!pushToTalk} disabled={pttHolding}
				on:click={() => setCallMode(false)}
				class="px-3 py-1 rounded-full transition-all"
				style="font-size:10px;letter-spacing:0.06em;text-transform:uppercase;
				       background:{!pushToTalk ? 'rgba(255,255,255,0.14)' : 'transparent'};
				       color:{!pushToTalk ? 'rgba(255,255,255,0.85)' : 'rgba(255,255,255,0.35)'};">
				Hands-free
			</button>
			<button type="button" aria-pressed={pushToTalk} disabled={pttHolding}
				on:click={() => setCallMode(true)}
				class="px-3 py-1 rounded-full transition-all"
				style="font-size:10px;letter-spacing:0.06em;text-transform:uppercase;
				       background:{pushToTalk ? 'rgba(255,255,255,0.14)' : 'transparent'};
				       color:{pushToTalk ? 'rgba(255,255,255,0.85)' : 'rgba(255,255,255,0.35)'};">
				Push to talk
			</button>
		</div>
	</div>

	<!-- ── Centre: avatar + meter ─────────────────────────────────────────── -->
	<div class="flex flex-col items-center justify-center flex-1 gap-10">

		{#if !camera}
			<!-- Generated image preview card -->
			{#if generatedImageUrl}
				<div class="w-full px-9 flex justify-center" style="max-height:180px;margin-bottom:1rem;">
					<div class="relative rounded-2xl overflow-hidden" style="max-height:180px;">
						<img src={generatedImageUrl} alt="Generated"
							style="width:100%;height:100%;object-fit:cover;border-radius:1rem;
							       box-shadow:0 4px 24px rgba(0,0,0,0.6);" />
					</div>
				</div>
			{/if}

			<!-- Avatar with live-driven ripple rings -->
			<div class="relative flex items-center justify-center" style="width:180px;height:180px;">

				<!-- Outer ripple ring -->
				<div class="absolute rounded-full border pointer-events-none"
					 style="inset:-44px; border-color:rgba(255,255,255,0.09);
					        opacity:{ripple2Opacity}; transform:scale({ripple2Scale});
					        transition:none;"></div>

				<!-- Inner ripple ring -->
				<div class="absolute rounded-full border pointer-events-none"
					 style="inset:-22px; border-color:rgba(255,255,255,0.18);
					        opacity:{ripple1Opacity}; transform:scale({1 + ripple1Opacity * 0.12});
					        transition:none;"></div>

				<!-- Calibration spinner -->
				{#if isCalibrating}
					<div class="absolute rounded-full pointer-events-none"
						 style="inset:-16px; border:1.5px solid rgba(255,255,255,0.07); animation:none;">
						<div style="position:absolute;inset:0;border-radius:50%;border:1.5px solid transparent;
						            border-top-color:rgba(255,255,255,0.3);animation:owui-spin 1.8s linear infinite;"></div>
					</div>
				{/if}

				<!-- Avatar circle — scale + glow driven by JS each frame -->
				<button
					type="button"
					on:click={() => { if (assistantSpeaking) stopAllAudio(); }}
					style="width:160px;height:160px;border-radius:50%;overflow:hidden;
					       background-image:url('{WEBUI_API_BASE_URL}/models/model/profile/image?id={model?.id}&lang={$i18n.language}&voice=true');
					       background-size:cover;background-position:center;
					       transform:scale({avatarScale});
					       box-shadow:0 0 {Math.round(avatarGlow * 80)}px rgba(255,255,255,{avatarGlow.toFixed(3)});
					       transition:none;
					       will-change:transform,box-shadow;"
				>
					{#if isMuted}
						<div class="w-full h-full flex items-center justify-center" style="background:rgba(0,0,0,0.55);">
							<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" class="size-12 text-white" style="opacity:0.9;">
								<path d="M13.5 4.06c0-1.336-1.616-2.005-2.56-1.06l-4.5 4.5H4.508c-1.141 0-2.318.664-2.66 1.905A9.76 9.76 0 0 0 1.5 12c0 .898.121 1.768.35 2.595.341 1.24 1.518 1.905 2.659 1.905h1.93l4.5 4.5c.945.945 2.561.276 2.561-1.06V4.06ZM17.78 9.22a.75.75 0 1 0-1.06 1.06L18.44 12l-1.72 1.72a.75.75 0 1 0 1.06 1.06l1.72-1.72 1.72 1.72a.75.75 0 1 0 1.06-1.06L20.56 12l1.72-1.72a.75.75 0 1 0-1.06-1.06L19.5 10.94l-1.72-1.72Z"/>
							</svg>
						</div>
					{:else if emoji}
						<div class="w-full h-full flex items-center justify-center text-7xl">{emoji}</div>
					{:else if loading || assistantSpeaking}
						<!-- Thinking spinner centred in avatar -->
						<div class="w-full h-full flex items-center justify-center" style="background:rgba(0,0,0,0.15);">
							<svg class="size-12 text-white" viewBox="0 0 24 24" fill="currentColor">
								<style>.sp{animation:sp 1.05s infinite}.sp2{animation-delay:.1s}.sp3{animation-delay:.2s}
								@keyframes sp{0%,57.14%{animation-timing-function:cubic-bezier(.33,.66,.66,1);transform:translate(0)}28.57%{animation-timing-function:cubic-bezier(.33,0,.66,.33);transform:translateY(-6px)}100%{transform:translate(0)}}</style>
								<circle class="sp"  cx="4"  cy="12" r="3"/>
								<circle class="sp sp2" cx="12" cy="12" r="3"/>
								<circle class="sp sp3" cx="20" cy="12" r="3"/>
							</svg>
						</div>
					{/if}
				</button>
			</div>

		{:else}
			<!-- Camera view (unchanged layout) -->
			<div class="relative flex w-full max-h-full pt-2 pb-4 px-2 h-full" style="max-height:60dvh;">
				<!-- svelte-ignore a11y-media-has-caption -->
				<video id="camera-feed" autoplay class="rounded-2xl h-full min-w-full object-cover object-center" playsinline/>
				<canvas id="camera-canvas" style="display:none;"/>
				<div class="absolute top-4 left-4">
					<button type="button"
						class="p-1.5 text-white backdrop-blur-xl bg-black/10 rounded-full"
						on:click={stopCamera}>
						<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="currentColor" class="size-6">
							<path d="M5.28 4.22a.75.75 0 0 0-1.06 1.06L6.94 8l-2.72 2.72a.75.75 0 1 0 1.06 1.06L8 9.06l2.72 2.72a.75.75 0 1 0 1.06-1.06L9.06 8l2.72-2.72a.75.75 0 0 0-1.06-1.06L8 6.94 5.28 4.22Z"/>
						</svg>
					</button>
				</div>
			</div>
		{/if}

		<!-- ── Meter bar ─────────────────────────────────────────────────── -->
		<div class="w-full flex flex-col items-center gap-3 px-9">
			<div class="w-full text-center" style="font-size:9px;letter-spacing:0.09em;text-transform:uppercase;color:rgba(255,255,255,0.16);
			     visibility:{pushToTalk ? 'hidden' : 'visible'};">
				Hold to adjust threshold
			</div>

			<!-- Track — long-press opens panel (hands-free only: push to talk has no threshold) -->
			<!-- svelte-ignore a11y-no-static-element-interactions -->
			<div class="w-full relative" style="height:3px;"
				 on:touchstart={(e) => { if (pushToTalk) return; const t = setTimeout(() => { showThreshPanel = true; }, 500); e.currentTarget._lp = t; }}
				 on:touchend={(e) => clearTimeout(e.currentTarget._lp)}
				 on:touchmove={(e) => clearTimeout(e.currentTarget._lp)}>

				<!-- Track bg -->
				<div class="absolute inset-0 rounded-full" style="background:rgba(255,255,255,0.07);"></div>

				<!-- Fill -->
				<div class="absolute top-0 bottom-0 left-0 rounded-full"
					 style="width:{dbToPct(meterDb)}%;background:rgba(255,255,255,0.45);"></div>

				<!-- Peak dot -->
				<div class="absolute rounded-full" style="width:5px;height:5px;top:50%;
				     transform:translate(-50%,-50%);background:rgba(255,255,255,0.55);
				     left:{dbToPct(peakDb)}%;transition:left 0.25s ease-out;"></div>

				<!-- Noise floor tick -->
				<div class="absolute rounded-full" style="width:1.5px;top:-4px;bottom:-4px;
				     background:rgba(255,255,255,0.22);left:{dbToPct(noiseFloorDb)}%;
				     transition:left 0.5s ease-out;">
					<div style="position:absolute;top:12px;left:50%;transform:translateX(-50%);
					     font-size:8px;letter-spacing:0.05em;color:rgba(255,255,255,0.2);white-space:nowrap;">noise</div>
				</div>

				<!-- Threshold handle — draggable circle -->
				<!-- svelte-ignore a11y-no-static-element-interactions -->
				<div class="absolute" style="width:28px;height:28px;
				     top:50%;transform:translate(-50%,-50%);
				     visibility:{pushToTalk ? 'hidden' : 'visible'};
				     left:{dbToPct(thresholdMarkerDb)}%;
				     touch-action:none;cursor:ew-resize;z-index:5;
				     display:flex;align-items:center;justify-content:center;"
					 on:touchstart|stopPropagation={(e) => {
						 const track = e.currentTarget.parentElement;
						 const move = (ev) => {
							 ev.preventDefault();
							 const r = track.getBoundingClientRect();
							 const pct = Math.max(0, Math.min(1, (ev.touches[0].clientX - r.left) / r.width));
							 applyThreshold(Math.round(pct * (DB_MAX - DB_MIN) + DB_MIN));
						 };
						 const up = () => { window.removeEventListener('touchmove', move); window.removeEventListener('touchend', up); };
						 window.addEventListener('touchmove', move, { passive: false });
						 window.addEventListener('touchend', up);
					 }}
					 on:mousedown|stopPropagation={(e) => {
						 const track = e.currentTarget.parentElement;
						 const move = (ev) => {
							 const r = track.getBoundingClientRect();
							 const pct = Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width));
							 applyThreshold(Math.round(pct * (DB_MAX - DB_MIN) + DB_MIN));
						 };
						 const up = () => { window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', up); };
						 window.addEventListener('mousemove', move);
						 window.addEventListener('mouseup', up);
					 }}>
					<!-- Visible circle -->	
					<div style="width:18px;height:18px;border-radius:50%;
					     background:rgba(255,255,255,0.9);
					     box-shadow:0 0 8px rgba(255,255,255,0.4);
					     pointer-events:none;"></div>
					<!-- dB label above circle -->
					<div style="position:absolute;bottom:calc(100% + 4px);left:50%;transform:translateX(-50%);
					     font-size:8px;letter-spacing:0.04em;color:rgba(255,255,255,0.65);white-space:nowrap;font-weight:500;">
						{Math.round(thresholdMarkerDb)} dB
					</div>
				</div>
			</div>

			<div class="w-full flex justify-between" style="font-size:9px;letter-spacing:0.08em;text-transform:uppercase;color:rgba(255,255,255,0.18);">
				<span>quiet</span><span>loud</span>
			</div>
		</div>
	</div>

	<!-- ── Mute button (hands-free only; hidden, not removed, so the layout holds) ── -->
	<div class="flex justify-center pb-2" style="visibility:{pushToTalk ? 'hidden' : 'visible'};">
		<button
			type="button"
			on:click={() => setMuted(!isMuted)}
			aria-pressed={isMuted}
			class="flex items-center gap-2 px-5 py-2.5 rounded-full transition-all"
			style="background:{isMuted ? 'rgba(255,80,80,0.18)' : 'rgba(255,255,255,0.08)'};
			       border:1px solid {isMuted ? 'rgba(255,80,80,0.45)' : 'rgba(255,255,255,0.12)'};"
		>
			{#if isMuted}
				<!-- Speaker off icon -->
				<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" class="size-4" style="color:rgba(255,100,100,0.9);">
					<path d="M13.5 4.06c0-1.336-1.616-2.005-2.56-1.06l-4.5 4.5H4.508c-1.141 0-2.318.664-2.66 1.905A9.76 9.76 0 0 0 1.5 12c0 .898.121 1.768.35 2.595.341 1.24 1.518 1.905 2.659 1.905h1.93l4.5 4.5c.945.945 2.561.276 2.561-1.06V4.06ZM17.78 9.22a.75.75 0 1 0-1.06 1.06L18.44 12l-1.72 1.72a.75.75 0 1 0 1.06 1.06l1.72-1.72 1.72 1.72a.75.75 0 1 0 1.06-1.06L20.56 12l1.72-1.72a.75.75 0 1 0-1.06-1.06L19.5 10.94l-1.72-1.72Z"/>
				</svg>
				<span style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;color:rgba(255,100,100,0.9);font-weight:500;">Muted</span>
			{:else}
				<!-- Microphone icon -->
				<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" class="size-4" style="color:rgba(255,255,255,0.45);">
					<path d="M8.25 4.5a3.75 3.75 0 1 1 7.5 0v8.25a3.75 3.75 0 1 1-7.5 0V4.5Z"/>
					<path d="M6 10.5a.75.75 0 0 1 .75.75v1.5a5.25 5.25 0 1 0 10.5 0v-1.5a.75.75 0 0 1 1.5 0v1.5a6.751 6.751 0 0 1-6 6.709v2.291h3a.75.75 0 0 1 0 1.5h-7.5a.75.75 0 0 1 0-1.5h3v-2.291a6.751 6.751 0 0 1-6-6.709v-1.5A.75.75 0 0 1 6 10.5Z"/>
				</svg>
				<span style="font-size:11px;letter-spacing:0.06em;text-transform:uppercase;color:rgba(255,255,255,0.3);font-weight:500;">Mute</span>
			{/if}
		</button>
	</div>

	<!-- ── Bottom row: camera | send | close ─────────────────────────────── -->
	<div class="grid items-center pb-12 px-11" style="grid-template-columns:1fr auto 1fr;">

		<!-- Camera -->
		<div>
			{#if camera}
				<VideoInputMenu devices={videoInputDevices}
					on:change={async (e) => { selectedVideoInputDeviceId = e.detail; await stopVideoStream(); await startVideoStream(); }}>
					<button class="p-3 rounded-full" style="background:rgba(255,255,255,0.1);" type="button">
						<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="size-5 text-white">
							<path fill-rule="evenodd" d="M15.312 11.424a5.5 5.5 0 0 1-9.201 2.466l-.312-.311h2.433a.75.75 0 0 0 0-1.5H3.989a.75.75 0 0 0-.75.75v4.242a.75.75 0 0 0 1.5 0v-2.43l.31.31a7 7 0 0 0 11.712-3.138.75.75 0 0 0-1.449-.39Zm1.23-3.723a.75.75 0 0 0 .219-.53V2.929a.75.75 0 0 0-1.5 0V5.36l-.31-.31A7 7 0 0 0 3.239 8.188a.75.75 0 1 0 1.448.389A5.5 5.5 0 0 1 13.89 6.11l.311.31h-2.432a.75.75 0 0 0 0 1.5h4.243a.75.75 0 0 0 .53-.219Z" clip-rule="evenodd"/>
						</svg>
					</button>
				</VideoInputMenu>
			{:else}
				<Tooltip content={$i18n.t('Camera')}>
					<button class="p-3 rounded-full" style="background:rgba(255,255,255,0.1);" type="button"
						on:click={async () => {
							// Asks for camera permission. The probe stream is released once the
							// camera view has its own, or the camera would stay on after closing it.
							let probe = null;
							try {
								probe = await navigator.mediaDevices.getUserMedia({ video: true });
							} catch (err) {
								toast.error($i18n.t('Permission denied when accessing media devices'));
								return;
							}
							try { await startCamera(); } finally { probe.getTracks().forEach((t) => t.stop()); }
						}}>
						<svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="size-5 text-white">
							<path stroke-linecap="round" stroke-linejoin="round" d="M6.827 6.175A2.31 2.31 0 0 1 5.186 7.23c-.38.054-.757.112-1.134.175C2.999 7.58 2.25 8.507 2.25 9.574V18a2.25 2.25 0 0 0 2.25 2.25h15A2.25 2.25 0 0 0 21.75 18V9.574c0-1.067-.75-1.994-1.802-2.169a47.865 47.865 0 0 0-1.134-.175 2.31 2.31 0 0 1-1.64-1.055l-.822-1.316a2.192 2.192 0 0 0-1.736-1.039 48.774 48.774 0 0 0-5.232 0 2.192 2.192 0 0 0-1.736 1.039l-.821 1.316Z"/>
							<path stroke-linecap="round" stroke-linejoin="round" d="M16.5 12.75a4.5 4.5 0 1 1-9 0 4.5 4.5 0 0 1 9 0ZM18.75 10.5h.008v.008h-.008V10.5Z"/>
						</svg>
					</button>
				</Tooltip>
			{/if}
		</div>

		{#if pushToTalk}
		<!-- Talk — hold to record, let go to send. Pointer capture keeps the release
		     even if the finger slides off; the touch styles stop iOS selecting text or
		     opening a callout on a long press. -->
		<button
			type="button"
			aria-label="Hold to talk"
			on:pointerdown|preventDefault={(e) => { e.currentTarget.setPointerCapture?.(e.pointerId); pttStart(); }}
			on:pointerup={pttEnd}
			on:pointercancel={pttEnd}
			on:contextmenu|preventDefault
			class="flex items-center justify-center rounded-full"
			style="width:68px;height:68px;
			       background:{pttHolding ? '#ff4d4d' : '#fff'};
			       color:{pttHolding ? '#fff' : '#000'};
			       transform:scale({pttHolding ? 1.18 : 1});
			       box-shadow:0 0 {pttHolding ? 28 : 0}px rgba(255,77,77,0.55);
			       transition:transform 0.12s, background 0.12s, box-shadow 0.12s;
			       touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;"
		>
			<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" class="size-7">
				<path d="M8.25 4.5a3.75 3.75 0 1 1 7.5 0v8.25a3.75 3.75 0 1 1-7.5 0V4.5Z"/>
				<path d="M6 10.5a.75.75 0 0 1 .75.75v1.5a5.25 5.25 0 1 0 10.5 0v-1.5a.75.75 0 0 1 1.5 0v1.5a6.751 6.751 0 0 1-6 6.709v2.291h3a.75.75 0 0 1 0 1.5h-7.5a.75.75 0 0 1 0-1.5h3v-2.291a6.751 6.751 0 0 1-6-6.709v-1.5A.75.75 0 0 1 6 10.5Z"/>
			</svg>
		</button>
		{:else}
		<!-- Send — large white circle, bottom centre -->
		<button
			type="button"
			on:click={manualSend}
			class="flex items-center justify-center rounded-full text-black"
			style="width:68px;height:68px;background:#fff;
			       box-shadow:0 0 {Math.round(silencePct / 100 * 24)}px rgba(255,255,255,{(silencePct / 100 * 0.4).toFixed(2)});
			       opacity:{isCalibrating ? 0.35 : 1};transition:opacity 0.3s;"
			disabled={isCalibrating}
		>
			<svg viewBox="0 0 24 24" fill="currentColor" class="size-6" style="margin-left:3px;">
				<path d="M2.01 21L23 12 2.01 3 2 10l15 2-15 2z"/>
			</svg>
		</button>
		{/if}

		<!-- Close -->
		<div class="flex justify-end">
			<button
				class="p-3 rounded-full"
				style="background:rgba(255,255,255,0.1);"
				on:click={async () => {
					await stopAudioStream();
					await stopVideoStream();
					showCallOverlay.set(false);
					dispatch('close');
				}}
				type="button"
			>
				<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="size-5 text-white">
					<path d="M6.28 5.22a.75.75 0 0 0-1.06 1.06L8.94 10l-3.72 3.72a.75.75 0 1 0 1.06 1.06L10 11.06l3.72 3.72a.75.75 0 1 0 1.06-1.06L11.06 10l3.72-3.72a.75.75 0 0 0-1.06-1.06L10 8.94 6.28 5.22Z"/>
				</svg>
			</button>
		</div>
	</div>

	<!-- ── Threshold panel (slides up from bottom) ────────────────────────── -->
	{#if showThreshPanel}
		<!-- Scrim -->
		<!-- svelte-ignore a11y-no-static-element-interactions -->
		<div class="fixed inset-0 z-40" on:click={() => showThreshPanel = false}></div>

		<div class="fixed bottom-0 left-0 right-0 z-50 flex flex-col gap-4 rounded-t-2xl p-6 pb-12"
			 style="background:#111;border-top:1px solid rgba(255,255,255,0.09);">

			<div class="w-9 h-1 rounded-full mx-auto" style="background:rgba(255,255,255,0.18);"></div>

			<div class="flex justify-between items-baseline">
				<span style="font-size:11px;font-weight:500;letter-spacing:0.07em;text-transform:uppercase;color:rgba(255,255,255,0.4);">
					Send Threshold
				</span>
				<span style="font-size:28px;font-weight:300;letter-spacing:-0.02em;">
					{panelThreshValue} <span style="font-size:13px;color:rgba(255,255,255,0.35);">dB</span>
				</span>
			</div>

			<input type="range" min="-65" max="0" step="1" bind:value={panelThreshValue}
				on:input={() => applyThreshold(panelThreshValue)}
				class="w-full" style="height:2px;accent-color:#fff;"/>

			<div class="grid gap-2" style="grid-template-columns:repeat(4,1fr);">
				{#each [['Quiet',-52],['Road',-28],['Loud',-16],['Very Loud',-8]] as [label, val]}
					<button
						type="button"
						on:click={() => applyThreshold(val)}
						class="py-2.5 rounded-xl text-xs border transition-all"
						style="border-color:{panelThreshValue === val ? 'rgba(255,255,255,0.3)' : 'rgba(255,255,255,0.1)'};
						       background:{panelThreshValue === val ? 'rgba(255,255,255,0.1)' : 'transparent'};
						       color:{panelThreshValue === val ? '#fff' : 'rgba(255,255,255,0.35)'};">
						{label}
					</button>
				{/each}
			</div>

			<button type="button" on:click={() => showThreshPanel = false}
				class="py-3.5 rounded-xl text-sm border"
				style="border-color:rgba(255,255,255,0.08);background:rgba(255,255,255,0.05);color:rgba(255,255,255,0.45);">
				Done
			</button>
		</div>
	{/if}
</div>

<!-- Replies play through the chat page's #audioElement (Chat.svelte). It exists before
     the voice mode button is tapped, so that tap can unlock it on iOS; an element of
     our own would only appear after the tap, and Safari would block it. -->

<!-- Spinner keyframe -->
<style>
@keyframes owui-spin { to { transform: rotate(360deg); } }
</style>
{/if}
