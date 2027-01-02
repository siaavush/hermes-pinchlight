let context: AudioContext | null = null;

/** A short soft rising chime: "got it, working on it". */
export const playSentChime = () => chime([660, 880]);

/** Three rising notes: the answer to a slow question is here. */
export const playReadyChime = () => chime([660, 880, 1320]);

/** Made locally, no network. */
function chime(notes: number[]) {
  try {
    context ??= new AudioContext();
    void context.resume();
    const start = context.currentTime + 0.01;
    notes.forEach((frequency, index) => {
      const at = start + index * 0.09;
      const tone = context!.createOscillator();
      const gain = context!.createGain();
      tone.type = 'sine';
      tone.frequency.value = frequency;
      gain.gain.setValueAtTime(0, at);
      gain.gain.linearRampToValueAtTime(0.18, at + 0.015);
      gain.gain.exponentialRampToValueAtTime(0.001, at + 0.16);
      tone.connect(gain).connect(context!.destination);
      tone.start(at);
      tone.stop(at + 0.17);
    });
  } catch {
    // No audio output available; the screen shows the same.
  }
}
