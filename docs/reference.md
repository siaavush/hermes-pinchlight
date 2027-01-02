# Settings, tools and limits

Back to the [README](../README.md).

## Settings

Under `plugins.entries.pinchlight.settings` in `config.yaml`. Restart the gateway after a change.

| Setting | Default | |
|---|---|---|
| `public_url` | | Your HTTPS address, used to print the link |
| `host`, `port` | `127.0.0.1`, `8660` | Where Pinchlight listens |
| `idle_reset_minutes` | `30` | Silence before a new conversation. `0` turns it off |
| `cue_after_seconds` | `3` | Wait before "One moment, checking email." A longer silence brings "Still working on it." `0` turns both off |
| `stream_speech` | `true` | Play speech while it is being made. Turn it off if it stutters on your glasses |
| `languages` | | The languages you speak, such as `en, fa`. Drops one- and two-word phrases heard in another language, or heard unclearly, which are usually noise. Common answers such as "yes" and "stop" are always kept. Empty keeps everything |
| `image_days` | `7` | How long to keep images Hermes showed |

## Commands

| `hermes pinchlight …` | |
|---|---|
| `setup --url https://…` | Prepares Hermes and saves your public address |
| `doctor` | Checks the setup. `--speech` also says and hears one sentence |
| `link` | Creates a link that signs in one device, once, within 15 minutes. Any earlier unused link stops working |
| `devices` | Lists the signed-in devices |
| `sign-out NUMBER` | Signs out one device. `--all` signs out every device and cancels the unused link |

Links and sign-outs work without restarting the gateway.

## Tools for the agent

`pinchlight_capture_photo`, `pinchlight_record_clip`, `pinchlight_get_location`, `pinchlight_show_card` and `pinchlight_confirm`. They are on for glasses conversations and off elsewhere, unless you turn them on with `hermes tools`.

## Known limits

- The Meta AI app keeps the link you added, but that link works only once. If the glasses lose their sign-in, for example after a reset or a year without use, create a new link and replace the old one there.
- The first answer after a gateway restart takes several seconds longer, while Hermes loads.
- Without `ffmpeg` or a provider that can stream, speech starts only after a whole sentence is made.
- The first sentence is spoken on its own and later ones in groups. Inside a group, the highlight is an estimate and can be slightly early or late.
- The tone carries over between groups only with ElevenLabs (not its Eleven v3 models) and a Hermes newer than 1.1.2. Otherwise it can shift a little.
- Hermes listens for English unless told otherwise. If you speak another language or several, set `stt.language` to `""` so your speech-to-text provider detects it.
- With Hermes 1.1.2 or older, or a speech-to-text provider that does not report the language, `languages` can only compare alphabets, so it cannot tell English from Spanish.
- Words you add while Hermes works reach it after its current step. Once it is writing its answer, or if your words need the camera, they stop it and start a new question.
- `hermes send --to pinchlight` does not work, because only the running gateway is connected to the glasses.
- The Hermes plugin SDK is in beta. A Hermes update may need a Pinchlight update.
- Plugins must run in-process (`plugins.isolation: in_process`, the default). Hermes does not run chat channels in an isolated host.
