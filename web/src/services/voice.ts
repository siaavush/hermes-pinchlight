import type {SpeechClip} from './connection';
import {partOf, spokenPart} from './spoken.ts';

export type Recording = {stop: () => void; cancel: () => void; done: Promise<Blob | null>};

type Options = {
  onSpeech?: () => void;
  onLevel?: (level: number) => void;
  silenceMs?: number;
  /** Quiet allowed once the speaker has talked `longSpeechMs`, so a pause to think does not send. */
  longSilenceMs?: number;
  longSpeechMs?: number;
  noSpeechMs?: number;
  maxMs?: number;
  /** Voiced time needed before the sound counts as speech; filters clicks and bumps. */
  minSpeechMs?: number;
  /** Keep audio this long even if it never crossed the speech level (quiet push-to-talk). */
  keepAfterMs?: number;
};

const SPEECH_LEVEL = 0.035;

function pickMime() {
  for (const mime of ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg']) {
    if (typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported(mime)) return mime;
  }
  return '';
}

/** Records one utterance; stops after trailing silence. Resolves null when nothing was said. */
export async function recordUtterance({
  onSpeech,
  onLevel,
  silenceMs = 1200,
  longSilenceMs = 2500,
  longSpeechMs = 4000,
  noSpeechMs = 7000,
  maxMs = 60_000,
  minSpeechMs = 0,
  keepAfterMs = Infinity,
}: Options = {}): Promise<Recording> {
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
    throw new Error('Microphone is not available here.');
  }
  const stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true}});
  const mime = pickMime();
  const recorder = new MediaRecorder(stream, mime ? {mimeType: mime} : undefined);
  const chunks: Blob[] = [];
  recorder.ondataavailable = event => {
    if (event.data.size) chunks.push(event.data);
  };

  const context = new AudioContext();
  const analyser = context.createAnalyser();
  analyser.fftSize = 1024;
  context.createMediaStreamSource(stream).connect(analyser);
  const samples = new Float32Array(analyser.fftSize);

  let spoke = false;
  let voicedMs = 0;
  let cancelled = false;
  let lastVoice = performance.now();
  const started = performance.now();

  const stop = () => {
    if (recorder.state !== 'inactive') recorder.stop();
  };
  const meter = window.setInterval(() => {
    analyser.getFloatTimeDomainData(samples);
    let sum = 0;
    for (const sample of samples) sum += sample * sample;
    const level = Math.sqrt(sum / samples.length);
    onLevel?.(level);
    const now = performance.now();
    if (level > SPEECH_LEVEL) {
      voicedMs += 60;
      lastVoice = now;
      if (!spoke && voicedMs >= minSpeechMs) {
        spoke = true;
        onSpeech?.();
      }
    } else if (!spoke && now - lastVoice > silenceMs) {
      voicedMs = 0;
    }
    const quietMs = voicedMs >= longSpeechMs ? longSilenceMs : silenceMs;
    if ((spoke && now - lastVoice > quietMs) || (!spoke && now - started > noSpeechMs) || now - started > maxMs) stop();
  }, 60);

  const done = new Promise<Blob | null>(resolve => {
    recorder.onstop = () => {
      window.clearInterval(meter);
      onLevel?.(0);
      for (const track of stream.getTracks()) track.stop();
      void context.close();
      const kept = spoke || performance.now() - started >= keepAfterMs;
      resolve(cancelled || !kept || !chunks.length ? null : new Blob(chunks, {type: recorder.mimeType || 'audio/webm'}));
    };
  });

  recorder.start(250);
  return {
    stop,
    cancel: () => {
      cancelled = true;
      stop();
    },
    done,
  };
}

const STT_TIMEOUT_MS = 15_000;
const SLOW_LINK_BYTES_PER_MS = 62.5; // Allow for upload at 500 Kbps before transcription.

export async function transcribe(audio: Blob): Promise<string> {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), STT_TIMEOUT_MS + audio.size / SLOW_LINK_BYTES_PER_MS);
  try {
    const response = await fetch('/api/stt', {method: 'POST', headers: {'Content-Type': audio.type}, body: audio, signal: abort.signal});
    if (!response.ok) throw new Error('Could not understand the audio.');
    return ((await response.json()) as {text: string}).text;
  } catch (error) {
    if (abort.signal.aborted || error instanceof TypeError) throw new Error('No connection. Pinch to try again.');
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Plays answer audio clips one after another, preloading only the next sentence.
 * While the app is hidden (display off, another app in front) clips wait and play when it shows again.
 */
export class Speaker {
  private queue: {clip: SpeechClip; audio?: HTMLAudioElement}[] = [];
  private readonly onChange: (speaking: boolean, active: SpeechClip | null) => void;
  private readonly onResult: (clip: SpeechClip, played: boolean) => void;

  /** `onResult` hears whether each clip started to play or failed. */
  constructor(onChange: (speaking: boolean, active: SpeechClip | null) => void, onResult: (clip: SpeechClip, played: boolean) => void) {
    this.onChange = onChange;
    this.onResult = onResult;
  }

  enqueue(clip: SpeechClip) {
    // "Still working" is only true now, so it never waits its turn.
    if (clip.cue && (this.playing || document.visibilityState === 'hidden')) return;
    this.queue.push({clip});
    if (this.queue.length === 1) this.onChange(true, null);
    this.resume();
  }

  get playing() {
    return this.queue.length > 0;
  }

  stop() {
    if (!this.playing) return;
    this.hold();
    this.queue = [];
    this.onChange(false, null);
  }

  /** Pauses for a hidden app and keeps what is left, the current clip from its start. */
  hold() {
    for (const item of this.queue) {
      if (!item.audio) break;
      item.audio.pause();
      item.audio.removeAttribute('src');
      item.audio = undefined;
    }
    if (this.playing) this.onChange(true, null);
  }

  /** Plays what waited while the app was hidden. */
  resume() {
    if (document.visibilityState === 'hidden') return;
    for (const item of this.queue.slice(0, 2)) {
      item.audio ??= new Audio(`/audio/${item.clip.audio}`);
    }
    const first = this.queue[0];
    if (first?.audio && !first.audio.onended) this.start(first.audio, first.clip);
  }

  private start(audio: HTMLAudioElement, clip: SpeechClip) {
    const current = () => this.queue[0]?.audio === audio;
    const next = () => {
      if (!current()) return;
      this.queue.shift();
      this.onChange(this.playing, null);
      this.resume();
    };
    let part = 0;
    let started = false;
    audio.onplaying = () => {
      if (!current()) return;
      if (!started) this.onResult(clip, true);
      started = true;
      this.onChange(true, partOf(clip, part));
    };
    const fail = () => {
      if (current() && !started) this.onResult(clip, false);
      next();
    };
    audio.ontimeupdate = () => {
      const now = spokenPart(clip, audio.currentTime, audio.duration, part);
      if (now === part || audio.paused || !current()) return;
      part = now;
      this.onChange(true, partOf(clip, part));
    };
    audio.onpause = audio.onwaiting = () => {
      if (current()) this.onChange(true, null);
    };
    audio.onended = next;
    audio.onerror = fail;
    audio.play().catch(fail);
  }
}
