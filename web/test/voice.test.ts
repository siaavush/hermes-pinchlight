import {test, mock} from 'node:test';
import assert from 'node:assert/strict';
import {recordUtterance} from '../src/services/voice.ts';

// Fake mic, recorder and clock: each tick is one 60 ms meter reading at `level`.
let now = 0;
let level = 0;
let tick = () => {};
let recorder: {state: string};
mock.method(performance, 'now', () => now);
Object.assign(globalThis, {
  window: {setInterval: (fn: () => void) => ((tick = fn), 1), clearInterval: () => {}},
  AudioContext: class {
    createAnalyser = () => ({getFloatTimeDomainData: (samples: Float32Array) => samples.fill(level)});
    createMediaStreamSource = () => ({connect: () => {}});
    close = async () => {};
  },
  MediaRecorder: class {
    static isTypeSupported = () => true;
    state = 'inactive';
    mimeType = 'audio/webm';
    ondataavailable = (_: {data: Blob}) => {};
    onstop = () => {};
    constructor() {
      recorder = this;
    }
    start() {
      this.state = 'recording';
    }
    stop() {
      this.state = 'inactive';
      this.ondataavailable({data: new Blob(['audio'])});
      this.onstop();
    }
  },
});
Object.defineProperty(globalThis, 'navigator', {value: {mediaDevices: {getUserMedia: async () => ({getTracks: () => []})}}, configurable: true});

const sound = (ms: number, at: number) => {
  level = at;
  for (let t = 0; t < ms; t += 60) {
    now += 60;
    tick();
  }
};

test('a 2 s pause after more than 4 s of speech does not send', async () => {
  const take = await recordUtterance();
  sound(4200, 0.1);
  sound(2000, 0);
  assert.equal(recorder.state, 'recording');
  sound(600, 0);
  assert.ok(await take.done);
});

test('a 1.5 s pause after 2 s of speech still sends', async () => {
  const take = await recordUtterance();
  sound(2000, 0.1);
  sound(1500, 0);
  assert.equal(recorder.state, 'inactive');
  assert.ok(await take.done);
});
