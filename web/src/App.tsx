import {
  App as WearablesApp,
  Button,
  ButtonRail,
  IndeterminateLoader,
  IndeterminateLoaderSize,
  InputTextView,
  Page,
  ScrollView,
  TextAppearance,
  TextColor,
  TextStyle,
  TextView,
} from '@wearables-ui-toolkit/mrbd';
import {useCallback, useEffect, useLayoutEffect, useRef, type ReactNode, type RefObject} from 'react';
import {Goo, type GooMode} from './Goo';
import {direction} from './services/direction';
import {listenForPinch} from './services/pinch';
import {MEDIA_TAG} from './services/connection';
import {useKeyLog} from './useKeyLog';
import {useAssistant, type AssistantState} from './useAssistant';

const CONTROLS = 'button, [role="button"], [role="switch"], [role="radio"], [role="slider"], [role="menuitem"], input, textarea, a[href]';

/** A pinch talks unless focus is on a real control other than the goo (a scroll area or the page doesn't count). */
function onOtherControl(target: EventTarget | null) {
  if (!(target instanceof Element) || target.closest('.goo-slot')) return false;
  return Boolean(target.closest(CONTROLS));
}

function describeTarget(target: EventTarget | null) {
  if (!(target instanceof Element)) return 'win';
  const label = target.getAttribute('aria-label') ?? target.getAttribute('role') ?? '';
  return `${target.tagName.toLowerCase()}${label ? `[${label.slice(0, 14)}]` : ''}`;
}

function Status({state, follow, scroller}: {state: AssistantState; follow: RefObject<boolean>; scroller: RefObject<HTMLDivElement | null>}) {
  if (!state.connected) {
    return (
      <>
        <TextView as="p" textStyle={TextStyle.BODY2_EMPHASIZED}>Connecting to Hermes</TextView>
        <TextView as="p" textStyle={TextStyle.META1} textColor={TextColor.SECONDARY}>
          Check that the gateway is running if this does not clear.
        </TextView>
      </>
    );
  }
  if (state.camera) {
    return (
      <>
        <TextView as="p" textStyle={TextStyle.BODY2_EMPHASIZED}>Hermes wants to see</TextView>
        <TextView as="p" textStyle={TextStyle.BODY2}>
          {state.camera.kind === 'photo' ? 'Take a photo for Hermes?' : 'Record a short clip for Hermes?'}
        </TextView>
      </>
    );
  }
  if (state.confirm) {
    return (
      <>
        <TextView as="p" textStyle={TextStyle.BODY2_EMPHASIZED}>Hermes asks</TextView>
        <TextView as="p" dir={direction(state.confirm.question)} textStyle={TextStyle.BODY2}>{state.confirm.question}</TextView>
      </>
    );
  }
  if (state.approval) {
    return (
      <>
        <TextView as="p" textStyle={TextStyle.BODY2_EMPHASIZED}>Approve this action?</TextView>
        <TextView as="p" dir={direction(state.approval.description)} textStyle={TextStyle.BODY2}>{state.approval.description}</TextView>
        {state.approval.command ? (
          <TextView as="p" textStyle={TextStyle.META1} textColor={TextColor.SECONDARY}>
            {state.approval.command}
          </TextView>
        ) : null}
      </>
    );
  }
  return (
    <>
      {state.live ? (
        <LiveView stream={state.live} />
      ) : state.preview ? (
        <img className="capture-preview" src={state.preview} alt="Captured photo sent to Hermes" />
      ) : null}
      {state.question ? (
        <TextView as="p" className="message" dir={direction(state.question)} textStyle={TextStyle.META1} textColor={TextColor.SECONDARY}>
          {state.question}
        </TextView>
      ) : null}
      {state.phase === 'error' ? (
        <TextView as="p" textStyle={TextStyle.BODY2}>{state.error}</TextView>
      ) : state.answer ? (
        <AnswerView state={state} follow={follow} scroller={scroller} />
      ) : state.phase === 'idle' && !state.typing ? (
        <TextView as="p" textStyle={TextStyle.META1} textColor={TextColor.SECONDARY}>
          Pinch to talk
        </TextView>
      ) : null}
      {state.busy || ['transcribing', 'working'].includes(state.phase) ? (
        <div className="status-line" role="status">
          <IndeterminateLoader size={IndeterminateLoaderSize.XSMALL} />
          <TextView as="span" textStyle={TextStyle.META1} textColor={TextColor.SECONDARY}>
            {state.label || 'Working'}
          </TextView>
        </div>
      ) : null}
      {state.card ? (
        <>
          <TextView as="p" dir={direction(state.card.title)} textStyle={TextStyle.BODY2_EMPHASIZED}>{state.card.title}</TextView>
          <CardBody text={state.card.body} />
        </>
      ) : null}
    </>
  );
}

