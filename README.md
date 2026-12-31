# Pinchlight

![Pinchlight](docs/media/banner.png)

Talk to your own [Hermes Agent](https://github.com/NousResearch/hermes-agent) through Meta Ray-Ban Display glasses.

Pinch and ask. Hermes answers on the display and reads the answer aloud. It can look through the camera, check where you are, and ask you before it runs something risky.

> **Unofficial.** Pinchlight is an independent project. It is not affiliated with or endorsed by Nous Research, Meta or EssilorLuxottica.

## Before you install

Pinchlight connects a camera, a microphone and your agent to the internet. This is what it does:

| | |
|---|---|
| **The link is a key** | Anyone with your private link can use your agent as you. They can read what it can read, run its tools and approve its actions. Keep the link secret. `hermes pinchlight setup --new-token` replaces it. |
| **Listener** | While the gateway runs, a web server listens on `127.0.0.1:8660`. |
| **Public address** | The glasses need an HTTPS address, so you make that listener reachable with a tunnel or proxy of your choice. That provider can see the traffic it decrypts. |
| **Camera** | During a request you started, Hermes can take a photo or a clip of up to 8 seconds without asking again. Scheduled jobs and other chats must get your Yes on the glasses first. |
| **Location** | The same rules as the camera. |
| **Microphone** | Off until you pinch. The recording goes to the speech-to-text provider set in Hermes and is then deleted from Pinchlight's folder. |
| **Speech** | Answers go to the text-to-speech provider set in Hermes. If that is a cloud service, it receives the text. |
| **Photos** | Your photos go to the AI model you use in Hermes. Hermes keeps received photos in its media cache under its own rules. Pinchlight keeps copies of images Hermes *shows you* for 7 days. |
| **Stored on disk** | The link's secret, in Hermes's secret store. The current conversation's ID. Your conversations are stored by Hermes, like any other chat. |

Pinchlight has no telemetry, does not update itself, runs no shell commands, and makes no network calls of its own.

**People around you:** tell them when you use the camera or microphone, never cover the recording light, and do not use Pinchlight to film people secretly or to identify them. Meta's [Acceptable Use Policy](https://wearables.developer.meta.com/acceptable-use-policy/) applies to you too.

The Pinchlight authors receive none of your data. [PRIVACY.md](PRIVACY.md) says where it goes and how to delete it.

One risk to know about: if something Hermes reads during your request (an email, a web page) contains hidden instructions, it could try to use the camera or your location. Use a careful model, and keep Hermes's approvals on.

## Requirements

- Hermes 1.1.1 or later, with a model set up and the gateway running.
- Plugins running in-process (`plugins.isolation: in_process`, the default). Hermes does not run chat channels in an isolated host.
- Speech-to-text and text-to-speech [set up in Hermes](https://hermes-agent.nousresearch.com/docs/user-guide/features/tts).
- Optional: `ffmpeg`, and a speech provider Hermes can stream from, such as ElevenLabs or OpenAI. Answers then start playing while the speech is still being made.
- A model that can see images, or a vision model set up in Hermes, for the camera.
- Meta Ray-Ban Display glasses on software v131 or later. For camera and microphone: a [verified Wearables developer account](https://wearables.developer.meta.com/docs/develop/verification/), your Meta account set as a test account, and Developer Mode on in the Meta AI app.

## Set up

1. Install the plugin and create your link:

   ```bash
   hermes plugins install siaavush/hermes-pinchlight --enable
   hermes pinchlight setup --url https://glasses.example.com
   hermes gateway restart
   ```

2. Point your tunnel or proxy at `http://127.0.0.1:8660`. It must pass WebSockets, and either keep the `Host` header or set `X-Forwarded-Host`. For example:

   - **Cloudflare Tunnel:** `hostname: glasses.example.com` → `service: http://127.0.0.1:8660`
   - **Tailscale Funnel:** `tailscale funnel 8660`
   - **Caddy:** `glasses.example.com { reverse_proxy 127.0.0.1:8660 }`

   Do not add a login page such as Cloudflare Access in front. The glasses cannot get past it, and Pinchlight has its own sign-in.

3. Check it: `curl https://glasses.example.com/healthz` prints `{"ok": true}`.

4. Run `hermes pinchlight link` and send the link to your phone. In the Meta AI app, go to **App Settings → Apps → Web Apps → Connect Web App**, paste it and save. Then open **Pinchlight** on the glasses.

## Use it

- **Pinch once** to talk. Silence or another pinch sends.
- **Pinch while Hermes is busy or speaking** to stop it and talk.
- **Pinch three times** for a new conversation. After 30 minutes of silence, the next question also starts fresh.
- **Swipe left or right** to look through earlier questions and answers.
- "What is this in front of me", "read this" and "record a video" use the camera right away. "Let me type" opens a keyboard. "Read it again" repeats the answer. These shortcuts work in English and Persian; in other languages, just ask.

Scheduled jobs can deliver to the glasses with `--deliver pinchlight`. If the app is closed, Hermes is told the message did not arrive.

## Tools for the agent

`pinchlight_capture_photo`, `pinchlight_record_clip`, `pinchlight_get_location`, `pinchlight_show_card` and `pinchlight_confirm`. They are on for glasses conversations and off elsewhere, unless you turn them on with `hermes tools`.

## Settings

Under `plugins.entries.pinchlight.settings` in `config.yaml`. Restart the gateway after a change.

| Setting | Default | |
|---|---|---|
| `public_url` | | Your HTTPS address, used to print the link |
| `host`, `port` | `127.0.0.1`, `8660` | Where Pinchlight listens |
| `idle_reset_minutes` | `30` | Silence before a new conversation. `0` turns it off |
| `cue_after_seconds` | `3` | Wait before "One moment, checking email." `0` turns it off |
| `stream_speech` | `true` | Play speech while it is being made. Turn it off if it stutters on your glasses |
| `languages` | | The languages you speak, such as `en, fa`. Drops one- and two-word phrases heard in another language, or heard unclearly, which are usually noise. Common answers such as "yes" and "stop" are always kept. Empty keeps everything |
| `image_days` | `7` | How long to keep images Hermes showed |

## Known limits

- The first answer after a gateway restart takes several seconds longer, while Hermes loads.
- Without `ffmpeg` or a provider that can stream, speech starts only after a whole sentence is made.
- The first sentence is spoken on its own and later ones in groups. Inside a group, the highlight is an estimate and can be slightly early or late.
- The tone carries over between groups only with ElevenLabs (not its Eleven v3 models) and a Hermes newer than 1.1.2. Otherwise it can shift a little.
- Hermes listens for English unless told otherwise. If you speak another language or several, set `stt.language` to `""` so your speech-to-text provider detects it.
- With Hermes 1.1.2 or older, or a speech-to-text provider that does not report the language, `languages` can only compare alphabets, so it cannot tell English from Spanish.
- `hermes send --to pinchlight` does not work, because only the running gateway is connected to the glasses.
- The Hermes plugin SDK is in beta. A Hermes update may need an Pinchlight update.

## Remove it

`hermes plugins remove pinchlight`, then remove the app in the Meta AI app and close your tunnel.

## Development

`web/` is the app's source; `static/` is its unminified build, which ships with the plugin.

```bash
(cd web && npm ci && npm test && npm run build)   # rebuilds static/
export HERMES_SRC=~/hermes-agent                   # a checkout prepared with `uv sync` and pytest
PYTHONPATH=$HERMES_SRC $HERMES_SRC/.venv/bin/python -m pytest tests --ignore tests/test_gateway.py
scripts/test-gateway.sh                            # a real gateway with a scripted model
scripts/test-browser.sh                            # the same, in Chromium
```

The tests use throwaway Hermes homes and never touch your own.

## License

[Apache 2.0](LICENSE). See [NOTICE](NOTICE) and [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
