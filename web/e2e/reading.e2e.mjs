// Run against tests/stack.py. Plays the local mic fixture in place of the stack's speech.
import assert from 'node:assert/strict';
import {newConversation, openApp, stack} from './fake-mic.mjs';

const {url} = stack;
let {browser, context, page} = await openApp();
await newConversation(context, url);
const sent = [];
const errors = [];
const watch = target => {
  target.on('pageerror', error => errors.push(error.message));
  target.on('websocket', socket => socket.on('framesent', ({payload}) => sent.push(JSON.parse(payload))));
};
watch(page);
await context.addInitScript(() => {
  document.modelContext = {registerTool: tool => { window.ask = prompt => tool.execute({prompt}); }};
  // Every sentence that was highlighted, in order. One clip can hold several.
  window.spoken = [];
  const note = () => {
    const strong = document.querySelector('strong');
    const clip = window.plays.at(-1);
    if (!strong || !clip) return;
    const key = [strong.textContent, strong.previousSibling?.textContent.length ?? 0].join('|');
    const last = window.spoken.at(-1);
    if (last?.clip !== clip || last.key !== key) window.spoken.push({clip, key});
  };
  addEventListener('DOMContentLoaded', () => new MutationObserver(note).observe(document.body, {childList: true, subtree: true, characterData: true}));
  const NativeAudio = window.Audio;
  window.plays = [];
  window.Audio = class extends NativeAudio {
    constructor(src) {
      super(src);
      this.addEventListener('playing', () => {
        if (window.plays.at(-1) !== this) window.plays.push(this);
      });
    }
  };
  // Room to scroll outside the app, like a WebView whose page is taller than the display.
  addEventListener('DOMContentLoaded', () => document.body.append(Object.assign(document.createElement('div'), {style: 'height: 200px'})));
});
let release;
let audioRequests = 0;
const delayed = new Promise(resolve => { release = resolve; });
await context.route('**/audio/*', async route => {
  audioRequests++;
  await delayed;
  await route.fulfill({path: '.wearables-test/speech.wav', contentType: 'audio/wav'});
});

let region, active, read, englishAnswer;
const english = 'سلام from New York! The number is 123, not ۱۲۴.';
const bind = () => {
  region = page.getByLabel('Hermes conversation');
  active = region.locator('strong');
  read = page.getByRole('button', {name: 'Read aloud'});
  englishAnswer = region.getByText(english, {exact: true});
};
bind();
const ask = async prompt => assert.match(await page.evaluate(text => window.ask(text), prompt), /^Asked Hermes/);
const shot = name => page.screenshot({path: `.wearables-test/${name}.png`});
const playing = async n => {
  await page.waitForFunction(n => {
    const clip = window.plays.at(-1);
    return window.spoken.length === n && clip.currentTime > 0 && !clip.paused && document.querySelector('strong');
  }, n, {timeout: 12_000});
  assert.equal(await active.count(), 1);
  return active.evaluate(el => ({
    text: el.textContent,
    start: el.previousSibling?.textContent.length ?? 0,
    bold: Number(getComputedStyle(el).fontWeight) > Number(getComputedStyle(el.parentElement).fontWeight),
    top: el.getBoundingClientRect().top,
    bottom: el.getBoundingClientRect().bottom,
  }));
};
const position = () => region.evaluate(el => el.scrollTop);
// Where the avatar sits and how far the page outside the app has scrolled.
const avatar = async () => {
  const rect = await page.locator('.goo-slot').boundingBox();
  assert.ok(rect && rect.height > 0 && rect.y >= 0 && rect.y + rect.height <= page.viewportSize().height);
  assert.equal(await page.evaluate(() => document.scrollingElement.scrollTop), 0, 'the outer page must not scroll');
  return Math.round(rect.y);
};
const checkScrolling = async (clip, resting, suffix = '') => {
  const middle = await playing(clip);
  const bounds = await region.boundingBox();
  assert.ok(middle.top >= bounds.y && middle.bottom <= bounds.y + bounds.height);
  const followed = await position();
  assert.ok(followed > 0, 'speech scrolls the conversation');
  assert.equal(await avatar(), resting, 'following the voice scrolls only the text');
  await shot(`reading-follow${suffix}`);
  await region.focus();
  await page.keyboard.press('ArrowUp');
  await page.waitForFunction(y => document.querySelector('[aria-label="Hermes conversation"]').scrollTop < y, followed);
  await playing(clip + 1);
  const paused = await position();
  assert.ok(paused < followed);
  const last = await playing(clip + 3);
  assert.ok(last.bold && last.text.endsWith('!'));
  assert.equal(await position(), paused, 'manual scrolling pauses follow but not emphasis');
  assert.equal(await avatar(), resting, 'manual scrolling keeps the avatar in place');
  await shot(`reading-manual${suffix}`);
};
const prompt = 'Hermes نمونه فارسی را بخوان، لطفاً.';

