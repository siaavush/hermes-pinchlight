import {Toast} from '@wearables-ui-toolkit/mrbd';
import {useCallback, useEffect, useRef, useState} from 'react';
import {captureClip, CaptureError, capturePhoto, getLocation, stopAllStreams} from './services/capture';
import {MEDIA_TAG, Connection, type ServerMessage, type SpeechClip, type Turn} from './services/connection';
import {recordUtterance, Speaker, transcribe, type Recording} from './services/voice';
import {cleanSpeech, detectIntent} from './services/intent';
import {registerWebMcp, report} from './services/webmcp';
import {playReadyChime, playSentChime} from './services/earcon';

export type Phase = 'idle' | 'listening' | 'transcribing' | 'working' | 'answer' | 'error';

/** Length of a clip you ask for by voice ("record a video…"). */
const CLIP_SECONDS = 5;
/** Shorter sounds (a cough, a click) are not treated as a question. */
const MIN_SPEECH_MS = 300;
// Meta AI gives a WebMCP tool 10 s; leave room to reply.
const WEBMCP_CONNECT_MS = 5000;
/** A short drop reconnects on its own; only a longer one shows "Connecting to Hermes". */
const OFFLINE_GRACE_MS = 4000;
/** How long a question waits for a dropped connection to come back. */
const ASK_CONNECT_MS = 8000;
/** After this long without a word, a chime says the answer is here. */
const SLOW_ANSWER_MS = 10_000;

type CameraRequest = {id: string; kind: 'photo' | 'clip'; seconds: number};

export type AssistantState = Turn & {
  connected: boolean;
  phase: Phase;
  label: string;
  past: Turn[];
  active: SpeechClip | null;
  speechOffset: number;
  busy: boolean;
  speaking: boolean;
  /** The microphone is open right now. */
  mic: boolean;
  error: string;
  card: {title: string; body: string} | null;
  approval: {id: string; description: string; command: string; blocked: string | null} | null;
  confirm: {id: string; question: string} | null;
  camera: CameraRequest | null;
  preview: string | null;
  /** Live camera feed while a clip records. */
  live: MediaStream | null;
  typing: boolean;
};

const INITIAL: AssistantState = {
  connected: false,
  phase: 'idle',
  label: '',
  question: '',
  answer: '',
  past: [],
  active: null,
  speechOffset: 0,
  busy: false,
  speaking: false,
  mic: false,
  error: '',
  card: null,
  approval: null,
  confirm: null,
  camera: null,
  preview: null,
  live: null,
  typing: false,
};

const newQuestion = (s: AssistantState, question: string): Partial<AssistantState> => ({
  past: s.answer ? [...s.past, {question: s.question, answer: s.answer}] : s.past,
  question, answer: '', speechOffset: 0, card: null, preview: null, error: '', typing: false, phase: 'working',
});

/** What the screen goes back to when listening ends without a new question. */
const rest = (s: AssistantState): Phase => (s.error ? 'error' : s.answer ? 'answer' : s.busy ? 'working' : 'idle');

