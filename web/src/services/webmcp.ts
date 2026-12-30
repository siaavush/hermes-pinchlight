type Tool = {
  name: string;
  description: string;
  inputSchema: Record<string, unknown>;
  annotations?: Record<string, boolean>;
  execute: (input: unknown, options?: {signal?: AbortSignal}) => Promise<string>;
};

type ModelContext = {
  registerTool: (tool: Tool, options?: {signal?: AbortSignal}) => unknown;
  getTools?: () => Promise<Array<{name: string}>>;
};

export const TOOL_NAME = 'ask_hermes';

/** Sends a line to the server journal so device-only WebMCP issues can be seen. */
export function report(event: string, detail = '') {
  void fetch('/api/log', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({event, detail: detail.slice(0, 300)}),
    keepalive: true,
  }).catch(() => undefined);
}

function promptOf(input: unknown) {
  let value: unknown = input;
  if (typeof input === 'string') {
    try {
      value = JSON.parse(input);
    } catch {
      return input.trim();
    }
  }
  if (value && typeof value === 'object' && 'prompt' in value) return String(value.prompt ?? '').trim();
  return '';
}

/**
 * Lets Meta AI hand a request to Hermes ("Hey Meta, ask Hermes …").
 * `ask` resolves true once the request reached the server. Does nothing where WebMCP is off.
 */
export function registerWebMcp(ask: (prompt: string) => Promise<boolean>): () => void {
  const context = (document as Document & {modelContext?: ModelContext}).modelContext;
  if (!context?.registerTool) return () => undefined;
  const controller = new AbortController();
  const tool: Tool = {
    name: TOOL_NAME,
    description:
      "Hermes is the wearer's own AI agent with access to their email, calendar, messages, files, notes, smart home and computer. " +
      'This app IS Hermes. Call this tool for any request that mentions Hermes (for example "ask Hermes …", "tell Hermes …", ' +
      '"Hermes, …") and for any request about the wearer\'s own email, calendar, messages, files, notes, reminders, home or computer. ' +
      'Never answer those yourself and never treat Hermes as a contact to message. Pass the full request as prompt. ' +
      'Hermes shows and speaks its answer itself, so after the call only say the short result sentence.',
    inputSchema: {
      type: 'object',
      properties: {prompt: {type: 'string', description: "The user's request for Hermes, in their own words."}},
      required: ['prompt'],
    },
    annotations: {openWorldHint: true},
    execute: async input => {
      try {
        const prompt = promptOf(input);
        report('call', `${prompt.length} chars`);
        if (!prompt) return 'Tell me what to ask Hermes.';
        const sent = await ask(prompt);
        report(sent ? 'sent' : 'offline');
        return sent ? 'Asked Hermes. The answer is coming up on your display.' : "Hermes isn't reachable right now. Try again in a moment.";
      } catch (error) {
        report('error', String(error));
        return 'Something went wrong sending that to Hermes.';
      }
    },
  };
  try {
    Promise.resolve(context.registerTool(tool, {signal: controller.signal}))
      .then(() => context.getTools?.())
      .then(tools => report('registered', tools ? tools.map(t => t.name).join(',') : 'ok'))
      .catch(error => report('register-failed', String(error)));
  } catch (error) {
    report('register-failed', String(error));
  }
  return () => controller.abort();
}
