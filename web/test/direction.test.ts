import assert from 'node:assert/strict';
import {test} from 'node:test';
import {direction} from '../src/services/direction.ts';

test('the majority script sets direction, even when the first word goes the other way', () => {
  assert.equal(direction('Hermes روی عینک من چطور کار می‌کند؟'), 'rtl');
  assert.equal(direction('سلام from New York!'), 'ltr');
  assert.equal(direction('۱۲۳۴۵۶۷۸۹۰ — ۲۰:۳۰ (Hi!)'), 'ltr');
  assert.equal(direction('2026: آیا خوب است؟ https://example.com/english MEDIA:/media/english.png'), 'rtl');
  assert.equal(direction('12:30 ...'), 'auto');
});
