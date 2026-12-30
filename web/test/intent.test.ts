import { test } from 'node:test';
import assert from 'node:assert/strict';
import { cleanSpeech, detectIntent } from '../src/services/intent.ts';

test('everyday Persian and English requests do not open the camera', () => {
  for (const text of [
    'Also fine. خب بگو ببینم امروز ایمیل چی برام اومده؟',
    'ببینم فردا هوا چطوره',
    "what's happening with my order",
    'what does this mean',
    "what's that song called",
    'look up the weather',
    'read it back to me',
  ]) assert.equal(detectIntent(text), null, text);
});

test('explicit visual requests still take a photo or clip', () => {
  for (const text of ['what is this', 'what is in front of me', 'این چیه؟', 'اینو ببین', 'عکس بگیر', 'read this'])
    assert.equal(detectIntent(text), 'photo', text);
  for (const text of ['record a video', 'فیلم بگیر']) assert.equal(detectIntent(text), 'clip', text);
});

test('sound tags from speech-to-text are removed and noise-only text becomes empty', () => {
  assert.equal(cleanSpeech('[background noise]'), '');
  assert.equal(cleanSpeech(' (laughs) ... '), '');
  assert.equal(cleanSpeech('[music] turn on the  lights (coughs)'), 'turn on the lights');
  assert.equal(cleanSpeech('ساعت چنده؟'), 'ساعت چنده؟');
});
