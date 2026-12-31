/**
 * Head gaze from the glasses IMU. Readings become a look direction relative to a baseline that slowly
 * follows the head, so the goo's eyes follow a head turn and drift back to centre when the head rests.
 */
type Orientation = {alpha: number; beta: number; gamma: number};
export type Gaze = {x: number; y: number};

const RAD = Math.PI / 180;
/** Head turn, in degrees, that moves the eyes fully to one side. */
const RANGE_DEG = 25;
/** Seconds for the baseline to catch up with a held head pose. */
const RECENTER_S = 2.5;

const clamp = (value: number) => Math.max(-1, Math.min(1, value));
const wrap = (deg: number) => ((((deg + 180) % 360) + 360) % 360) - 180;

/** Heading and pitch (degrees) of the wearer's forward direction (-z of the display) in the earth frame. */
export function headDirection({alpha, beta, gamma}: Orientation) {
  const [cA, sA, cB, sB, cG, sG] = [alpha, beta, gamma].flatMap(deg => [Math.cos(deg * RAD), Math.sin(deg * RAD)]);
  const east = -(cA * sG + sA * sB * cG);
  const north = -(sA * sG - cA * sB * cG);
  const up = -(cB * cG);
  return {yaw: Math.atan2(east, north) / RAD, pitch: Math.asin(Math.max(-1, Math.min(1, up))) / RAD};
}

/**
 * Eye offset in [-1, 1]: x right on screen, y down on screen. By the web standard a right turn raises the yaw,
 * but on Meta Ray-Ban Display it lowers it, so x is reversed. Checked by wearing them.
 */
export const gazeFrom = (dYaw: number, dPitch: number): Gaze => ({x: clamp(-dYaw / RANGE_DEG), y: clamp(-dPitch / RANGE_DEG)});

type SensorOwner = {prototype: unknown; requestPermission?: () => Promise<string>};

export function startHeadGaze(onGaze: (gaze: Gaze) => void) {
  let base: {yaw: number; pitch: number; at: number} | null = null;
  let latest: Gaze = {x: 0, y: 0};
  let frame = 0;
  let attached = false;

  const handle = (event: DeviceOrientationEvent) => {
    if (event.alpha == null || event.beta == null || event.gamma == null) return;
    const now = event.timeStamp / 1000;
    const head = headDirection({alpha: event.alpha, beta: event.beta, gamma: event.gamma});
    if (!base) base = {...head, at: now};
    const k = Math.min(1, Math.max(0, now - base.at) / RECENTER_S);
    base = {yaw: wrap(base.yaw + wrap(head.yaw - base.yaw) * k), pitch: base.pitch + (head.pitch - base.pitch) * k, at: now};
    latest = gazeFrom(wrap(head.yaw - base.yaw), head.pitch - base.pitch);
    if (!frame) {
      frame = requestAnimationFrame(() => {
        frame = 0;
        onGaze(latest);
      });
    }
  };

  const attach = () => {
    if (attached) return;
    attached = true;
    window.addEventListener('deviceorientation', handle);
  };

  const owner: SensorOwner | null = typeof DeviceOrientationEvent === 'undefined' ? null : DeviceOrientationEvent;
  const askOnGesture = () => {
    window.removeEventListener('keyup', askOnGesture, true);
    window.removeEventListener('pointerup', askOnGesture, true);
    owner?.requestPermission?.().then(state => state === 'granted' && attach(), () => undefined);
  };

  if (!owner) {
    // No head sensor: the eyes stay centred.
  } else if (typeof owner.requestPermission !== 'function') {
    attach();
  } else {
    owner.requestPermission().then(
      state => (state === 'granted' ? attach() : undefined),
      () => {
        // Needs a user gesture: ask once, right after the next pinch is released.
        window.addEventListener('keyup', askOnGesture, true);
        window.addEventListener('pointerup', askOnGesture, true);
      },
    );
  }

  return () => {
    window.removeEventListener('deviceorientation', handle);
    window.removeEventListener('keyup', askOnGesture, true);
    window.removeEventListener('pointerup', askOnGesture, true);
    cancelAnimationFrame(frame);
    attached = false;
  };
}
