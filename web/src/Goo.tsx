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

// Drawn with blobatar (MIT, https://github.com/Alain00/blobatar). Only the movement is Pinchlight's.
const PUFFS = [
  [27.17, 44.76, 15.09],
  [40, 36.74, 16.87],
  [58.15, 36.74, 13.85],
  [70.98, 44.76, 14.71],
];
const BODY =
  'M74.98 50.43C74.55 58.25 69.25 67.92 62.49 71.81C55.73 75.7 42.25 77.33 34.43 73.77C26.61 70.2 15.74 58.5 15.56 50.43C15.37 42.36 25.09 29.61 33.34 25.36C41.59 21.11 58.14 20.74 65.08 24.92C72.02 29.1 75.41 42.62 74.98 50.43Z';
const EYES = [
  'M45.7 47.24C46.4 54.45 46.08 55.72 43.52 55.97C40.97 56.22 40.41 55.03 39.72 47.81C39.02 40.6 39.34 39.33 41.9 39.08C44.45 38.84 45.01 40.03 45.7 47.24Z',
  'M60.26 46.42C60.8 52.4 60.47 53.45 57.99 53.68C55.51 53.9 55 52.92 54.45 46.95C53.91 40.98 54.24 39.92 56.72 39.69C59.2 39.47 59.71 40.45 60.26 46.42Z',
];

/** Hermes's avatar: a soft blob that doubles as the talk button. */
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
          <g transform="translate(-3 25) scale(2.1)">
            <g className="goo-body">
              <g fill="#7fe787">
                {PUFFS.map(([cx, cy, r]) => (
                  <circle key={cx} cx={cx} cy={cy} r={r} />
                ))}
                <path d={BODY} />
              </g>
              <g className="goo-gaze">
                <g className="goo-look">
                  <g className="goo-mood">
                    <g className="goo-eyes" fill="#0a1209">
                      {EYES.map(eye => (
                        <path key={eye} d={eye} />
                      ))}
                    </g>
                  </g>
                </g>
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
