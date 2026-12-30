export class CaptureError extends Error {
  constructor(
    message: string,
    readonly needsGesture = false,
  ) {
    super(message);
  }
}

function describe(error: unknown): CaptureError {
  const name = error instanceof DOMException ? error.name : '';
  if (name === 'NotAllowedError') return new CaptureError('Camera needs a tap to start.', true);
  if (name === 'NotFoundError') return new CaptureError('No camera is available.');
  if (name === 'NotReadableError') return new CaptureError('The camera is busy.');
  return new CaptureError(error instanceof Error ? error.message : 'Camera failed.');
}

const active = new Set<MediaStream>();

export function stopAllStreams() {
  for (const stream of active) for (const track of stream.getTracks()) track.stop();
  active.clear();
}

async function openCamera() {
  if (!navigator.mediaDevices?.getUserMedia) throw new CaptureError('Camera is not available here.');
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({video: true, audio: false});
  } catch (error) {
    throw describe(error);
  }
  active.add(stream);
  const video = document.createElement('video');
  video.muted = true;
  video.playsInline = true;
  video.srcObject = stream;
  const release = () => {
    for (const track of stream.getTracks()) track.stop();
    active.delete(stream);
    video.srcObject = null;
  };
  try {
    await video.play().catch(() => undefined);
    if (video.readyState < 2) {
      await new Promise<void>((resolve, reject) => {
        const timeout = window.setTimeout(() => reject(new CaptureError('The camera did not start.')), 5000);
        video.onloadeddata = () => {
          window.clearTimeout(timeout);
          resolve();
        };
      });
    }
    // Let auto exposure settle briefly.
    await new Promise(resolve => window.setTimeout(resolve, 300));
  } catch (error) {
    release();
    throw error;
  }
  return {video, stream, release};
}

function frame(video: HTMLVideoElement, maxSide = 1024, quality = 0.8) {
  const scale = Math.min(1, maxSide / Math.max(video.videoWidth, video.videoHeight));
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(video.videoWidth * scale);
  canvas.height = Math.round(video.videoHeight * scale);
  canvas.getContext('2d')!.drawImage(video, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL('image/jpeg', quality);
}

export async function capturePhoto(): Promise<string> {
  const {video, release} = await openCamera();
  try {
    return frame(video);
  } finally {
    release();
  }
}

/** Grabs frames over `seconds` while `onLive` shows the camera feed (null when it ends). */
export async function captureClip(
  seconds: number,
  onLive?: (stream: MediaStream | null) => void,
  frameCount = 6,
): Promise<string[]> {
  const {video, stream, release} = await openCamera();
  onLive?.(stream);
  try {
    const frames: string[] = [];
    const interval = (seconds * 1000) / Math.max(1, frameCount - 1);
    for (let index = 0; index < frameCount; index++) {
      if (index) await new Promise(resolve => window.setTimeout(resolve, interval));
      frames.push(frame(video, 768, 0.7));
    }
    return frames;
  } finally {
    onLive?.(null);
    release();
  }
}

export function getLocation(): Promise<{latitude: number; longitude: number; accuracy: number}> {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) {
      reject(new Error('Location is not available.'));
      return;
    }
    navigator.geolocation.getCurrentPosition(
      position =>
        resolve({
          latitude: position.coords.latitude,
          longitude: position.coords.longitude,
          accuracy: Math.round(position.coords.accuracy),
        }),
      error => reject(new Error(error.code === 1 ? 'Location permission was denied.' : 'Location is unavailable.')),
      {enableHighAccuracy: true, timeout: 15_000, maximumAge: 60_000},
    );
  });
}
