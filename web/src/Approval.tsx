import {Button, ButtonRail, TextColor, TextStyle, TextView, type ButtonHandle} from '@wearables-ui-toolkit/mrbd';
import {useEffect, useLayoutEffect, useRef, useState, type RefObject} from 'react';
import {direction} from './services/direction';
import type {AssistantState} from './useAssistant';

type Request = NonNullable<AssistantState['approval']>;
type Scroller = RefObject<HTMLDivElement | null>;

export function ApprovalText({approval}: {approval: Request}) {
  return (
    <>
      <TextView as="p" textStyle={TextStyle.BODY2_EMPHASIZED}>Approve this action?</TextView>
      <TextView as="p" dir={direction(approval.description)} textStyle={TextStyle.BODY2}>{approval.description}</TextView>
      {approval.command ? (
        <TextView as="p" className="message" dir="ltr" textStyle={TextStyle.META1} textColor={TextColor.SECONDARY}>
          {approval.command}
        </TextView>
      ) : null}
      {approval.blocked ? <TextView as="p" textStyle={TextStyle.BODY2}>{approval.blocked}</TextView> : null}
    </>
  );
}

/** Whether all of this request has been on the display. */
function useRead(scroller: Scroller, id: string) {
  const [read, setRead] = useState(false);
  useLayoutEffect(() => {
    const element = scroller.current;
    if (!element) return;
    element.scrollTo({top: 0});
    const check = () => {
      if (element.scrollTop + element.clientHeight >= element.scrollHeight - 2) setRead(true);
    };
    check();
    element.addEventListener('scroll', check);
    // The avatar shrinks to make room, so a command can come to fit without any scrolling.
    const resized = new ResizeObserver(check);
    resized.observe(element);
    return () => {
      element.removeEventListener('scroll', check);
      resized.disconnect();
    };
  }, [scroller, id]);
  return read;
}

/** Approve appears only once the whole request has been on the display. Give it a `key` per request. */
export function ApprovalRail({id, blocked, scroller, answer}: Request & {scroller: Scroller; answer: (id: string, yes: boolean) => void}) {
  const read = useRead(scroller, id);
  const deny = useRef<ButtonHandle>(null);
  const reading = useRef(false);
  // "Read on" goes away while it has the focus. Deny takes over, so one pinch too many cannot approve or start talking.
  useEffect(() => {
    if (read && reading.current) deny.current?.getElement()?.focus();
  }, [read]);
  return (
    <ButtonRail>
      {!read ? (
        <Button
          key="more"
          title="Read on"
          onClick={event => {
            // Stay on this button; the page selects the avatar after other clicks.
            event.stopPropagation();
            reading.current = true;
            const element = scroller.current;
            element?.scrollBy({top: element.clientHeight * 0.8});
          }}
        />
      ) : !blocked ? (
        <Button key="approve" title="Approve" onClick={() => answer(id, true)} />
      ) : null}
      <Button key="deny" ref={deny} title="Deny" onClick={() => answer(id, false)} />
    </ButtonRail>
  );
}
