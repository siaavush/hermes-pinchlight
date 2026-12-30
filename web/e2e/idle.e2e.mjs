// Idle reset: after IDLE_RESET_MINUTES without messages the next question starts a new Hermes session.
// Run against a mock stack started with IDLE_RESET_MINUTES=0.1 (6 s). Never talks to a real Hermes.
import {readFileSync} from 'node:fs';
import {join} from 'node:path';
import {openApp} from './fake-mic.mjs';

const url = process.env.APP_URL ?? 'http://127.0.0.1:4181';
const dataDir = process.env.DATA_DIR ?? '/tmp/hg-data-idle';
const sessionKey = () => JSON.parse(readFileSync(join(dataDir, 'session.json'), 'utf8')).sessionKey;

let {browser, context, page} = await openApp();
let transcript = '';
const fakeStt = async target =>
  target.route('**/api/stt', route => {
    const text = transcript;
    transcript = '';
    return route.fulfill({json: {text}});
  });
const ask = async text => {
  transcript = text;
  await page.waitForTimeout(700);
  await page.keyboard.press('Enter');
  await page.getByText(text).waitFor({timeout: 10_000});
  await page.getByText('Hello from mock Hermes.').waitFor({timeout: 10_000});
};
const step = async (name, fn) => {
  await fn();
  console.log(`ok - ${name}`);
};

try {
  await fakeStt(page);
  await page.goto(url);
  await page.getByText('Pinch to talk').waitFor({timeout: 10_000});

  let first = '';
  await step('a question keeps the same session while active', async () => {
    await ask('first question');
    first = sessionKey();
    await ask('second question');
    if (sessionKey() !== first) throw new Error('Session changed while active');
  });

  await step('closing the app and coming back before the idle time shows this session\'s turns', async () => {
    await page.close();
    page = await context.newPage();
    await fakeStt(page);
    await page.goto(url);
    await page.getByText('second question').waitFor({timeout: 5000});
    await page.keyboard.press('ArrowLeft');
    await page.getByText('first question').waitFor({timeout: 5000});
    if (sessionKey() !== first) throw new Error('Session changed on reopen');
  });

  await step('with the app open, going idle clears the screen and starts a new session', async () => {
    await page.getByText('New conversation').waitFor({timeout: 15_000});
    await page.getByText('Pinch to talk').waitFor({timeout: 5000});
    if (await page.getByText('second question').count()) throw new Error('Old question still shown');
    await ask('after the break');
    if (sessionKey() === first) throw new Error('Same session after idle');
  });

  await step('closing the app and coming back after the idle time starts a new session', async () => {
    const before = sessionKey();
    await browser.close();
    await new Promise(done => setTimeout(done, 9000));
    ({browser, page} = await openApp());
    await fakeStt(page);
    await page.goto(url);
    await page.getByText('Pinch to talk').waitFor({timeout: 10_000});
    await page.keyboard.press('ArrowLeft');
    if (await page.getByText('after the break').count()) throw new Error('Old turn shown after the idle time');
    await ask('back again');
    if (sessionKey() === before) throw new Error('Same session after reopening');
  });

  console.log('all idle e2e checks passed');
} catch (error) {
  await page.screenshot({path: '.wearables-test/e2e-idle-failure.png'}).catch(() => undefined);
  console.error(error);
  process.exitCode = 1;
} finally {
  await browser.close();
}
