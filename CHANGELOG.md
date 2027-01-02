# Changelog

## Unreleased

- **A pinch no longer stops Hermes's work.** Say something and Hermes takes it into account; say nothing and it goes on. Say "stop" to cancel.
- An orange dot shows while the microphone is on.
- Opening the app while Hermes works shows what it is doing, and a request that waits for your approval.
- During a long answer, Hermes says "Still working on it" after 20 seconds of silence, three times, then once a minute. `cue_after_seconds: 0` turns it off.
- An answer that took more than 10 seconds comes with a short chime, also when you come back to the app.
- The display says "Browsing" while Hermes uses a browser, instead of "Working".
- The gateway log notes when an answer was shown and heard, and when it was not. It never holds what was said.

## 0.2.1 (2027-01-01)

Safer approvals. Updating is recommended.

- The whole command is shown. Before, the display cut it after 300 characters, or at three backticks, and it could still be approved.
- **Approve** appears only after you have read to the end. A command too long to show can only be denied.
- Approve works only when the request on the display is the only one waiting. If several wait, Deny refuses them all.
- A request that expired or was answered elsewhere disappears.
- Invisible and text-reversing characters in a command are shown as codes.

## 0.2.0 (2027-01-01)

- **Links work once.** `hermes pinchlight link` now creates a link that signs in one device, once, within 15 minutes.
- **Each device has its own sign-in.** `hermes pinchlight devices` lists them, and `hermes pinchlight sign-out` removes one, or all with `--all`, without a restart.
- **After updating, sign in again:** restart the gateway, run `hermes pinchlight link` and replace the link in the Meta AI app. Old links and sign-ins stop working.
- `hermes pinchlight setup --new-token` is gone. Use `hermes pinchlight sign-out --all`.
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
