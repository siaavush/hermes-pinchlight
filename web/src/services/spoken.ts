import type {SpeechClip} from './connection';

/** A common speaking rate, used until the browser knows how long a streamed clip is. */
const CHARS_PER_SECOND = 14;

/** Which sentence of a clip is being spoken, estimated from how much of it has played. Never goes back. */
export function spokenPart({sentence = '', parts = []}: SpeechClip, seconds: number, duration: number, last = 0): number {
  const chars = Number.isFinite(duration) && duration > 0 ? (seconds / duration) * sentence.length : seconds * CHARS_PER_SECOND;
  let part = last;
  while (part + 1 < parts.length && parts[part + 1] <= chars) part++;
  return part;
}

/** The clip narrowed to one of its sentences, for highlighting. */
export function partOf(clip: SpeechClip, part: number): SpeechClip {
  const {sentence, start = 0, parts} = clip;
  if (!sentence || !parts?.length) return clip;
  return {audio: clip.audio, sentence: sentence.slice(parts[part], parts[part + 1]).trimEnd(), start: start + parts[part]};
}