export function useAssistant() {
  const [state, setState] = useState(INITIAL);
  const update = useCallback((patch: Partial<AssistantState> | ((s: AssistantState) => Partial<AssistantState>)) => {
    setState(current => ({...current, ...(typeof patch === 'function' ? patch(current) : patch)}));
  }, []);

  const link = useRef<Connection | null>(null);
  /** The newest question's answer, for the chime and the server log: what the wearer got, and when. */
  const delivery = useRef({asked: 0, heard: 0, chime: false, arrived: false, shown: false, played: false});
  const sinceAsked = () => `${Math.round((Date.now() - delivery.current.asked) / 1000)} s after the question`;
  const speaker = useRef(
    new Speaker(
      (speaking, active) => update({speaking, active}),
      (clip, played) => {
        const now = delivery.current;
        if (clip.cue || !now.asked || now.played) return;
        now.played = played;
        report(played ? 'answer heard' : 'answer audio failed', sinceAsked());
      },
    ),
  );
  /** The turn that is listening or being transcribed, or 0. Hermes stays quiet meanwhile. */
  const hearing = useRef(0);
  /** Speech that arrived while listening. */
  const unheard = useRef<SpeechClip[]>([]);
  /** The wearer pinched to silence the answer Hermes is giving. Its text still appears. */
  const quiet = useRef(false);
  /** Hermes is writing its answer, so new words start a new question instead of adding to the work. */
  const writing = useRef(false);
  /** Chimes for an answer that took long and notes that it was shown, once the app is visible. */
  const presentAnswer = useCallback(() => {
    const now = delivery.current;
    if (document.visibilityState === 'hidden') return;
    if (!hearing.current) {
      if (now.chime) playReadyChime();
      now.chime = false;
    }
    if (now.arrived && !now.shown) {
      now.shown = true;
      report('answer shown', sinceAsked());
    }
  }, []);
  /** Text or speech of the answer arrived. */
  const answerCame = useCallback((complete: boolean) => {
    const now = delivery.current;
    if (!now.asked) return;
    if (Date.now() - now.heard >= SLOW_ANSWER_MS) now.chime = true;
    now.heard = Date.now();
    now.arrived ||= complete;
    presentAnswer();
  }, [presentAnswer]);
  const replay = useRef(0);
  const follow = useRef(true);
  const [selected, setSelected] = useState<number | null>(null);
  const browsing = useRef(false);

  const select = useCallback((index: number | null) => {
    replay.current++;
    speaker.current.stop();
    follow.current = true;
    browsing.current = index !== null;
    setSelected(index);
  }, []);

  const beginQuestion = useCallback((question: string) => {
    select(null);
    hearing.current = 0;
    unheard.current = [];
    quiet.current = writing.current = false;
    delivery.current.chime = false;
    update(s => newQuestion(s, question));
  }, [select, update]);
  const recording = useRef<Recording | null>(null);
  const levelSink = useRef<((level: number) => void) | null>(null);
  const opening = useRef(false);
  const stopWhenOpen = useRef(false);
  const discardWhenOpen = useRef(false);
  /** Bumped for each new question, New conversation and Stop, so late results of an older one are dropped. */
  const turn = useRef(0);
  /** Ignores the rest of an old run: from stopping it until the server has the next question. */
  const muted = useRef<false | 'stopped' | 'asked'>(false);
  const session = useRef('');
  const connected = useRef(false);
  const offlineTimer = useRef<number | undefined>(undefined);
  /** A Stop that could not be sent while offline; it goes out on reconnect unless a new question replaces it. */
  const pendingStop = useRef(false);
  const capturing = () => Boolean(recording.current || opening.current);
  const busy = useRef(false);
  busy.current = state.busy;

  /** Listening is over and nothing new was asked: show and say what Hermes did meanwhile. */
  const carryOn = useCallback(() => {
    hearing.current = 0;
    update(s => ({phase: rest(s), label: s.busy ? s.label : ''}));
    const clips = unheard.current;
    unheard.current = [];
    for (const clip of clips) speaker.current.enqueue(clip);
    presentAnswer();
  }, [presentAnswer, update]);

  const ask = useCallback(
    async (text: string, images?: string[]) => {
      const mine = ++turn.current;
      recording.current?.cancel();
      const connection = link.current;
      if (busy.current && !writing.current && !muted.current && !images) {
        // Hermes is still working, so it takes these words into account. The server says how the question now reads.
        const addition = {type: 'ask', text, add: true} as const;
        select(null);
        update({typing: false});
        carryOn();
        const added = connection?.send(addition) || ((await connection?.waitOpen(ASK_CONNECT_MS)) && turn.current === mine && connection?.send(addition));
        if (added) {
          playSentChime();
          delivery.current.heard = Date.now();
        } else if (turn.current === mine) Toast.show('Hermes is not connected.');
        return Boolean(added);
      }
      const replacing = busy.current || muted.current;
      beginQuestion(text);
      muted.current = replacing && 'asked';
      const message = {type: 'ask', text, images} as const;
      let sent = connection?.send(message) ?? false;
      if (!sent && connection) {
        // The server stops the old run when this question arrives; ignore its catch-up meanwhile.
        pendingStop.current = false;
        muted.current = 'stopped';
        update({label: 'Reconnecting'});
        sent = (await connection.waitOpen(ASK_CONNECT_MS)) && turn.current === mine && connection.send(message);
        if (sent) {
          speaker.current.stop();
          muted.current = 'asked';
        }
      }
      if (!sent) {
        if (turn.current === mine) update({phase: 'error', error: 'Hermes is not connected.', speaking: false, busy: false});
        return false;
      }
      playSentChime();
      delivery.current = {asked: Date.now(), heard: Date.now(), chime: false, arrived: false, shown: false, played: false};
      update({
        phase: 'working',
        label: 'Thinking',
        busy: true,
        preview: images?.at(-1) ?? null,
        approval: null,
      });
      return true;
    },
    [beginQuestion, carryOn, select, update],
  );

  const reply = (id: string, ok: boolean, payload: {result?: unknown; error?: string}) =>
    link.current?.send({type: 'reply', id, ok, ...payload});

  const fulfilCamera = useCallback(
    async (request: CameraRequest, fromGesture: boolean) => {
      try {
        update({label: request.kind === 'photo' ? 'Taking a photo' : 'Recording'});
        const frames = request.kind === 'photo' ? [await capturePhoto()] : await captureClip(request.seconds, live => update({live}));
        const result = request.kind === 'photo' ? {dataUrl: frames[0]} : {frames};
        reply(request.id, true, {result});
        update({camera: null, label: 'Thinking', preview: frames.at(-1) ?? null});
      } catch (error) {
        if (error instanceof CaptureError && error.needsGesture && !fromGesture) {
          update({camera: request});
          return;
        }
        reply(request.id, false, {error: error instanceof Error ? error.message : 'Camera failed.'});
        update({camera: null});
      }
    },
    [update],
  );

  const startOver = useCallback(() => {
    turn.current++;
    beginQuestion('');
    muted.current = false;
    update(s => ({...INITIAL, connected: true, mic: s.mic}));
    Toast.show('New conversation');
  }, [beginQuestion, update]);

  /** Speaks a clip now, or after listening. */
  const say = useCallback((clip: SpeechClip) => {
    if (browsing.current || quiet.current) return;
    if (!hearing.current) speaker.current.enqueue(clip);
    else if (!clip.cue) unheard.current.push(clip);
  }, []);

  const onMessage = useCallback(
    (message: ServerMessage) => {
      switch (message.type) {
        case 'hello': {
          const known = session.current;
          session.current = message.session;
          if (known && known !== message.session) startOver();
          // A freshly opened app shows this session's turns, the latest on screen. Nothing is spoken.
          const {turns, current} = message;
          // Nothing missed will follow, so do not wait for it.
          if (turns && muted.current === 'asked') muted.current = false;
          if (current && !muted.current) {
            writing.current = current.writing;
            const asked = Date.now() - current.seconds * 1000;
            delivery.current = {asked, heard: Date.now(), chime: false, arrived: false, shown: false, played: false};
          }
          if (known === message.session && turns && (turns.length || current) && !hearing.current && !muted.current) {
            // Away for so long that the missed messages are gone.
            select(null);
            const all = current ? [...turns, current] : turns;
            const {question, answer} = all[all.length - 1];
            update({past: all.slice(0, -1), question, answer, speechOffset: 0, error: '', card: null});
          }
          if (!known && turns) {
            update(s => {
              if (s.question) return {past: [...turns, ...(current?.answer ? [current] : []), ...s.past]};
              const all = current ? [...turns, current] : turns;
              const last = all.at(-1);
              if (!last) return {};
              const {question, answer} = last;
              return {past: all.slice(0, -1), question, answer, phase: s.phase === 'idle' && answer ? 'answer' : s.phase};
            });
          }
          if (muted.current) update({busy: message.busy});
          else {
            update(s => ({
              busy: message.busy,
              label: message.busy ? current?.label || s.label : s.label,
              phase: hearing.current ? s.phase : message.busy || s.phase === 'working' ? rest({...s, busy: message.busy}) : s.phase,
            }));
          }
          return;
        }
        case 'question':
          muted.current = false;
          if (message.new) {
            // Usually it is on screen already. Words that came too late for a turn become a question here.
            update(s => (s.question === message.text && !s.answer ? {} : {...newQuestion(s, message.text), phase: hearing.current ? s.phase : 'working'}));
            delivery.current = {asked: Date.now(), heard: Date.now(), chime: false, arrived: false, shown: false, played: false};
            quiet.current = writing.current = false;
          } else update({question: message.text});
          return;
        case 'session':
          if (session.current !== message.session) {
            select(null);
            update({past: []});
          }
          session.current = message.session;
          return;
        case 'replay':
          if (message.id !== replay.current || hearing.current) return;
          if (!message.clips.length) Toast.show('No audio available');
          update({speechOffset: 0});
          for (const clip of message.clips) speaker.current.enqueue(clip);
          return;
        case 'speak':
          if (muted.current) return;
          if (!message.cue) answerCame(false);
          say(message);
          return;
        case 'status':
          if (message.phase === 'idle') {
            if (muted.current === 'stopped') return;
            muted.current = false;
            update(s => {
              const now = {...s, busy: false, label: '', approval: null};
              return {...now, phase: hearing.current ? s.phase : rest(now)};
            });
          } else if (!muted.current) {
            // Whatever comes after this is not the answer the wearer silenced.
            quiet.current = writing.current = false;
            const label = message.label ?? 'Thinking';
            update(s => ({busy: true, label, error: '', phase: hearing.current ? s.phase : rest({...s, busy: true, error: ''})}));
          }
          return;
        case 'delta':
          if (muted.current) return;
          answerCame(false);
          writing.current ||= Boolean(message.text.trim());
          update(s => ({answer: s.answer + message.text, phase: hearing.current ? s.phase : 'answer'}));
          return;
        case 'final':
          if (muted.current && !message.repeat) {
            report('answer not shown', 'stopped');
            return;
          }
          muted.current = writing.current = false;
          answerCame(true);
          update(s => {
            const last = s.past.at(-1);
            // A spoken "repeat that" reuses the question we just archived.
            const repeat = message.repeat && last?.answer === message.text;
            // Hermes can omit a tool preamble from the final text. Clips still use streamed offsets.
            const streamed = s.answer.replace(MEDIA_TAG, '');
            const final = message.text.replace(MEDIA_TAG, '');
            return {
              ...(repeat ? {question: last.question, past: s.past.slice(0, -1)} : {}),
              speechOffset: !message.audio && streamed.endsWith(final) ? streamed.length - final.length : 0,
              answer: message.text, phase: hearing.current ? s.phase : 'answer', busy: false, label: '', approval: null,
            };
          });
          if (message.audio) {
            say({audio: message.audio, sentence: message.sentence ?? message.text, start: message.start, parts: message.parts});
          }
          return;
        case 'error':
          if (muted.current === 'stopped') return;
          muted.current = writing.current = false;
          if (!browsing.current) speaker.current.stop();
          update(s => ({phase: hearing.current ? s.phase : 'error', error: message.message, busy: false, approval: null}));
          return;
        case 'approval':
          update({approval: {id: message.id, description: message.description, command: message.command, blocked: message.blocked}});
          return;
        case 'approval_over':
          update(s => (s.approval?.id === message.id ? {approval: null} : {}));
          return;
        case 'request': {
          const {id, kind, args} = message;
          if (kind === 'photo' || kind === 'clip') {
            void fulfilCamera({id, kind, seconds: Number(args.seconds ?? 3)}, false);
          } else if (kind === 'location') {
            update({label: 'Checking location'});
            getLocation().then(
              result => reply(id, true, {result}),
              error => reply(id, false, {error: error.message}),
            );
          } else if (kind === 'card') {
            update({card: {title: String(args.title ?? ''), body: String(args.body ?? '')}});
            reply(id, true, {result: {shown: true}});
          } else if (kind === 'confirm') {
            update({confirm: {id, question: String(args.question ?? 'Continue?')}});
          }
          return;
        }
        case 'cancel':
          update(s => ({
            camera: s.camera?.id === message.id ? null : s.camera,
            confirm: s.confirm?.id === message.id ? null : s.confirm,
          }));
          return;
        case 'reset':
          if (message.session) session.current = message.session;
          startOver();
          return;
      }
    },
    [answerCame, fulfilCamera, say, select, startOver, update],
  );

  /** Stops Hermes's work, because something else is asked. */
  const interrupt = useCallback(() => {
    muted.current = 'stopped';
    speaker.current.stop();
    if (!link.current?.send({type: 'stop'})) pendingStop.current = true;
    update({speaking: false, busy: false, label: '', approval: null});
  }, [update]);

  const lookAndAsk = useCallback(
    async (text: string, kind: 'photo' | 'clip') => {
      // Words added to running work cannot carry a photo, so this is a new question.
      if (busy.current) interrupt();
      beginQuestion(text);
      const mine = turn.current;
      update({label: kind === 'photo' ? 'Taking a photo' : 'Recording'});
      let shots: string[] = [];
      try {
        shots = kind === 'photo' ? [await capturePhoto()] : await captureClip(CLIP_SECONDS, live => update({live}));
      } catch {
        // Hermes can still ask for the camera through its glasses tool.
      }
      if (turn.current === mine) await ask(text, shots.length ? shots : undefined);
    },
    [ask, beginQuestion, interrupt, update],
  );

  const dispatch = useCallback(
    async (text: string) => {
      const intent = detectIntent(text);
      if (intent === 'type') {
        carryOn();
        update({typing: true});
      } else if (intent) await lookAndAsk(text, intent);
      else await ask(text);
    },
    [ask, carryOn, lookAndAsk, update],
  );

  /**
   * Records one question. Trailing silence or another pinch ends it. Hermes goes on with its work meanwhile.
   */
  const capture = useCallback(
    async () => {
      const mine = ++turn.current;
      const stale = () => turn.current !== mine;
      const nothingSaid = (why: string) => {
        Toast.show(busy.current ? 'Still working' : why);
        carryOn();
      };
      select(null);
      hearing.current = mine;
      update(s => ({phase: 'listening', label: s.busy ? s.label : 'Listening', error: '', speaking: false, card: null, typing: false}));
      try {
        opening.current = true;
        stopWhenOpen.current = false;
        discardWhenOpen.current = false;
        const take = await recordUtterance({onLevel: level => levelSink.current?.(level), minSpeechMs: MIN_SPEECH_MS}).finally(() => {
          opening.current = false;
        });
        recording.current = take;
        update({mic: true});
        void take.done.then(() => update({mic: false}));
        if (stopWhenOpen.current) {
          if (discardWhenOpen.current) take.cancel();
          else take.stop();
        }
        const audio = await take.done;
        recording.current = null;
        if (stale()) return;
        if (!audio) {
          nothingSaid("Didn't catch that");
          return;
        }
        update(s => ({phase: 'transcribing', label: s.busy ? s.label : 'Transcribing'}));
        const text = cleanSpeech(await transcribe(audio));
        if (stale()) return;
        if (!text) {
          nothingSaid("Didn't catch that");
          return;
        }
        await dispatch(text);
      } catch (error) {
        recording.current = null;
        if (stale()) return;
        const why = error instanceof Error ? error.message : 'Microphone failed.';
        if (busy.current) Toast.show(why);
        else update({error: why});
        carryOn();
      }
    },
    [carryOn, dispatch, select, update],
  );

  /** Start listening, or send what was said so far. */
  const listen = useCallback(async () => {
    if (recording.current) {
      recording.current.stop();
      return;
    }
    if (opening.current) {
      stopWhenOpen.current = true;
      return;
    }
    await capture();
  }, [capture]);

  const reconnect = useCallback(() => {
    link.current?.close();
    link.current?.connect();
  }, []);

  /** Pinch: silence Hermes and listen, or send what was said so far. Only words change what Hermes works on. */
  const tap = useCallback(() => {
    if (capturing()) {
      void listen();
      return;
    }
    // Recording does not need the connection; the question waits for it to come back.
    if (!connected.current) link.current?.retryNow();
    // What was being read stays silent. Anything Hermes says after more work is new.
    if (speaker.current.playing && (writing.current || !busy.current)) quiet.current = true;
    void capture();
  }, [capture, listen]);

  /** Drop whatever is being recorded or transcribed, without sending it. */
  const cancel = useCallback(() => {
    turn.current++;
    if (hearing.current) carryOn();
    if (recording.current) recording.current.cancel();
    else if (opening.current) {
      stopWhenOpen.current = true;
      discardWhenOpen.current = true;
    }
  }, [carryOn]);

  const setTyping = useCallback((typing: boolean) => update({typing}), [update]);

  const index = selected ?? state.past.length;
  const previous = state.past[index];
  const shown: AssistantState = previous
    ? {...state, ...previous, phase: 'answer', busy: false, preview: null, card: null, speechOffset: 0}
    : state;

  const browse = useCallback((step: number) => {
    const next = index + step;
    if (next < 0 || next > state.past.length) return;
    select(next === state.past.length ? null : next);
  }, [index, select, state.past.length]);

  /** Reads the selected answer without changing the live turn. */
  const readAloud = useCallback(async () => {
    const mine = turn.current;
    const id = ++replay.current;
    const connection = link.current;
    // Tapped during a short drop: send once back, unless a new question or Stop came first.
    if (!connection || !(await connection.waitOpen(ASK_CONNECT_MS)) || turn.current !== mine || replay.current !== id) return;
    follow.current = true;
    // The text on screen lets a restarted server, which lost its last answer, still read it.
    connection.send({type: 'replay', id, text: shown.answer});
  }, [shown.answer]);

  const approve = useCallback(
    (id: string, yes: boolean) => {
      link.current?.send({type: 'approval', id, choice: yes ? 'once' : 'deny'});
      update({approval: null});
    },
    [update],
  );

  const answerConfirm = useCallback(
    (yes: boolean) => {
      setState(s => {
        if (s.confirm) reply(s.confirm.id, true, {result: {confirmed: yes}});
        return {...s, confirm: null};
      });
    },
    [],
  );

  const takePhotoForHermes = useCallback(
    (take: boolean) => {
      setState(s => {
        if (s.camera) {
          if (take) void fulfilCamera(s.camera, true);
          else reply(s.camera.id, false, {error: 'The wearer cancelled the photo.'});
        }
        return {...s, camera: take ? s.camera : null};
      });
    },
    [fulfilCamera],
  );

  const reset = useCallback(async () => {
    cancel();
    select(null);
    const mine = turn.current;
    const previous = session.current;
    const connection = link.current;
    const ready = await connection?.waitOpen(ASK_CONNECT_MS);
    // Only the server's reset message clears history. Never reset over a newer question.
    if (turn.current !== mine || (previous && session.current !== previous)) return;
    if (!ready || !connection?.send({type: 'reset'})) Toast.show('Could not reset. Try again.');
  }, [cancel, select]);

  useEffect(() => {
    const connection = new Connection(
      message => onMessage(message),
      isConnected => {
        connected.current = isConnected;
        if (!isConnected) {
          // Started once per drop, so failed retries do not push the notice back.
          offlineTimer.current ??= window.setTimeout(() => update({connected: false}), OFFLINE_GRACE_MS);
          return;
        }
        window.clearTimeout(offlineTimer.current);
        offlineTimer.current = undefined;
        if (pendingStop.current) pendingStop.current = !connection.send({type: 'stop'});
        update({connected: true});
      },
    );
    link.current = connection;
    connection.connect();
    const unregister = registerWebMcp(async prompt => {
      // Cancel a replay already waiting ahead of this request on the same connection.
      turn.current++;
      return (await connection.waitOpen(WEBMCP_CONNECT_MS)) && ask(prompt);
    });

    const onHide = () => {
      report(document.visibilityState);
      if (document.visibilityState === 'hidden') {
        recording.current?.cancel();
        stopAllStreams();
        speaker.current.hold();
      } else {
        connection.checkAlive();
        if (!connected.current) connection.retryNow();
        presentAnswer();
        speaker.current.resume();
      }
    };
    const onPageHide = () => {
      recording.current?.cancel();
      stopAllStreams();
    };
    document.addEventListener('visibilitychange', onHide);
    window.addEventListener('pagehide', onPageHide);
    return () => {
      document.removeEventListener('visibilitychange', onHide);
      window.removeEventListener('pagehide', onPageHide);
      unregister();
      window.clearTimeout(offlineTimer.current);
      connection.close();
      recording.current?.cancel();
      stopAllStreams();
      speaker.current.stop();
    };
  }, [ask, onMessage, presentAnswer, update]);

  return {state: shown, index, browse, follow, ask, tap, cancel, approve, answerConfirm, takePhotoForHermes, reset, reconnect, setTyping, readAloud, levelSink};
}
