import assert from 'node:assert/strict';
import {test} from 'node:test';
import {partOf, spokenPart} from '../src/services/spoken.ts';

const sentence = 'One two. Three four five. Six.';
const clip = {audio: 'a', sentence, start: 10, parts: [0, 9, 26]};

test('follows the sentences of a clip', () => {
  assert.equal(spokenPart(clip, 0, 3), 0);
  assert.equal(spokenPart(clip, 1, 3), 1);
  assert.equal(spokenPart(clip, 2.9, 3), 2);
  assert.equal(spokenPart(clip, 1, Infinity), 1, 'a streamed clip has no length yet');
  assert.equal(spokenPart(clip, 0.1, 3, 1), 1, 'never goes back');
  assert.equal(spokenPart({audio: 'a', sentence}, 5, 5), 0);
});

test('narrows a clip to one sentence', () => {
  assert.deepEqual([0, 1, 2].map(part => partOf(clip, part)), [
    {audio: 'a', sentence: 'One two.', start: 10},
    {audio: 'a', sentence: 'Three four five.', start: 19},
    {audio: 'a', sentence: 'Six.', start: 36},
  ]);
  const cue = {audio: 'b'};
  assert.equal(partOf(cue, 0), cue);
});