/** A card's text, then its images. */
function CardBody({text}: {text: string}) {
  const plain = text.replace(MEDIA_TAG, '').trim();
  const images = [...text.matchAll(MEDIA_TAG)].map(match => match[1]).filter(src => src.startsWith('/media/'));
  return (
    <>
      {plain ? <TextView as="p" dir={direction(plain)} textStyle={TextStyle.BODY2}>{plain}</TextView> : null}
      {images.map(src => <img key={src} className="answer-image" src={src} alt="Image from Hermes" />)}
    </>
  );
}

/** Brings `target` into view by scrolling only `box`, so the goo and the page above it stay put. */
function reveal(box: HTMLElement | null, target: HTMLElement | null) {
  if (!box || !target) return;
  const {scrollMarginTop, scrollMarginBottom} = getComputedStyle(target);
  const view = box.getBoundingClientRect();
  const rect = target.getBoundingClientRect();
  const above = rect.top - parseFloat(scrollMarginTop) - view.top;
  const below = rect.bottom + parseFloat(scrollMarginBottom) - view.bottom;
  if (above < 0) box.scrollTop += above;
  else if (below > 0) box.scrollTop += Math.min(below, above);
}

/** Renders Hermes's text with its `MEDIA:` images inline; tags the server has not resolved yet are hidden. */
function AnswerView({state, follow, scroller}: {state: AssistantState; follow: RefObject<boolean>; scroller: RefObject<HTMLDivElement | null>}) {
  const {answer: text, active, speechOffset} = state;
  const spoken = useRef<HTMLElement>(null);
  const plain = text.replace(MEDIA_TAG, '');
  const dir = direction(plain);
  const {sentence = '', start: original = 0} = active ?? {};
  const at = original - speechOffset;
  const start = at < 0 || plain.startsWith(sentence, at) ? at : plain.indexOf(sentence);
  const end = start < 0 ? 0 : start + sentence.length;
  useLayoutEffect(() => {
    if (follow.current) reveal(scroller.current, spoken.current);
  }, [active, start, follow, scroller]);

  const parts: ReactNode[] = [];
  let last = 0;
  let offset = 0;
  const paragraph = (part: string) => {
    const body = part.trim();
    const at = offset + part.indexOf(body);
    offset += part.length;
    if (!body) return;
    const from = Math.max(0, start - at);
    const to = Math.min(body.length, end - at);
    parts.push(
      <TextView key={last} as="p" className="message" dir={dir} textStyle={TextStyle.BODY2}>
        {from < to ? (
          <>
            {body.slice(0, from)}
            <strong ref={start >= at ? spoken : null} className={`spoken ${TextAppearance.BODY2_EMPHASIZED}`}>{body.slice(from, to)}</strong>
            {body.slice(to)}
          </>
        ) : body}
      </TextView>,
    );
  };
  for (const match of text.matchAll(MEDIA_TAG)) {
    paragraph(text.slice(last, match.index));
    if (match[1].startsWith('/media/')) {
      parts.push(<img key={match.index + 1} className="answer-image" src={match[1]} alt="Image from Hermes" />);
    }
    last = match.index + match[0].length;
  }
  paragraph(text.slice(last));
  return <>{parts}</>;
}

