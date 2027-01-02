// End-to-end check against tests/stack.py: a real gateway with a scripted model.
// Uses Chromium's fake camera and microphone. Never talks to your own Hermes.
import {readFileSync} from 'node:fs';
import {newConversation, openApp, stack} from './fake-mic.mjs';

const {url} = stack;
// The parts do not depend on each other, so they can run at the same time. Without PART, all of them run.
const runs = part => !process.env.PART || process.env.PART === part;
let {browser, context, page} = await openApp();
await newConversation(context, url);
const errors = [];
page.on('pageerror', error => errors.push(error.message));
let audioCalls = 0;
const elsewhere = new Set();
page.on('request', request => {
  if (!/^(data|blob|about):/.test(request.url()) && new URL(request.url()).host !== new URL(url).host) elsewhere.add(request.url());
  if (request.url().includes('/audio/')) audioCalls++;
});
// Lets a step cut the connection and keep it down for a while, like a phone losing signal,
// slow down what arrives, fake a server message, or act like an older server without heartbeats.
await context.addInitScript(() => {
  const NativeSocket = window.WebSocket;
  window.__offline = false;
  window.__oldServer = false;
  window.__sockets = [];
  window.WebSocket = class extends NativeSocket {
    constructor(url, ...rest) {
      // Refused by the server. Another address would be blocked by the page's security policy instead.
      super(window.__offline ? `ws://${location.host}/offline` : url, ...rest);
      window.__sockets.push(this);
    }
    send(data) {
      if (window.__held && JSON.parse(data).type === 'ask') window.__earlyAsk = true;
      super.send(data);
    }
    set onmessage(handler) {
      super.onmessage = handler && (event => {
        if (window.__oldServer) {
          const message = JSON.parse(event.data);
          if (message.type === 'ping') return;
          delete message.epoch;
          delete message.latest;
          delete message.seq;
          event = new MessageEvent('message', {data: JSON.stringify(message)});
        }
        if (window.__held) window.__held.push(() => handler.call(this, event));
        else handler.call(this, event);
      });
    }
  };
  window.__dropSocket = () => window.__sockets.at(-1)?.close(1000);
  window.__push = message => window.__sockets.at(-1)?.dispatchEvent(new MessageEvent('message', {data: JSON.stringify(message)}));
});

const step = async (name, fn) => {
  await fn();
  console.log(`ok - ${name}`);
};
const button = title => page.getByRole('button', {name: title, exact: true});

// Each transcript is heard once, by the next utterance; everything else is silence to STT.
let transcript = '';
let sttCalls = 0;
await page.route('**/api/stt', route => {
  sttCalls++;
  const text = transcript;
  transcript = '';
  return route.fulfill({json: {text}});
});
const say = text => {
  transcript = text;
};
const waitFor = async (check, ms, what) => {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (await check()) return;
    await page.waitForTimeout(200);
  }
  throw new Error(`Timed out: ${what}`);
};

