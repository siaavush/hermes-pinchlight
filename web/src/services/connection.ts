/** `parts` holds where each sentence begins when a clip has several. `cue` marks "still working", not an answer. */
export type SpeechClip = {audio: string; sentence?: string; start?: number; parts?: number[]; cue?: boolean};
export type Turn = {question: string; answer: string};
/** The turn Hermes works on: what it is doing, whether it already writes its answer, and for how long. */
export type CurrentTurn = Turn & {label: string; writing: boolean; seconds: number};
export const MEDIA_TAG = /MEDIA:(\S+)/g;

export type ServerMessage =
  | {type: 'hello'; session: string; busy: boolean; epoch?: string; latest?: number; turns?: Turn[]; current?: CurrentTurn}
  | {type: 'ping'}
  | {type: 'session'; session: string}
  | {type: 'question'; text: string; new: boolean}
  | ({type: 'speak'} & SpeechClip)
  | {type: 'replay'; id: number; clips: SpeechClip[]}
  | {type: 'status'; phase: 'idle' | 'thinking' | 'tool'; label?: string}
  | {type: 'delta'; text: string}
  | {type: 'final'; text: string; audio: string | null; sentence?: string; start?: number; parts?: number[]; repeat?: boolean}
  | {type: 'error'; message: string}
  | {type: 'approval'; id: string; description: string; command: string; blocked: string | null}
  | {type: 'approval_over'; id: string}
  | {type: 'request'; id: string; kind: 'photo' | 'clip' | 'location' | 'card' | 'confirm'; args: Record<string, any>}
  | {type: 'cancel'; id: string}
  | {type: 'reset'; session?: string; reason?: string};

export type ClientMessage =
  | {type: 'ask'; text: string; images?: string[]; add?: boolean}
  | {type: 'approval'; id: string; choice: string}
  | {type: 'reply'; id: string; ok: boolean; result?: unknown; error?: string}
  | {type: 'stop'}
  | {type: 'reset'}
  | {type: 'replay'; id: number; text: string};

/** The server pings every 25 s; this long without any message means the connection is dead. */
const STALE_MS = 60_000;

/** The server closes with this when the wearer signed this device out. */
const SIGNED_OUT = 4001;

/** Shows the sign-in page when this device is no longer signed in. A refused WebSocket does not say why. */
function checkSignedIn() {
  fetch('/index.html', {method: 'HEAD', cache: 'no-store'})
    .then(response => response.status === 401 && location.reload())
    .catch(() => undefined);
}

export class Connection {
  private socket: WebSocket | null = null;
  private retry = 0;
  private closed = false;
  private timer: number | undefined;
  private waiters: Array<(open: boolean) => void> = [];
  /** Server run and last numbered message seen, so a reconnect gets only what was missed. */
  private epoch = '';
  private lastSeq = 0;
  private lastSeen = 0;
  private watchdog: number | undefined;
  /** Open and caught up: the hello and any missed messages after it are handled. */
  private synced = false;

  constructor(
    private readonly onMessage: (message: ServerMessage) => void,
    private readonly onConnection: (connected: boolean) => void,
  ) {}

  connect() {
    this.closed = false;
    const after = this.lastSeq;
    const resume = this.epoch ? `?epoch=${encodeURIComponent(this.epoch)}&after=${after}` : '';
    const url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws${resume}`;
    const socket = new WebSocket(url);
    this.socket = socket;
    this.synced = false;
    let catchUpTo: number | undefined;
    let opened = false;
    socket.onopen = () => {
      opened = true;
      this.retry = 0;
      this.lastSeen = Date.now();
      window.clearInterval(this.watchdog);
      this.watchdog = window.setInterval(() => this.checkAlive(), 10_000);
      this.onConnection(true);
    };
    socket.onmessage = event => {
      this.lastSeen = Date.now();
      let message: ServerMessage & {seq?: unknown};
      try {
        message = JSON.parse(String(event.data));
      } catch {
        return;
      }
      if (message.type === 'hello') {
        // The server resends what we missed right after hello; wait for it before new questions go out.
        catchUpTo = message.latest ?? 0;
        if (message.epoch !== this.epoch) {
          // A fresh server (or our first connection): nothing earlier to catch up on.
          this.epoch = message.epoch ?? '';
          this.lastSeq = catchUpTo;
        }
      }
      if (typeof message.seq === 'number') {
        if (message.seq <= this.lastSeq) return;
        this.lastSeq = message.seq;
      }
      if (message.type === 'ping') {
        // The hub queues all retained frames before its first ping. No frames means the gap expired.
        if (catchUpTo === undefined || this.lastSeq !== after) return;
        this.lastSeq = catchUpTo;
      } else this.onMessage(message);
      if (catchUpTo !== undefined && this.lastSeq >= catchUpTo && socket.readyState === WebSocket.OPEN) {
        catchUpTo = undefined;
        this.synced = true;
        this.flush(true);
      }
    };
    socket.onclose = event => {
      if (!this.closed && (!opened || event.code === SIGNED_OUT)) checkSignedIn();
      this.lost(socket, event.code);
    };
  }

  /** Drops a connection that has gone silent; the reconnect resends what it missed. */
  checkAlive() {
    const socket = this.socket;
    // Only a legacy hello without an epoch allows silence. Missing hello is a dead link too.
    if (socket?.readyState !== WebSocket.OPEN || (this.synced && !this.epoch) || Date.now() - this.lastSeen < STALE_MS) return;
    socket.onclose = null;
    socket.onmessage = null;
    socket.close();
    this.lost(socket, 1006);
  }

  private lost(socket: WebSocket, code: number) {
    if (this.socket !== socket) return;
    this.socket = null;
    this.synced = false;
    window.clearInterval(this.watchdog);
    this.onConnection(false);
    if (this.closed || code === 4000) return;
    const delay = Math.min(15_000, 500 * 2 ** this.retry++);
    this.timer = window.setTimeout(() => this.connect(), delay);
  }

  /** Reconnect now instead of waiting out the backoff. */
  retryNow() {
    if (this.closed || this.socket) return;
    window.clearTimeout(this.timer);
    this.retry = 0;
    this.connect();
  }

  /** Resolves true once the socket is open and caught up, reconnecting right away if needed; false after `ms`. */
  waitOpen(ms: number) {
    if (this.synced && this.socket?.readyState === WebSocket.OPEN) return Promise.resolve(true);
    if (this.closed) return Promise.resolve(false);
    return new Promise<boolean>(resolve => {
      const timer = window.setTimeout(() => {
        this.waiters = this.waiters.filter(waiter => waiter !== done);
        resolve(false);
      }, ms);
      const done = (open: boolean) => {
        window.clearTimeout(timer);
        resolve(open);
      };
      this.waiters.push(done);
      this.retryNow();
    });
  }

  private flush(open: boolean) {
    const waiters = this.waiters;
    this.waiters = [];
    for (const waiter of waiters) waiter(open);
  }

  send(message: ClientMessage) {
    if (this.socket?.readyState !== WebSocket.OPEN) return false;
    if (!this.synced && (message.type === 'ask' || message.type === 'replay')) return false;
    this.socket.send(JSON.stringify(message));
    return true;
  }

  close() {
    this.closed = true;
    window.clearTimeout(this.timer);
    window.clearInterval(this.watchdog);
    this.synced = false;
    this.flush(false);
    this.socket?.close();
    this.socket = null;
  }
}
