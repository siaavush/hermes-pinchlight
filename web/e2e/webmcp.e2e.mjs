// "Hey Meta, ask Hermes …": Meta AI calls our WebMCP tool. A fake document.modelContext stands in
// for the host and drives the tool the way it does (JSON string in, string out, 10 s limit).
// Run against the mock stack. Never talks to a real Hermes.
import {newConversation, openApp} from './fake-mic.mjs';

const url = process.env.APP_URL ?? 'http://127.0.0.1:4180';
const {browser, context, page} = await openApp();
await newConversation(context, url);
const sent = [];
page.on('websocket', socket => socket.on('framesent', ({payload}) => sent.push(JSON.parse(payload).type)));
const step = async (name, fn) => {
  await fn();
  console.log(`ok - ${name}`);
};

// Fake host: records registrations and runs execute with a JSON-string input and a 10 s deadline.
await page.addInitScript(() => {
  const tools = new Map();
  const sockets = [];
  const NativeSocket = window.WebSocket;
  window.WebSocket = class extends NativeSocket {
    constructor(...args) {
      super(...args);
      sockets.push(this);
    }
  };
  window.__dropSocket = () => sockets.at(-1)?.close(1000);
  document.modelContext = {
    async registerTool(tool, {signal} = {}) {
      if (tools.has(tool.name)) throw new DOMException('Tool already registered', 'InvalidStateError');
      tools.set(tool.name, tool);
      signal?.addEventListener('abort', () => tools.delete(tool.name));
    },
    async getTools() {
      return [...tools.values()];
    },
    async executeTool(tool, input) {
      const deadline = new Promise((_, reject) => setTimeout(() => reject(new Error('tool timed out')), 10_000));
      const result = await Promise.race([tool.execute(input, {signal: new AbortController().signal}), deadline]);
      if (result === undefined) throw new Error('tool returned undefined');
      return typeof result === 'string' ? result : JSON.stringify(result);
    },
  };
});

const logs = [];
await page.route('**/api/log', async route => {
  logs.push(JSON.parse(route.request().postData() ?? '{}'));
  await route.fulfill({status: 204});
});

const call = prompt =>
  page.evaluate(async prompt => {
    const tool = (await document.modelContext.getTools()).find(t => t.name === 'ask_hermes');
    if (!tool) throw new Error('ask_hermes not registered');
    const started = performance.now();
    const result = await document.modelContext.executeTool(tool, JSON.stringify({prompt}));
    return {result, ms: performance.now() - started};
  }, prompt);

try {
  await page.goto(url);
  await page.getByText('Pinch to talk').waitFor({timeout: 10_000});

  await step('registers ask_hermes once with a required prompt and reports it', async () => {
    const tools = await page.evaluate(async () => (await document.modelContext.getTools()).map(t => ({name: t.name, required: t.inputSchema.required, description: t.description})));
    if (tools.length !== 1 || tools[0].name !== 'ask_hermes') throw new Error(`Tools: ${JSON.stringify(tools)}`);
    if (tools[0].required?.[0] !== 'prompt') throw new Error('prompt not required');
    if (!/ask Hermes/.test(tools[0].description)) throw new Error('Description does not mention "ask Hermes"');
    for (let i = 0; i < 20 && !logs.some(l => l.event === 'registered'); i++) await page.waitForTimeout(100);
    if (!logs.some(l => l.event === 'registered' && l.detail.includes('ask_hermes'))) throw new Error(`No registered log: ${JSON.stringify(logs)}`);
  });

  await step('a call returns one short spoken sentence and Hermes answers on screen', async () => {
    const {result, ms} = await call("what's the weather");
    if (!/^Asked Hermes\./.test(result)) throw new Error(`Result: ${result}`);
    if (result.startsWith('{')) throw new Error('Raw JSON returned');
    if (ms > 2000) throw new Error(`Took ${ms} ms`);
    await page.getByText("what's the weather").waitFor({timeout: 5000});
    await page.getByText(/sunny and warm/).waitFor({timeout: 10_000});
  });

  await step('a call right after the connection drops reconnects and still asks', async () => {
    await page.getByText(/sunglasses/).waitFor({timeout: 10_000});
    await page.evaluate(() => window.__dropSocket());
    const {result, ms} = await call('hello there');
    if (!/^Asked Hermes\./.test(result)) throw new Error(`Result: ${result}`);
    if (ms > 6000) throw new Error(`Took ${ms} ms`);
    await page.getByText('Hello from mock Hermes.').waitFor({timeout: 10_000});
  });

  for (const readFirst of [false, true]) {
    await step(`Read aloud tapped ${readFirst ? 'before' : 'after'} a WebMCP call during a drop cannot replay the old answer`, async () => {
      const read = page.getByRole('button', {name: 'Read aloud'});
      await read.waitFor({timeout: 5000});
      sent.length = 0;
      const prompt = readFirst ? 'hello again' : 'hello on reconnect';
      const result = await read.evaluate(async (button, {readFirst, prompt}) => {
        const [tool] = await document.modelContext.getTools();
        window.__dropSocket();
        if (readFirst) button.click();
        const answer = document.modelContext.executeTool(tool, JSON.stringify({prompt}));
        if (!readFirst) button.click();
        return answer;
      }, {readFirst, prompt});
      if (!result.startsWith('Asked Hermes.')) throw new Error(`Result: ${result}`);
      await page.getByText(prompt).waitFor({timeout: 5000});
      await read.waitFor({timeout: 5000});
      if (sent.join() !== 'ask') throw new Error(`Expected only ask on reconnect, sent ${sent.join()}`);
    });
  }

  await step('an empty prompt asks the user what to send', async () => {
    const {result} = await call('  ');
    if (result !== 'Tell me what to ask Hermes.') throw new Error(`Result: ${result}`);
  });

  console.log('all webmcp checks passed');
} catch (error) {
  await page.screenshot({path: '.wearables-test/webmcp-failure.png'});
  throw error;
} finally {
  await browser.close();
}
