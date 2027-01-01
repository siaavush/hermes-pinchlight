# Changelog

## Unreleased

- The gateway log notes each sign-in and the browser it came from, never the key.

## 0.1.2 (2026-12-31)

- New `hermes pinchlight doctor`: checks the gateway, your public address, live connections, speech and photo support, and says how to fix what is wrong. `--speech` also says and hears one sentence.

## 0.1.1 (2026-12-31)

- Documentation only: a shorter, clearer README, with settings, limits and development notes moved to `docs/`, and a new banner.

## 0.1.0 (2026-12-31)

First version, rebuilt from Hermes Glasses as a Hermes platform plugin.

- The glasses are a Hermes channel. No separate relay, API server or MCP server.
- Speech uses the providers set in Hermes, and starts while it is still being made when the provider can stream and `ffmpeg` is installed.
- After the first one, sentences are spoken in groups, for a steadier tone.
- With ElevenLabs and a Hermes newer than 1.1.2, the tone carries over from one group to the next.
- Optional filter for short stray phrases in a language you do not speak. It uses the language the speech service detected when Hermes passes it on, and the alphabet otherwise.
- Hermes's approvals and questions show on the display.
- Scheduled jobs can deliver to the glasses.