function gooMode(state: AssistantState): GooMode {
  if (state.phase === 'listening') return 'listening';
  if (state.speaking) return 'speaking';
  if (state.busy || state.phase === 'working' || state.phase === 'transcribing') return 'thinking';
  return 'idle';
}

function AssistantPage() {
  const assistant = useAssistant();
  const {state, setTyping, index, browse, follow} = assistant;
  const {typing} = state;
  const scroller = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    scroller.current?.scrollTo({top: 0});
  }, [index, state.question]);

  const locked = typing || state.approval || state.camera || state.confirm || state.live || state.phase === 'listening' || state.phase === 'transcribing';
  useEffect(() => {
    if (locked) return;
    const pause = () => { follow.current = false; };
    const move = (event: KeyboardEvent) => {
      if (event.key === 'ArrowUp' || event.key === 'ArrowDown' || event.key === 'PageUp' || event.key === 'PageDown') pause();
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      if (!state.past.length || event.altKey || event.metaKey || event.ctrlKey) return;
      event.preventDefault();
      event.stopPropagation();
      browse(event.key === 'ArrowLeft' ? -1 : 1);
    };
    window.addEventListener('keydown', move, true);
    window.addEventListener('wheel', pause, true);
    window.addEventListener('touchmove', pause, true);
    return () => {
      window.removeEventListener('keydown', move, true);
      window.removeEventListener('wheel', pause, true);
      window.removeEventListener('touchmove', pause, true);
    };
  }, [browse, follow, locked, state.past.length]);

  const closeTyping = useCallback(() => setTyping(false), [setTyping]);
  useEffect(() => {
    if (!typing) return;
    window.history.pushState({typing: true}, '');
    window.addEventListener('popstate', closeTyping);
    return () => window.removeEventListener('popstate', closeTyping);
  }, [typing, closeTyping]);

  const send = (text: string) => {
    if (!text.trim()) return;
    if (window.history.state?.typing) window.history.back();
    void assistant.ask(text.trim());
  };

  const {tap, cancel, reset} = assistant;
  const keyLog = useKeyLog();
  // Open (and return to the app) with the goo focused, so the very first pinch talks.
  useEffect(() => {
    const goo = () => document.querySelector<HTMLElement>('.goo-slot [tabindex]');
    const claim = () => {
      if (!onOtherControl(document.activeElement)) goo()?.focus();
    };
    keyLog.add(`open focus=${document.hasFocus() ? 1 : 0} visible=${document.visibilityState}`);
    window.focus();
    let frame = requestAnimationFrame(() => {
      goo()?.focus();
      frame = requestAnimationFrame(claim);
    });
    const shown = () => {
      if (document.visibilityState === 'visible') requestAnimationFrame(claim);
    };
    const trace = (event: Event) => {
      const target = describeTarget(event.target);
      keyLog.add(`${event.type} ${target} focus=${document.hasFocus() ? 1 : 0}`);
    };
    const traced = ['pointerdown', 'pointerup', 'click', 'focus', 'blur'] as const;
    if (keyLog.on) for (const type of traced) window.addEventListener(type, trace, true);
    document.addEventListener('visibilitychange', shown);
    window.addEventListener('focus', shown);
    return () => {
      for (const type of traced) window.removeEventListener(type, trace, true);
      cancelAnimationFrame(frame);
      document.removeEventListener('visibilitychange', shown);
      window.removeEventListener('focus', shown);
    };
  }, [keyLog.on, keyLog.add]);
  // Pinch to talk, unless another button is selected; after that button acts, the goo is selected again.
  useEffect(() => {
    const goo = () => document.querySelector<HTMLElement>('.goo-slot [tabindex]');
    const owns = (event: KeyboardEvent) => !typing && !onOtherControl(event.target);
    const triple = () => {
      cancel();
      reset();
    };
    const stopListening = listenForPinch({owns, tap, held: cancel, triple, log: keyLog.add});
    const clicked = (event: MouseEvent) => {
      if (event.target instanceof Element && event.target.closest('.goo-slot')) return;
      requestAnimationFrame(() => {
        if (!document.activeElement?.closest('input, textarea')) goo()?.focus();
      });
    };
    document.addEventListener('click', clicked);
    return () => {
      stopListening();
      document.removeEventListener('click', clicked);
    };
  }, [tap, cancel, reset, typing, keyLog.add]);

  const mode = gooMode(state);
  const compact = Boolean(state.answer || state.speaking || state.preview || state.live || state.card || state.approval || state.confirm || state.camera);
  const gooLabel = mode === 'listening' ? 'Pinch to send' : 'Pinch to talk';

  let rail = null;
  if (!state.connected) {
    rail = (
      <ButtonRail>
        <Button title="Reconnect" onClick={assistant.reconnect} />
      </ButtonRail>
    );
  } else if (state.camera) {
    rail = (
      <ButtonRail>
        <Button title="Take photo" onClick={() => assistant.takePhotoForHermes(true)} />
        <Button title="Cancel" onClick={() => assistant.takePhotoForHermes(false)} />
      </ButtonRail>
    );
  } else if (state.confirm) {
    rail = (
      <ButtonRail>
        <Button title="Yes" onClick={() => assistant.answerConfirm(true)} />
        <Button title="No" onClick={() => assistant.answerConfirm(false)} />
      </ButtonRail>
    );
  } else if (state.approval) {
    rail = (
      <ButtonRail>
        <Button title="Approve" onClick={() => assistant.approve(true)} />
        <Button title="Deny" onClick={() => assistant.approve(false)} />
      </ButtonRail>
    );
  } else if (state.phase === 'answer' && state.answer && !state.busy && !state.speaking) {
    rail = (
      <ButtonRail>
        <Button title="Read aloud" onClick={assistant.readAloud} />
      </ButtonRail>
    );
  }

  return (
    <Page showHeader={false} enableSystemBarInset={false}>
      <div className="action-page-shell" data-compact={compact}>
        <div className="goo-region">
          <Goo mode={mode} compact={compact} label={gooLabel} onClick={event => {
            // A pinch also clicks (detail 0); only a real pointer click talks here.
            if (event.detail > 0) tap();
          }} levelSink={assistant.levelSink} />
        </div>
        <ScrollView ref={scroller} ariaLabel="Hermes conversation" tabIndex={0}>
          <div className="content-inset" data-compact={compact} aria-live="polite">
            <Status state={state} follow={follow} scroller={scroller} />
            {keyLog.on
              ? keyLog.lines.map((line, index) => (
                  <TextView key={index} as="p" textStyle={TextStyle.META1} textColor={TextColor.SECONDARY}>
                    {line}
                  </TextView>
                ))
              : null}
          </div>
        </ScrollView>
        <div className="action-dock">
          {typing ? (
            <div className="input-dock">
              <InputTextView hint="Ask Hermes" onSend={send} inputProps={{autoFocus: true, 'aria-label': 'Message to Hermes'}} />
            </div>
          ) : (
            rail
          )}
        </div>
      </div>
    </Page>
  );
}

export default function App() {
  return (
    <WearablesApp>
      <AssistantPage />
    </WearablesApp>
  );
}

/** What the camera sees right now, while a clip records. */
function LiveView({stream}: {stream: MediaStream}) {
  const video = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const element = video.current;
    if (!element) return;
    element.srcObject = stream;
    void element.play().catch(() => undefined);
    return () => {
      element.srcObject = null;
    };
  }, [stream]);
  return <video ref={video} className="capture-preview" muted playsInline autoPlay aria-label="Recording for Hermes" />;
}
