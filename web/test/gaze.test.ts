import { test } from 'node:test';
import assert from 'node:assert/strict';
import { gazeFrom, headDirection } from '../src/services/gaze.ts';

const near = (actual: number, expected: number) => assert.ok(Math.abs(actual - expected) < 0.5, `${actual} ≈ ${expected}`);

test('upright display looking ahead is the neutral direction', () => {
  const head = headDirection({ alpha: 0, beta: 90, gamma: 0 });
  near(head.yaw, 0);
  near(head.pitch, 0);
});

test('turning the head right on the glasses moves the eyes right; looking up moves them up', () => {
  const right = headDirection({ alpha: 30, beta: 90, gamma: 0 });
  near(right.yaw, -30);
  assert.ok(gazeFrom(right.yaw, 0).x > 0);

  const up = headDirection({ alpha: 0, beta: 110, gamma: 0 });
  near(up.pitch, 20);
  assert.ok(gazeFrom(0, up.pitch).y < 0);
});

test('gaze is clamped to the eye', () => {
  assert.deepEqual(gazeFrom(-90, -90), { x: 1, y: 1 });
});
