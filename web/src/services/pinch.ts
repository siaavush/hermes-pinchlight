/**
 * Tap to talk from an index pinch. The glasses deliver a pinch as Enter. Only a short pinch counts:
 * anything held (including the Neural Band volume gesture, pinch + twist) is ignored.
 *
 * A tap is decided on keyup, or after TAP_WAIT_MS when the glasses send no keyup. Auto-repeat keydowns
 * mark the pinch as held. Three taps within TRIPLE_GAP_MS of each other are a triple pinch; the 2nd tap
 * of a burst is swallowed so it cannot stop what the 1st started.
 */
type Options = {
  /** True when this keydown is for us (focus is not on another button or a text field). */
  owns: (event: KeyboardEvent) => boolean;
  tap: () => void;
  /** A tap decided without keyup turned out to be a hold: undo it. */
  held: () => void;
  triple: () => void;
  log?: (line: string) => void;
  target?: Pick<Window, 'addEventListener' | 'removeEventListener'>;
  now?: () => number;
};

/** Keydowns closer than this are auto-repeat of one held pinch. */
const REPEAT_GAP_MS = 200;
/** A pinch held at least this long is a hold, not a tap. */
export const HOLD_MS = 350;
/** With no keyup, decide it was a tap after this long without repeats. */
export const TAP_WAIT_MS = 450;
/** Max gap between the pinches of a triple pinch. */
export const TRIPLE_GAP_MS = 550;

export const isEnter = (event: KeyboardEvent) =>
  event.key === 'Enter' || event.code === 'Enter' || event.code === 'NumpadEnter' || event.keyCode === 13;

export function listenForPinch({owns, tap, held, triple, log, target = window, now = () => performance.now()}: Options) {
  let lastDown = -Infinity;
  let lastFresh = -Infinity;
  let taps = 0;
  /** The pinch being classified: when it went down, and whether it is the first of a burst. */
  let pending: {at: number; first: boolean} | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  /** When the last tap was decided by the timer, so a late keyup or repeat can still reveal a hold. */
  let guessed: number | null = null;
  const undo = (why: string) => {
    guessed = null;
    log?.(`undo tap: ${why}`);
    held();
  };

  const settle = (why: string) => {
    clearTimeout(timer);
    const current = pending;
    pending = null;
    if (!current) return;
    if (!current.first) return void log?.(`skip: ${why}`);
    if (why === 'no keyup') guessed = current.at;
    log?.(`tap: ${why}`);
    tap();
  };
  const drop = (why: string) => {
    clearTimeout(timer);
    if (pending) log?.(`hold ignored: ${why}`);
    pending = null;
  };
  const describe = (event: KeyboardEvent) => {
    const element = event.target instanceof Element ? event.target : null;
    const label = element?.getAttribute('aria-label') ?? element?.getAttribute('role') ?? '';
    const where = element ? `${element.tagName.toLowerCase()}${label ? `[${label.slice(0, 14)}]` : ''}` : 'doc';
    return `${event.type} ${event.key || '?'}/${event.code || '?'}/${event.keyCode} r${event.repeat ? 1 : 0} ${where}`;
  };

  const down = (event: KeyboardEvent) => {
    log?.(describe(event));
    if (!isEnter(event)) return;
    const at = now();
    const gap = at - lastDown;
    lastDown = at;
    if (event.repeat || gap < REPEAT_GAP_MS) {
      if (guessed !== null) undo('repeats');
      else if (pending && at - pending.at >= HOLD_MS) drop('repeats');
      else if (pending) clearTimeout(timer);
      return;
    }
    if (!owns(event)) return;
    guessed = null;
    settle('next pinch');
    taps = at - lastFresh < TRIPLE_GAP_MS ? taps + 1 : 1;
    lastFresh = at;
    if (taps >= 3) {
      taps = 0;
      log?.('triple pinch');
      triple();
      return;
    }
    pending = {at, first: taps === 1};
    timer = setTimeout(() => settle('no keyup'), TAP_WAIT_MS);
  };
  const up = (event: KeyboardEvent) => {
    log?.(describe(event));
    if (!isEnter(event)) return;
    if (guessed !== null) {
      if (now() - guessed >= HOLD_MS) undo('long keyup');
      guessed = null;
      return;
    }
    if (!pending) return;
    if (now() - pending.at < HOLD_MS) settle('keyup');
    else drop('long keyup');
  };

  target.addEventListener('keydown', down, true);
  target.addEventListener('keyup', up, true);
  return () => {
    clearTimeout(timer);
    target.removeEventListener('keydown', down, true);
    target.removeEventListener('keyup', up, true);
  };
}