try {
  await page.goto(url);
  // Tap to talk: one quick pinch starts listening; silence sends.
  const listening = () => page.getByRole('button', {name: 'Pinch to send', exact: true}).waitFor({timeout: 5000});
  const pinch = async text => {
    say(text);
    await page.waitForTimeout(700); // past the triple-pinch window of the previous press
    await page.keyboard.press('Enter');
    await listening();
  };
  const triplePinch = async () => {
    for (let i = 0; i < 3; i++) {
      await page.keyboard.press('Enter');
      await page.waitForTimeout(250);
    }
  };
  const enterDown = () => page.evaluate(() => window.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true})));

  await step('idle shows only the goo and the pinch hint', async () => {
    await page.getByText('Pinch to talk').waitFor({timeout: 10_000});
    for (const gone of ['New', 'Ask', 'Photo', 'Video', 'Type']) {
      if (await button(gone).count()) throw new Error(`${gone} button still shown`);
    }
    if (await page.getByLabel('Message to Hermes').count()) throw new Error('Keyboard shown by default');
  });

  await step('the goo has focus on open, so the first pinch talks', async () => {
    const focused = await page.evaluate(() => Boolean(document.activeElement?.closest('.goo-slot')));
    if (!focused) throw new Error(`Focus on open is ${await page.evaluate(() => document.activeElement?.outerHTML.slice(0, 80))}`);
  });

  await step('the mic stays off until a pinch', async () => {
    await page.waitForTimeout(4000);
    if (sttCalls) throw new Error('Listened without a pinch');
  });

  await step('a quick pinch talks and silence sends', async () => {
    await pinch('tell me a joke');
    await page.getByText('tell me a joke').waitFor({timeout: 10_000});
    await page.getByText('Hello from mock Hermes.').waitFor({timeout: 10_000});
    if (sttCalls !== 1) throw new Error(`Expected 1 STT call, got ${sttCalls}`);
  });

  if (runs('connection')) {
    await step('Read aloud plays the last answer again', async () => {
      await button('Read aloud').waitFor({timeout: 10_000});
      const before = audioCalls;
      await button('Read aloud').click();
      await waitFor(async () => audioCalls > before, 5000, 'replayed answer audio');
    });

    await step('Read aloud tapped during a short drop plays once the connection is back', async () => {
      await button('Read aloud').waitFor({timeout: 10_000});
      const before = audioCalls;
      await page.evaluate(() => {
        window.__offline = true;
        window.__dropSocket();
      });
      await page.waitForTimeout(1000);
      await button('Read aloud').click();
      await page.evaluate(() => {
        window.__offline = false;
      });
      await waitFor(async () => audioCalls > before, 8000, 'replayed answer audio after the drop');
      if (await page.getByText('Connecting to Hermes').count()) throw new Error('A short drop showed Connecting to Hermes');
    });

    await step('a connection lost mid-answer heals quietly and the answer still arrives', async () => {
      await pinch('what is the weather like');
      await page.getByText(/It is sunny and warm/).waitFor({timeout: 10_000});
      await page.evaluate(() => {
        window.__offline = true;
        window.__dropSocket();
      });
      // Mock Hermes finishes the answer while the app is offline.
      await page.waitForTimeout(2500);
      if (await page.getByText(/Bring sunglasses/).count()) throw new Error('The answer arrived while offline');
      if (await page.getByText('Connecting to Hermes').count()) throw new Error('A short drop showed Connecting to Hermes');
      await page.evaluate(() => {
        window.__offline = false;
      });
      await page.getByText(/Bring sunglasses/).waitFor({timeout: 10_000});
    });

    await step('a question asked while offline waits for the connection and gets only its own answer', async () => {
      await pinch('weather again please');
      await page.getByText('weather again please').waitFor({timeout: 10_000});
      await waitFor(async () => !(await page.getByText(/Bring sunglasses/).count()), 5000, 'the previous answer to clear');
      await page.getByText(/It is sunny and warm/).waitFor({timeout: 10_000});
      await page.evaluate(() => {
        window.__offline = true;
        window.__dropSocket();
        window.__leaked = false;
        new MutationObserver(() => {
          if (document.body.innerText.includes('Bring sunglasses')) window.__leaked = true;
        }).observe(document.body, {subtree: true, childList: true, characterData: true});
      });
      await pinch('hello while offline');
      await page.waitForTimeout(3000);
      await page.evaluate(() => {
        window.__offline = false;
      });
      await page.getByText('hello while offline').waitFor({timeout: 10_000});
      await page.getByText('Hello from mock Hermes.').waitFor({timeout: 15_000});
      if (await page.evaluate(() => window.__leaked)) throw new Error('The old answer was shown for the new question');
    });

    await step('a question sent while a reconnect still catches up gets only its own answer', async () => {
      await pinch('what is the weather like');
      await page.getByText(/It is sunny and warm/).waitFor({timeout: 10_000});
      await page.evaluate(() => {
        window.__offline = true;
        window.__dropSocket();
      });
      // Typing needs no connection; mock Hermes finishes the weather answer meanwhile.
      await pinch('let me type');
      const input = page.getByLabel('Message to Hermes');
      await input.waitFor({timeout: 10_000});
      // Hold hello and the missed frames separately so the new ask must wait through both.
      await page.evaluate(() => {
        window.__held = [];
        window.__offline = false;
      });
      await page.waitForFunction(() => window.__held.length > 1, null, {timeout: 10_000});
      await input.fill('hello after catch-up');
      await input.press('Enter');
      await page.evaluate(() => {
        window.__leaked = false;
        window.__held.shift()(); // hello
      });
      await page.waitForTimeout(1250); // past the old one-second fallback
      if (await page.evaluate(() => window.__earlyAsk)) throw new Error('Sent a question before catch-up finished');
      await page.evaluate(() => {
        const held = window.__held;
        window.__held = null;
        for (const deliver of held) deliver();
      });
      await page.getByText('Hello from mock Hermes.').waitFor({timeout: 10_000});
      if (await page.evaluate(() => window.__leaked)) throw new Error('The resent old answer was shown for the new question');
      await button('Read aloud').waitFor({timeout: 10_000}); // finished and spoken, so the next drop loses nothing
    });

    await step('failed retries do not push back the offline notice', async () => {
      await page.evaluate(() => {
        window.__offline = true;
        window.__dropSocket();
      });
      const dropped = Date.now();
      await page.getByText('Connecting to Hermes').waitFor({timeout: 12_000});
      const shownAfter = Date.now() - dropped;
      await page.evaluate(() => {
        window.__offline = false;
      });
      await button('Reconnect').click();
      await waitFor(async () => !(await page.getByText('Connecting to Hermes').count()), 5000, 'the reconnect');
      if (shownAfter < 3900 || shownAfter > 5500) throw new Error(`Offline notice came after ${shownAfter} ms, expected about 4000`);
    });

    await step('answer audio that arrives while the display is off plays when it is back on', async () => {
      const setVisible = visible =>
        page.evaluate(shown => {
          Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => (shown ? 'visible' : 'hidden')});
          document.dispatchEvent(new Event('visibilitychange'));
        }, visible);
      // Use a playable local WAV instead of the stack's short tone.
      await page.route('**/audio/held', route => route.fulfill({path: '.wearables-test/speech.wav', contentType: 'audio/wav'}));
      await setVisible(false);
      const hidden = audioCalls;
      await page.evaluate(() => {
        const NativeAudio = window.Audio;
        window.Audio = class extends NativeAudio {
          constructor(src) {
            super(src);
            window.__clip = this;
            window.Audio = NativeAudio;
          }
        };
        window.__push({type: 'final', text: 'Hidden answer', audio: 'held'});
      });
      await page.getByText('Hidden answer').waitFor({timeout: 5000});
      if (audioCalls !== hidden || await page.evaluate(() => Boolean(window.__clip))) throw new Error('Loaded audio while hidden');
      await setVisible(true);
      await page.waitForFunction(() => window.__clip?.src.endsWith('/audio/held') && window.__clip.currentTime > 0, null, {timeout: 5000});
      await page.locator('strong', {hasText: 'Hidden answer'}).waitFor({timeout: 3000});
      await setVisible(false);
      await page.locator('strong').waitFor({state: 'detached', timeout: 3000});
      await setVisible(true);
      await page.locator('strong', {hasText: 'Hidden answer'}).waitFor({timeout: 3000});
    });
  }

  if (runs('talking')) {
    await step('a second pinch sends right away', async () => {
      await pinch('how far is the moon');
      await page.waitForTimeout(600);
      await page.keyboard.press('Enter');
      await page.getByText('how far is the moon').waitFor({timeout: 10_000});
    });

    await step('pinching while Hermes is answering stops it and listens', async () => {
      await pinch('this is a slow one');
      await page.getByText('this is a slow one').waitFor({timeout: 10_000});
      await page.waitForTimeout(500);
      await pinch('never mind, hello');
      await page.getByText('never mind, hello').waitFor({timeout: 10_000});
      await page.getByText('Hello from mock Hermes.').waitFor({timeout: 15_000});
    });

    await step('"let me type" opens the keyboard', async () => {
      await pinch('let me type');
      const input = page.getByLabel('Message to Hermes');
      await input.waitFor({timeout: 10_000});
      await input.fill('hello there');
      await input.press('ArrowRight');
      await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Send', null, {timeout: 3000});
      await page.keyboard.press('ArrowLeft');
      await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Message to Hermes', null, {timeout: 3000});
      await page.getByText('never mind, hello').waitFor();
      await page.keyboard.press('Enter');
      await page.getByText('Hello from mock Hermes.').waitFor({timeout: 10_000});
      if (await input.count()) throw new Error('Keyboard still open after sending');
    });

    await step('a late Read aloud response is ignored after switching turns', async () => {
      await button('Read aloud').waitFor();
      await page.evaluate(() => { window.__held = []; });
      await button('Read aloud').click();
      await page.waitForFunction(() => window.__held.length > 0);
      await page.keyboard.press('ArrowLeft');
      await page.getByText('never mind, hello').waitFor();
      const before = audioCalls;
      await page.evaluate(() => {
        const held = window.__held;
        window.__held = null;
        for (const deliver of held) deliver();
      });
      await page.waitForTimeout(300);
      if (audioCalls !== before) throw new Error('Played audio from another turn');
      await page.keyboard.press('ArrowRight');
      await page.getByText('hello there').waitFor();
    });

    await step('approval card works', async () => {
      await pinch('approve deleting the old files');
      await page.getByText('rm -rf /tmp/pinchlight-test-notes.txt').waitFor({timeout: 10_000});
      await button('Approve').click();
      await page.getByText('Deleted.').waitFor({timeout: 10_000});
    });

    await step('a long command must be read to the end before it can be approved', async () => {
      await pinch('approve deleting the old files, padding 1500');
      await button('Read on').waitFor({timeout: 10_000});
      if (await button('Approve').count()) throw new Error('Approve offered before the whole command was shown');
      await page.screenshot({path: '.wearables-test/approval-unread.png'});
      await button('Read on').focus();
      for (let i = 0; i < 30 && (await button('Read on').count()); i++) {
        await page.keyboard.press('Enter');
        await page.waitForTimeout(300);
      }
      await button('Approve').waitFor({timeout: 2000});
      const focused = await page.evaluate(() => document.activeElement?.textContent || document.activeElement?.getAttribute('aria-label'));
      if (!/Deny/.test(focused)) throw new Error(`Focus is on ${focused}, not on Deny`);
      await page.screenshot({path: '.wearables-test/approval-read.png'});
      await button('Approve').click();
      await page.getByText('Deleted.').waitFor({timeout: 10_000});
    });

    await step('a command too long to show can only be denied', async () => {
      await pinch('approve deleting the old files, padding 4000');
      await page.getByText('It is too long to show here').waitFor({timeout: 10_000});
      if (await button('Approve').count()) throw new Error('Approve offered for a command that was cut');
      await button('Deny').click();
      await page.getByText('Okay, I left it.').waitFor({timeout: 10_000});
    });

    await step('"what is this in front of me" captures and sends a photo', async () => {
      await pinch('What is this in front of me?');
      await page.getByAltText('Captured photo sent to Hermes').waitFor({timeout: 15_000});
      await page.getByText(/I can see your attachment|I see an image of \d+ bytes/).waitFor({timeout: 15_000});
    });

    await step('"record a video" shows the live camera, then the last frame', async () => {
      await pinch('record a video of this');
      const live = page.getByLabel('Recording for Hermes');
      await live.waitFor({timeout: 10_000});
      const t0 = await live.evaluate(v => v.currentTime);
      await page.waitForTimeout(1500);
      const playing = await live.evaluate((v, start) => !v.paused && v.currentTime > start && v.videoWidth > 0, t0);
      if (!playing) throw new Error('Live view is not playing');
      await page.getByAltText('Captured photo sent to Hermes').waitFor({timeout: 10_000});
      if (await live.count()) throw new Error('Live view still shown after recording');
    });

    await step('first pinch talks even when focus sits on the answer area', async () => {
      await page.evaluate(() => document.querySelector('[aria-label="Hermes conversation"]')?.focus());
      const onArea = await page.evaluate(() => document.activeElement?.getAttribute('aria-label'));
      if (onArea !== 'Hermes conversation') throw new Error(`Could not focus the answer area (${onArea})`);
      await pinch('focus was on the answer');
      await page.getByText('focus was on the answer').waitFor({timeout: 10_000});
    });

    await step('a long pinch (volume twist) does nothing', async () => {
      const before = sttCalls;
      await page.keyboard.down('Enter');
      await page.waitForTimeout(1500);
      await page.keyboard.up('Enter');
      await page.waitForTimeout(2500);
      if (sttCalls !== before) throw new Error('A long pinch was sent');
      if (await page.getByRole('button', {name: 'Pinch to send', exact: true}).count()) throw new Error('Still listening');
    });

    await step('a long pinch sent as repeating keydowns does nothing', async () => {
      const before = sttCalls;
      for (let i = 0; i < 20; i++) {
        await enterDown();
        await page.waitForTimeout(60);
      }
      await page.waitForTimeout(2500);
      if (sttCalls !== before) throw new Error('Repeats were sent');
    });

    await step('a click on the goo talks too', async () => {
      say('what time is it');
      await page.getByRole('button', {name: 'Pinch to talk', exact: true}).click();
      await page.getByText('what time is it').waitFor({timeout: 10_000});
    });

    await step('images Hermes attaches with MEDIA: are shown, not their paths', async () => {
      await pinch(`show me ${stack.picture}`);
      const image = page.getByAltText('Image from Hermes');
      await image.waitFor({timeout: 10_000});
      await page.waitForFunction(() => document.querySelector('.answer-image')?.naturalWidth > 0, null, {timeout: 5000});
      await page.getByText('Here it is.').waitFor();
      if (await page.getByText(/MEDIA:|hosts\.png/).count()) throw new Error('A MEDIA path is shown');
      if ((await image.count()) !== 1) throw new Error('Expected exactly one image');
      await page.screenshot({path: '.wearables-test/e2e-media.png'});
    });

    await step('a card can show an image too', async () => {
      const src = await page.getByAltText('Image from Hermes').getAttribute('src');
      await page.evaluate(path => window.__push({type: 'request', id: 'x', kind: 'card', args: {title: 'Doorbell', body: `Someone is here\nMEDIA:${path}`}}), src);
      await page.getByText('Doorbell').waitFor({timeout: 5000});
      await waitFor(async () => (await page.getByAltText('Image from Hermes').count()) === 2, 5000, 'the image on the card');
      if (await page.getByText('MEDIA:').count()) throw new Error('A MEDIA path is shown on the card');
      await page.screenshot({path: '.wearables-test/e2e-card.png'});
    });

    await step('background noise is not sent to Hermes', async () => {
      await pinch('[background noise]');
      await page.getByText("Didn't catch that").waitFor({timeout: 10_000});
      if (await page.getByText('[background noise]').count()) throw new Error('Noise was sent as a question');
    });

    await step('long answers start speaking before the answer is finished', async () => {
      const audio = [];
      const onRequest = request => {
        if (request.url().includes('/audio/')) audio.push(Date.now());
      };
      page.on('request', onRequest);
      await pinch('how is the weather');
      await page.getByText('Bring sunglasses.').waitFor({timeout: 15_000});
      const answered = Date.now();
      await page.waitForTimeout(1000);
      page.off('request', onRequest);
      if (!audio.length || audio[0] > answered - 1000) throw new Error(`First audio was not early (${audio.map(t => t - answered)})`);
      // Later sentences are spoken together when they arrive close to each other.
      if (audio.length < 2 || audio.length > 3) throw new Error(`Expected 2 or 3 clips, got ${audio.length}`);
    });

    await step('tool calls show a friendly label', async () => {
      await pinch('are the lights on');
      await page.getByText('Checking your home').waitFor({timeout: 10_000});
      if (await page.getByText(/mcp_|ha_light_state/).count()) throw new Error('Raw tool name shown');
      await page.getByText('The living room lights are on.').waitFor({timeout: 10_000});
    });

    await step('three quick pinches start a new conversation', async () => {
      const before = sttCalls;
      await triplePinch();
      await page.getByText('New conversation').waitFor({timeout: 5000});
      await page.getByText('Pinch to talk').waitFor({timeout: 5000});
      await page.waitForTimeout(2000);
      if (sttCalls !== before) throw new Error('Triple pinch sent audio');
      if (await page.getByAltText('Captured photo sent to Hermes').count()) throw new Error('Preview not cleared');
    });

    await step('after a triple pinch, a pinch talks again', async () => {
      await page.waitForTimeout(800);
      await pinch('hello again');
      await page.getByText('hello again').waitFor({timeout: 10_000});
    });

    await page.screenshot({path: '.wearables-test/e2e-idle.png'});

    await step('an offline reset waits for confirmation and stays cleared after reopening', async () => {
      await button('Read aloud').waitFor();
      const success = page.getByText('New conversation', {exact: true});
      await success.waitFor({state: 'hidden'});
      await page.evaluate(() => {
        window.__offline = true;
        window.__dropSocket();
      });
      await triplePinch();
      const checkPending = async () => {
        if (await success.count()) throw new Error('Reported a reset before the server confirmed it');
        if (!(await page.getByText('hello again', {exact: true}).count())) throw new Error('Cleared unconfirmed history');
      };
      await checkPending();
      await page.evaluate(() => {
        window.__held = [];
        window.__offline = false;
      });
      await page.waitForFunction(() => window.__held.length > 0, null, {timeout: 5000});
      await page.evaluate(() => window.__held.shift()()); // hello
      await page.waitForFunction(() => window.__held.length > 0, null, {timeout: 5000});
      await checkPending();
      await page.evaluate(() => window.__held.shift()()); // reset acknowledgement
      await success.waitFor({timeout: 3000});
      await page.getByText('Pinch to talk').waitFor();
      await page.close();
      page = await context.newPage();
      page.on('pageerror', error => errors.push(error.message));
      await page.addInitScript(() => (window.__held = []));
      await page.goto(url);
      await page.waitForFunction(() => window.__held.length > 0, null, {timeout: 5000});
      await page.evaluate(() => {
        const held = window.__held;
        window.__held = null;
        for (const deliver of held) deliver();
      });
      await page.getByText('Pinch to talk').waitFor({timeout: 5000});
      await page.keyboard.press('ArrowLeft');
      if (await page.locator('.message').count()) throw new Error('History returned after a confirmed reset');
    });
  }

  if (runs('working')) {
    const dot = page.getByLabel('Microphone on');
    const work = page.getByText('Checking your home');
    const answer = page.getByText('The attic light is on.');
    const stops = [];
    page.on('websocket', socket => socket.on('framesent', frame => {
      if (/"type":"stop"/.test(frame.payload)) stops.push(frame.payload);
    }));

    await step('an orange dot shows exactly while the microphone is on', async () => {
      if (await dot.count()) throw new Error('Dot shown before listening');
      await pinch('hello dot');
      await dot.waitFor({timeout: 2000});
      const look = await dot.evaluate(element => {
        const {x, y, width, height} = element.getBoundingClientRect();
        return {color: getComputedStyle(element).backgroundColor, top: element === document.elementFromPoint(x + width / 2, y + height / 2)};
      });
      if (look.color !== 'rgb(235, 110, 0)' || !look.top) throw new Error(`Dot: ${JSON.stringify(look)}`);
      await page.screenshot({path: '.wearables-test/listening-compact.png'});
      await page.getByText('hello dot').waitFor({timeout: 10_000});
      if (await dot.count()) throw new Error('Dot still shown after listening');
      await page.getByText('Hello from mock Hermes.').waitFor({timeout: 10_000});
    });

    await step('pinching during work and saying nothing lets it go on', async () => {
      await pinch('is the attic light on');
      await work.waitFor({timeout: 10_000});
      await pinch('');
      await dot.waitFor({timeout: 2000});
      if (!(await work.count())) throw new Error('The work is hidden while listening');
      await page.screenshot({path: '.wearables-test/listening-working.png'});
      await page.waitForTimeout(700);
      await page.keyboard.press('Enter');
      await page.getByText('Still working', {exact: true}).waitFor({timeout: 5000});
      await work.waitFor({timeout: 2000});
      await answer.waitFor({timeout: 15_000});
      await button('Read aloud').waitFor({timeout: 10_000});
    });

    await step('words said during work are added to it', async () => {
      await pinch('is the attic light on');
      await work.waitFor({timeout: 10_000});
      await pinch('hello lamp');
      await page.getByText('is the attic light on\nhello lamp').waitFor({timeout: 10_000});
      await work.waitFor({timeout: 1000});
      await page.getByText('Hello from mock Hermes.').waitFor({timeout: 20_000});
      await button('Read aloud').waitFor({timeout: 10_000});
    });

    await step('reopening the app during work shows it, and the answer comes', async () => {
      await pinch('is the attic light on');
      await work.waitFor({timeout: 10_000});
      await page.goto('about:blank');
      await page.goto(url);
      await work.waitFor({timeout: 5000});
      await page.getByText('is the attic light on', {exact: true}).waitFor({timeout: 1000});
      await page.screenshot({path: '.wearables-test/reopened-working.png'});
      const before = audioCalls;
      await answer.waitFor({timeout: 15_000});
      await waitFor(async () => audioCalls > before, 5000, 'the answer to be spoken');
      await button('Read aloud').waitFor({timeout: 10_000});
    });

    await step('reopening the app shows an approval that waits', async () => {
      await pinch('approve deleting the old files');
      await button('Approve').waitFor({timeout: 10_000});
      await page.goto('about:blank');
      await page.goto(url);
      await button('Approve').click({timeout: 5000});
      await page.getByText('Deleted.').waitFor({timeout: 10_000});
      await button('Read aloud').waitFor({timeout: 10_000});
    });

    await step('coming back after a long time shows what changed meanwhile', async () => {
      const hello = {type: 'hello', session: JSON.parse(readFileSync(stack.session, 'utf8')).sessionKey, busy: true};
      const turns = [{question: 'earlier question', answer: 'earlier answer'}];
      const current = {question: 'new work', answer: '', label: 'Browsing', writing: false, seconds: 700};
      await page.evaluate(message => window.__push(message), {...hello, turns, current});
      await page.getByText('new work').waitFor({timeout: 3000});
      await page.getByText('Browsing', {exact: true}).waitFor({timeout: 1000});
      await page.evaluate(message => window.__push(message), {...hello, turns, busy: false});
      await page.getByText('earlier answer').waitFor({timeout: 3000});
      await button('Read aloud').waitFor({timeout: 3000});
    });

    if (stops.length) throw new Error('A pinch stopped Hermes');

    await step('saying stop during work cancels it', async () => {
      await pinch('is the attic light on');
      await work.waitFor({timeout: 10_000});
      await pinch('stop');
      await work.waitFor({state: 'detached', timeout: 12_000});
      await page.waitForTimeout(12_000);
      if (await answer.count()) throw new Error('The cancelled work still answered');
    });

    await step('a pinch silences the answer being read, and its text still arrives', async () => {
      const before = audioCalls;
      await pinch('what is the weather like');
      await waitFor(async () => audioCalls > before, 10_000, 'speech');
      await page.keyboard.press('Enter');
      await dot.waitFor({timeout: 2000});
      const silenced = audioCalls;
      await page.waitForTimeout(600);
      await page.keyboard.press('Enter');
      await page.getByText(/Bring sunglasses/).waitFor({timeout: 10_000});
      await button('Read aloud').waitFor({timeout: 5000});
      await page.waitForTimeout(1500);
      if (audioCalls > silenced) throw new Error('The silenced answer went on');
      await button('Read aloud').click();
      await waitFor(async () => audioCalls > silenced, 5000, 'Read aloud');
    });
  }

  if (runs('timing')) {
    await step('a slow answer comes with a chime, and the server log says it was shown and heard', async () => {
      // A page opened while an answer is still coming logs that answer too.
      await button('Read aloud').waitFor({timeout: 10_000});
      const slow = await context.newPage();
      const logged = [];
      let asked = 0;
      slow.on('request', request => request.url().endsWith('/api/log') && logged.push(JSON.parse(request.postData())));
      await slow.addInitScript(() => {
        window.__notes = [];
        const original = AudioContext.prototype.createOscillator;
        AudioContext.prototype.createOscillator = function () {
          const tone = original.call(this);
          window.__notes.push(tone);
          return tone;
        };
      });
      const notes = () => slow.evaluate(() => window.__notes.map(tone => tone.frequency.value));
      await slow.goto(url);
      await slow.getByText('Pinch to talk').or(slow.locator('.message')).first().waitFor({timeout: 10_000});
      const askAndHear = async (question, answer) => {
        await slow.route('**/api/stt', route => route.fulfill({json: {text: question}}));
        await slow.keyboard.press('Enter');
        await slow.getByText(answer).waitFor({timeout: 30_000});
        asked++;
        for (const event of ['answer shown', 'answer heard']) {
          await waitFor(() => logged.filter(each => each.event === event).length === asked, 10_000, `"${event}" in the log`);
        }
      };
      await askAndHear('tell me a joke', 'Hello from mock Hermes.');
      if ((await notes()).join() !== '660,880') throw new Error(`A quick answer chimed: ${await notes()}`);
      await slow.waitForTimeout(700);
      await askAndHear('is the attic light on', 'The attic light is on.');
      if ((await notes()).join() !== '660,880,660,880,660,880,1320') throw new Error(`Notes: ${await notes()}`);
      const shown = logged.filter(each => each.event === 'answer shown').map(each => each.detail);
      if (shown.length !== 2 || !/^1[0-9] s after/.test(shown[1])) throw new Error(`Logged: ${JSON.stringify(logged)}`);
      if (JSON.stringify(logged).includes('attic')) throw new Error('The log holds what was said');
      await slow.close();
    });

    // Fake time from here on, in a new page.
    const timed = await context.newPage();
    timed.on('pageerror', error => errors.push(error.message));
    await timed.clock.install();

    await step('continuous speech sends automatically at 60 s', async () => {
      await timed.goto(url);
      await timed.route('**/api/stt', route => route.fulfill({json: {text: ''}}));
      await timed.evaluate(() => {
        // Keep the meter above the speech threshold through the fake mic's pauses.
        AnalyserNode.prototype.getFloatTimeDomainData = samples => {
          samples.fill(0.1);
          window.__firstSample ??= performance.now();
          window.__speechMs = performance.now() - window.__firstSample;
        };
      });
      await timed.getByRole('button', {name: 'Pinch to talk', exact: true}).click();
      await timed.waitForFunction(() => window.__speechMs >= 300);
      const sent = timed.waitForRequest('**/api/stt', {timeout: 5000});
      await timed.clock.fastForward(58_000);
      await sent;
      const ms = await timed.evaluate(() => window.__speechMs);
      if (ms < 59_000 || ms > 61_000) throw new Error(`Sent after ${ms} ms of speech`);
    });

    await timed.addInitScript(() => (window.__held = []));
    await timed.goto(url);
    const sockets = () => timed.evaluate(() => window.__sockets.length);
    const expectReplacement = async () => {
      const before = await sockets();
      await timed.clock.fastForward(70_000);
      await timed.clock.runFor(1000);
      await waitFor(async () => (await sockets()) === before + 1, 5000, 'a new socket after 70 s of silence');
      await waitFor(() => timed.evaluate(() => window.__held.length > 0), 5000, 'the new hello');
      await timed.evaluate(() => window.__held.shift()());
    };

    await step('a socket that goes silent before hello is replaced', async () => {
      await waitFor(() => timed.evaluate(() => window.__held.length > 0), 5000, 'the first hello');
      await timed.evaluate(() => (window.__held = []));
      await expectReplacement();
    });

    await step('a socket that goes silent before its first ping is replaced', expectReplacement);

    await step('a healthy socket with heartbeats survives a 77 s+ turn with no answer yet', async () => {
      const before = await sockets();
      await timed.evaluate(() => {
        window.__held = null;
        window.__push({type: 'status', phase: 'thinking'});
      });
      for (let i = 0; i < 4; i++) {
        await timed.clock.fastForward(25_000);
        await timed.evaluate(() => window.__push({type: 'ping'}));
      }
      await timed.waitForTimeout(500);
      if ((await sockets()) !== before) throw new Error('A socket that got heartbeats was dropped');
      if (await timed.getByText('Connecting to Hermes').count()) throw new Error('Showed Connecting to Hermes');
      await timed.getByText('Thinking').waitFor({timeout: 1000});
    });

    await step('an older server without heartbeats is never dropped for silence', async () => {
      await timed.evaluate(() => {
        window.__oldServer = true;
        window.__held = [];
        window.__dropSocket();
      });
      await timed.clock.runFor(1000);
      await waitFor(() => timed.evaluate(() => window.__held.length > 0), 5000, 'the legacy hello');
      await timed.evaluate(() => window.__held.shift()());
      const before = await sockets();
      await timed.clock.fastForward(100_000);
      await timed.waitForTimeout(500);
      if ((await sockets()) !== before) throw new Error('A quiet older server was dropped');
    });
  }

  if (elsewhere.size) throw new Error(`Contacted another site: ${[...elsewhere].join(' ')}`);
  if (await page.locator('link[rel=preconnect]').count()) throw new Error('Preconnects to another site');
  if (errors.length) throw new Error(`Page errors: ${errors.join(' | ')}`);
  console.log('all e2e checks passed');
} catch (error) {
  await page.screenshot({path: '.wearables-test/e2e-failure.png'});
  console.error(error);
  process.exitCode = 1;
} finally {
  await browser.close();
}