try {
  await page.goto(url);
  await page.getByText('Pinch to talk').waitFor();
  assert.ok(await page.evaluate(() => document.scrollingElement.scrollHeight > innerHeight), 'the page outside the app can scroll');
  await ask(prompt);
  await page.getByText(/Meta Ray-Ban/).waitFor();
  assert.equal(await active.count(), 0, 'a queued clip must not highlight');
  assert.deepEqual(await region.locator('.message').evaluateAll(elements => elements.map(el => getComputedStyle(el).direction)), ['rtl', 'rtl']);
  assert.ok(await region.evaluate(el => el.scrollHeight > el.clientHeight && el.scrollWidth === el.clientWidth));
  release();
  const first = await playing(1);
  assert.ok(first.bold && first.text.startsWith('Meta Ray-Ban'));
  const resting = await avatar();
  await shot('reading-persian');
  const second = await playing(2);
  const third = await playing(3);
  assert.equal(second.text, third.text);
  assert.ok(third.start > second.start, 'the second occurrence should be bold');
  await checkScrolling(5, resting);
  await read.waitFor();
  assert.equal(await active.count(), 0);
  console.log('ok - final-only playback, wrapped RTL text, repeated sentences, follow and manual override');

  await ask(`Mock final: ${english}`);
  await englishAnswer.waitFor();
  assert.equal(await englishAnswer.evaluate(el => getComputedStyle(el).direction), 'ltr');
  await playing(9);
  await shot('reading-english');
  await page.keyboard.press('ArrowLeft');
  await page.getByText(prompt).waitFor();
  assert.equal(await active.count(), 0);
  assert.ok(await page.evaluate(() => window.plays.at(-1).paused));
  await read.focus();
  await page.keyboard.press('ArrowLeft');
  await page.getByText(prompt).waitFor();
  await shot('reading-history');
  await page.setViewportSize({width: 420, height: 700});
  const before = sent.length;
  await page.keyboard.press('Enter');
  await playing(10);
  const tall = await avatar();
  assert.deepEqual(sent.slice(before).map(m => m.type), ['replay']);
  assert.ok(sent.at(-1).text.startsWith('Meta Ray-Ban'));
  await checkScrolling(14, tall, '-tall');
  console.log('ok - replay follows and manual scrolling pauses at 420x700 with the avatar fixed');
  await page.setViewportSize({width: 600, height: 600});
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowRight');
  await englishAnswer.waitFor();
  assert.equal(await position(), 0);
  assert.equal(await avatar(), resting);
  assert.equal(await active.count(), 0);
  await page.keyboard.press('ArrowLeft');
  await page.getByText(prompt).waitFor();
  console.log('ok - LTR text, bounded history, selected replay, no duplicate turn or stale audio');

  await ask('weather please');
  await page.getByText('weather please').waitFor();
  assert.match((await playing(18)).text, /^It is sunny/);
  await page.keyboard.press('ArrowLeft');
  await englishAnswer.waitFor();
  await page.waitForTimeout(2100); // mock Hermes finishes the live turn
  assert.equal(await active.count(), 0);
  assert.equal(await page.evaluate(() => window.spoken.length), 18);
  await englishAnswer.waitFor();
  await page.keyboard.press('ArrowRight');
  await page.getByText(/Bring sunglasses/).waitFor();
  await ask('Read it again');
  assert.match((await playing(19)).text, /^It is sunny/);
  await page.getByText('weather please').waitFor();
  await page.keyboard.press('ArrowLeft');
  await englishAnswer.waitFor();
  console.log('ok - live text stays separate while browsing and voice repeat adds no turn');

  await ask('check lights twice');
  assert.match((await playing(20)).text, /^Let me check/);
  // The final text drops the note before the tool; until it arrives, offsets still count that note.
  await region.getByText('سلام؟ سلام؟', {exact: true}).waitFor();
  assert.equal((await playing(21)).start, 0);
  assert.equal((await playing(22)).start, 'سلام؟ '.length);
  await page.evaluate(() => {
    const clip = window.plays.at(-1);
    clip.src = 'data:audio/wav;base64,AAAA';
    clip.load();
  });
  await page.waitForFunction(() => window.plays.at(-1).error);
  await read.waitFor();
  assert.equal(await active.count(), 0);
  console.log('ok - repeated streamed sentences stay aligned after a tool preamble, audio errors clear emphasis');

  // Close the app and open it again within the session: its turns come back and nothing is spoken.
  const reopen = async () => {
    await page.close();
    page = await context.newPage();
    watch(page);
    bind();
    await page.goto(url);
  };
  const asked = sent.filter(m => m.type === 'ask').length;
  const heard = audioRequests;
  await reopen();
  await page.getByText('check lights twice').waitFor();
  await region.getByText('سلام؟ سلام؟', {exact: true}).waitFor();
  await read.waitFor();
  await page.waitForTimeout(1500);
  assert.equal(await page.evaluate(() => window.plays.length), 0, 'reopening speaks nothing');
  assert.equal(audioRequests, heard);
  assert.equal(await region.locator('.message').count(), 2, 'one prompt and answer on screen');
  for (const shown of ['weather please', english, prompt]) {
    await page.keyboard.press('ArrowLeft');
    await region.getByText(shown, {exact: true}).waitFor();
  }
  await page.keyboard.press('ArrowLeft');
  await page.getByText(prompt).waitFor();
  await shot('reading-reopened');
  await read.focus();
  const from = sent.length;
  await page.keyboard.press('Enter');
  const again = await playing(1);
  assert.ok(again.bold && again.text.startsWith('Meta Ray-Ban'));
  const reopenedAvatar = await avatar();
  await playing(5);
  assert.ok(await position() > 0);
  assert.equal(await avatar(), reopenedAvatar);
  assert.deepEqual(sent.slice(from).map(m => m.type), ['replay']);
  for (let i = 0; i < 3; i++) await page.keyboard.press('ArrowRight');
  await page.getByText('check lights twice').waitFor();
  assert.equal(await active.count(), 0);
  assert.ok(await page.evaluate(() => window.plays.at(-1).paused));
  assert.equal(sent.filter(m => m.type === 'ask').length, asked, 'history never asks Hermes');
  console.log('ok - reopening shows this session\'s turns, browses and reads them without asking Hermes or speaking');

  // Opened again mid-answer: the partial answer shows, the rest streams in once and its speech stays aligned.
  await ask('weather please');
  await region.getByText(/Expect a high/).waitFor();
  await reopen();
  await page.getByText('weather please').waitFor();
  await region.getByText(/Expect a high/).waitFor();
  const full = 'It is sunny and warm in Amsterdam today. Expect a high of twenty degrees. Bring sunglasses.';
  await region.getByText(full, {exact: true}).waitFor();
  const live = await playing(1);
  assert.ok(['Expect a high of twenty degrees.', 'Bring sunglasses.'].includes(live.text), live.text);
  assert.equal(live.start, full.indexOf(live.text));
  await page.keyboard.press('ArrowLeft');
  await page.getByText('check lights twice').waitFor();
  console.log('ok - reopening mid-answer keeps the live answer and its speech in sync, with no duplicate turn');

  await ask('New conversation');
  await page.getByText('Pinch to talk').waitFor();
  await page.keyboard.press('ArrowLeft');
  assert.equal(await region.locator('.message').count(), 0);
  await reopen();
  await page.getByText('Pinch to talk').waitFor();
  await page.waitForTimeout(500);
  await page.keyboard.press('ArrowLeft');
  assert.equal(await region.locator('.message').count(), 0, 'a new conversation leaves nothing to reopen');
  assert.deepEqual(errors, []);
  console.log('ok - reset clears history, also after reopening');
} finally {
  await browser.close();
}
