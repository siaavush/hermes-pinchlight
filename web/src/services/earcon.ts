let context: AudioContext | null = null;

/** A short soft rising chime: "got it, working on it". Made locally, no network. */
export function playSentChime() {
  try {
    context ??= new AudioContext();
    void context.resume();
    const start = context.currentTime + 0.01;
    [660, 880].forEach((frequency, index) => {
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
    // No audio output available; the screen already shows "Thinking".
  }
}
