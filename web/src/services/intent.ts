export type Intent = 'type' | 'photo' | 'clip' | null;

const TYPE = [
  /^\s*(?:ok(?:ay)?,?\s+)?(?:let me|i(?:'ll| will| want to| wanna)|can i)?\s*(?:type|write)(?:\s+(?:it|something|a message))?(?:\s+instead)?\s*[.!?]?\s*$/i,
  /\bkeyboard\b/i,
  /تایپ/,
];

// Persian has no \b, so whole words are matched with letter lookarounds (ببین must not match ببینم).
const fa = (words: string) => new RegExp(`(?<!\\p{L})(?:${words})(?!\\p{L})`, 'u');

const CLIP = [
  /\b(?:record|take|capture|shoot)\s+(?:a\s+)?(?:short\s+)?(?:video|clip)\b/i,
  /\bwatch\s+(?:this|that)\b/i,
  fa('فیلم بگیر|ویدیو بگیر|ویدئو بگیر'),
];

const PHOTO = [
  /\bwhat(?:'s| is)\s+(?:this|that)(?!\s+(?:mean|means|about|for|called|email|message|song))\b/i,
  /\bwhat\s+am\s+i\s+(?:looking at|seeing|holding)\b/i,
  /\bin front of me\b/i,
  /\blook\s+at\s+(?:this|that|here)\b/i,
  /\b(?:take|snap)\s+(?:a\s+)?(?:photo|picture|pic)\b/i,
  /\bwhat\s+(?:do|can)\s+you\s+see\b/i,
  /\b(?:read|translate|identify)\s+(?:this|that)\b/i,
  fa('این چیه|اون چیه|این چیست|جلوم|جلوی من|اینو ببین|این رو ببین|به این نگاه کن|عکس بگیر'),
];

/** Decides on-device whether an utterance needs the keyboard or the camera before it goes to Hermes. */
export function detectIntent(text: string): Intent {
  if (TYPE.some(pattern => pattern.test(text))) return 'type';
  if (CLIP.some(pattern => pattern.test(text))) return 'clip';
  if (PHOTO.some(pattern => pattern.test(text))) return 'photo';
  return null;
}

/** Removes sound tags such as "[music]" or "(laughs)" that speech-to-text adds for non-speech. */
export function cleanSpeech(text: string): string {
  const cleaned = text.replace(/\[[^\]]*\]|\([^)]*\)/g, ' ').replace(/\s+/g, ' ').trim();
  return /\p{L}/u.test(cleaned) ? cleaned : '';
}
