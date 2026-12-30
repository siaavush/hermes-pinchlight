import {test} from 'node:test';
import assert from 'node:assert/strict';
import {HOLD_MS, listenForPinch, TAP_WAIT_MS} from '../src/services/pinch.ts';

function rig() {
  let clock = 0;
  const handlers: Record<string, (event: unknown) => void> = {};
  const target = {
    addEventListener: (type: string, fn: (event: unknown) => void) => void (handlers[type] = fn),
    removeEventListener: () => undefined,
  };
  const seen: string[] = [];
  listenForPinch({owns: () => true, tap: () => seen.push('tap'), held: () => seen.push('held'), triple: () => seen.push('triple'), target: target as never, now: () => clock});
  const key = (type: string, repeat = false) => handlers[type]({type, key: 'Enter', code: 'Enter', keyCode: 13, repeat, target: null});
  const wait = async (ms: number) => {
    clock += ms;
    await new Promise(resolve => setTimeout(resolve, ms));
  };
  return {seen, key, wait};
}

test('a short pinch is a tap', async () => {
  const {seen, key, wait} = rig();
  key('keydown');
  await wait(120);
  key('keyup');
  assert.deepEqual(seen, ['tap']);
});

test('a short pinch with no keyup is still a tap', async () => {
  const {seen, key, wait} = rig();
  key('keydown');
  await wait(TAP_WAIT_MS + 50);
  assert.deepEqual(seen, ['tap']);
});

test('a held pinch (volume twist) is ignored, with keyup or repeats', async () => {
  const held = rig();
  held.key('keydown');
  await held.wait(HOLD_MS + 50);
  held.key('keyup');
  assert.deepEqual(held.seen, []);

  // Keyup after the no-keyup guess already fired: the guess is undone.
  const late = rig();
  late.key('keydown');
  await late.wait(TAP_WAIT_MS + 300);
  late.key('keyup');
  assert.deepEqual(late.seen, ['tap', 'held']);

  const repeats = rig();
  repeats.key('keydown');
  for (let i = 0; i < 12; i++) {
    await repeats.wait(60);
    repeats.key('keydown', i % 2 === 0);
  }
  await repeats.wait(TAP_WAIT_MS + 50);
  assert.deepEqual(repeats.seen, []);

  // Repeats that start only after the guess: undone too.
  const slow = rig();
  slow.key('keydown');
  await slow.wait(TAP_WAIT_MS + 100);
  slow.key('keydown', true);
  assert.deepEqual(slow.seen, ['tap', 'held']);
});

test('three quick pinches: one tap, then triple; the 2nd never acts', async () => {
  const {seen, key, wait} = rig();
  for (let i = 0; i < 3; i++) {
    key('keydown');
    await wait(80);
    key('keyup');
    await wait(220);
  }
  await wait(TAP_WAIT_MS + 50);
  assert.deepEqual(seen, ['tap', 'triple']);
});
