import {Container, ContainerMaterial, CornerRadius, RoundedRectangleShapeProvider} from '@wearables-ui-toolkit/mrbd';
import {startHeadGaze} from './services/gaze';
import {useEffect, useMemo, useRef, type MouseEvent as ReactMouseEvent, type MutableRefObject} from 'react';

export type GooMode = 'idle' | 'listening' | 'thinking' | 'speaking';

type Props = {
  mode: GooMode;
  compact: boolean;
  label: string;
  onClick: (event: ReactMouseEvent) => void;
  /** Press and hold to talk; the release is handled globally so it is never missed. */
  levelSink: MutableRefObject<((level: number) => void) | null>;
};

const BODY =
  'M100 18 C142 16 176 44 182 88 C188 130 170 172 128 182 C96 190 58 186 34 160 C12 136 12 92 30 60 C46 32 70 19 100 18 Z';
// Handlebar tips curl up so the face reads as smiling; same shapes as the launcher icon.
const MUSTACHE =
  'M104 132 C112 124 128 124 138 132 C146 138 152 136 156 126 C160 136 154 150 140 150 C126 150 114 146 104 142 C94 146 82 150 68 150 C54 150 48 136 52 126 C56 136 62 138 70 132 C80 124 96 124 104 132 Z';
const SMILE = 'M86 158 Q104 174 122 158 Q104 166 86 158 Z';

/** Hermes's avatar: a glossy goo blob that doubles as the talk button. */
export function Goo({mode, compact, label, onClick, levelSink}: Props) {
  // No surface: the goo body is the visual; the Container only owns the pinch.
  const material = useMemo(() => new ContainerMaterial({layers: []}), []);
  const shape = useMemo(() => new RoundedRectangleShapeProvider(CornerRadius.FULL), []);
  const slot = useRef<HTMLDivElement>(null);

  useEffect(() => {
    levelSink.current = level => {
      slot.current?.style.setProperty('--goo-level', Math.min(1, level * 8).toFixed(3));
    };
    return () => {
      levelSink.current = null;
    };
  }, [levelSink]);

  useEffect(
    () =>
      startHeadGaze(({x, y}) => {
        slot.current?.style.setProperty('--goo-gaze-x', x.toFixed(3));
        slot.current?.style.setProperty('--goo-gaze-y', y.toFixed(3));
      }),
    [],
  );

  return (
    <div
      ref={slot}
      className="goo-slot"
      data-mode={mode}
      data-compact={compact}
    >
      <Container
        material={material}
        shapeProvider={shape}
        width="100%"
        height="100%"
        ariaLabel={label}
        onClick={onClick}
        contentClassName="goo-content"
      >
        <svg className="goo" viewBox="0 0 200 200" aria-hidden="true">
          <defs>
            <radialGradient id="goo-body" cx="38%" cy="30%" r="80%">
              <stop offset="0%" stopColor="#dcefff" />
              <stop offset="55%" stopColor="#6fb6ff" />
              <stop offset="100%" stopColor="#2f7fe0" />
            </radialGradient>
            <radialGradient id="goo-gloss" cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor="#ffffff" stopOpacity="0.85" />
              <stop offset="100%" stopColor="#ffffff" stopOpacity="0" />
            </radialGradient>
          </defs>
          <g transform="translate(28 54) scale(0.72)">
            <g className="goo-body">
              <path d={BODY} fill="url(#goo-body)" stroke="#bfe3ff" strokeOpacity="0.5" strokeWidth="2" />
              <ellipse cx="70" cy="48" rx="26" ry="12" fill="url(#goo-gloss)" transform="rotate(-24 70 48)" />
              <g className="goo-ear">
                <ellipse cx="166" cy="104" rx="16" ry="25" fill="#5aa8f5" stroke="#bfe3ff" strokeWidth="3" />
                <path d="M162 91 C173 94 175 113 164 119" fill="none" stroke="#2f6f9e" strokeWidth="5" strokeLinecap="round" />
              </g>
              <g className="goo-face">
                <g className="goo-eyes">
                  <g className="goo-gaze">
                    <g className="goo-pupils">
                      <ellipse cx="79" cy="98" rx="12" ry="16" fill="#1d2a3a" />
                      <ellipse cx="129" cy="98" rx="12" ry="16" fill="#1d2a3a" />
                      <circle cx="84" cy="91" r="4.5" fill="#ffffff" />
                      <circle cx="134" cy="91" r="4.5" fill="#ffffff" />
                    </g>
                  </g>
                </g>
                <g className="goo-mustache">
                  <path d={MUSTACHE} fill="#7a4a2a" stroke="#a8774f" strokeWidth="2" strokeLinejoin="round" />
                </g>
                <path className="goo-chin" d={SMILE} fill="#1d2a3a" />
              </g>
            </g>
          </g>
          <g className="goo-cloud">
            <circle className="goo-puff goo-puff-1" cx="84" cy="64" r="3.5" />
            <circle className="goo-puff goo-puff-2" cx="92" cy="53" r="5" />
            <g className="goo-puff goo-puff-3">
              <circle cx="96" cy="34" r="11" />
              <circle cx="113" cy="26" r="14" />
              <circle cx="130" cy="34" r="11" />
              <circle cx="113" cy="41" r="10" />
              <g className="goo-dots">
                <circle cx="101" cy="34" r="2.6" />
                <circle cx="113" cy="34" r="2.6" />
                <circle cx="125" cy="34" r="2.6" />
              </g>
            </g>
          </g>
        </svg>
      </Container>
    </div>
  );
}
