// Shared Chromium setup for the e2e checks. Never talks to your own Hermes.
import {mkdirSync, readFileSync, writeFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {chromium} from 'playwright';

// Fake mic: 1 s of "speech" (a tone) then 2.5 s of silence, looped by Chromium.
function speechWav(path) {
  const rate = 16_000;
  const samples = Math.round(rate * 3.5);
  const data = Buffer.alloc(samples * 2);
  for (let i = 0; i < rate; i++) data.writeInt16LE(Math.round(Math.sin((2 * Math.PI * 300 * i) / rate) * 12_000), i * 2);
  const header = Buffer.alloc(44);
  header.write('RIFF', 0);
  header.writeUInt32LE(36 + data.length, 4);
  header.write('WAVEfmt ', 8);
  header.writeUInt32LE(16, 16);
  header.writeUInt16LE(1, 20);
  header.writeUInt16LE(1, 22);
  header.writeUInt32LE(rate, 24);
  header.writeUInt32LE(rate * 2, 28);
  header.writeUInt16LE(2, 32);
  header.writeUInt16LE(16, 34);
  header.write('data', 36);
  header.writeUInt32LE(data.length, 40);
  writeFileSync(path, Buffer.concat([header, data]));
}
mkdirSync('.wearables-test', {recursive: true});
const wav = resolve('.wearables-test/speech.wav');
speechWav(wav);

/** The address, token and folders `tests/stack.py --info` wrote. */
export const stack = JSON.parse(readFileSync(process.env.STACK_INFO ?? '/tmp/pinchlight-stack.json', 'utf8'));

let codeUsed = false;

/** Signs in with the single-use link, as a wearer would, and opens Chromium with a fake camera and a microphone that loops 1 s of tone and 2.5 s of silence. */
export async function openApp() {
  const browser = await chromium.launch({
    args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', `--use-file-for-fake-audio-capture=${wav}`],
  });
  const context = await browser.newContext({viewport: {width: 600, height: 600}, permissions: ['camera', 'microphone']});
  const page = await context.newPage();
  if (codeUsed) await context.addCookies([{name: 'pinchlight_session', value: stack.cookie, url: stack.url}]);
  await page.goto(`${stack.url}/#k=${stack.code}`);
  if (!codeUsed) {
    codeUsed = true;
    await page.getByRole('button', {name: 'Pinch to sign in'}).waitFor({timeout: 10_000});
    // The glasses deliver a pinch as Enter.
    await page.keyboard.press('Enter');
  }
  await page.getByText('Pinch to talk').or(page.locator('.message')).first().waitFor({timeout: 10_000});
  await page.goto('about:blank');
  return {browser, context, page};
}

/** The plugin keeps this session's turns for a reopened app, so a suite starts a new conversation. */
export async function newConversation(context, url) {
  const page = await context.newPage();
  await page.goto(new URL('/icon.png', url).href);
  await page.evaluate(
    () =>
      new Promise((resolve, reject) => {
        const socket = new WebSocket(`ws://${location.host}/ws`);
        socket.onerror = reject;
        socket.onmessage = ({data}) => {
          const {type} = JSON.parse(data);
          if (type === 'hello') socket.send(JSON.stringify({type: 'reset'}));
          if (type === 'reset') resolve(socket.close());
        };
      }),
  );
  await page.close();
}
