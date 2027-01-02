# Pinchlight

![Pinchlight: your own Hermes agent on Meta Ray-Ban Display glasses, with no companion app](docs/media/banner.png)

**Your own AI agent, in your glasses. No companion app.**

Pinchlight runs directly on Meta Ray-Ban Display glasses. Install one [Hermes](https://github.com/NousResearch/hermes-agent) plugin, add a private link once, and pinch to talk. The answer appears on the display and is read aloud.

> **Unofficial.** Pinchlight is an independent project. It is not affiliated with or endorsed by Nous Research, Meta or EssilorLuxottica.

## What you can do

- **Ask about what you see.** "What is this in front of me?" or "Read this."
- **Use everything your Hermes can already do.** It is the same agent, with the same memory and tools. If it can check your calendar or your home, you can now ask from your glasses.
- **Stay in control.** When Hermes asks for approval, you see the whole action and choose Approve or Deny.
- **Hear from your agent.** Scheduled jobs can show up on the display while the app is open.
- **Speak your language.** Use any language your speech provider supports, including right-to-left ones.

| Ask | Approve | Any language |
|:---:|:---:|:---:|
| ![A question about the weather and its answer](docs/media/answer.png) | ![A request to approve an action, with Approve and Deny buttons](docs/media/approval.png) | ![A question and answer in Persian](docs/media/persian.png) |

## Why Pinchlight

- **No companion app.** There is no phone app to build, install or update. Pinchlight is a web app that your own Hermes serves to the glasses.
- **Nothing extra to run.** One plugin inside the Hermes gateway: no separate server and no separate voice service. Speech uses the providers you already set up in Hermes.
- **Easy updates.** Update the plugin, restart the gateway and reopen the app. Your glasses stay signed in.
- **Yours.** You host it. There is no Pinchlight account, no telemetry, and the authors receive none of your data.

## What you need

- **Meta Ray-Ban Display glasses** on software v131 or later.
- **A verified [Wearables developer account](https://wearables.developer.meta.com/docs/develop/verification/)**, for the camera and microphone. Set your Meta account as a test account and turn on Developer Mode in the Meta AI app.
- **Hermes 1.1.1 or later**, with the gateway running and [speech set up](https://hermes-agent.nousresearch.com/docs/user-guide/features/tts). To use the camera, you also need a model that can see images, or a vision model set up in Hermes.
- **An HTTPS address** that reaches your Hermes, such as a Cloudflare Tunnel or Tailscale Funnel.

Optional: with `ffmpeg` and a speech provider that can stream, such as ElevenLabs or OpenAI, answers start playing sooner.

## Know the risks

Pinchlight connects a camera, a microphone and your agent to the internet. Three things matter most:

1. **A signed-in device can use your agent as you**, including approving its actions. Each link signs in one device, once, within 15 minutes. Keep it secret until you have used it.
2. **Hermes can use the camera and your location during a request you started**, without asking again. Anything else needs your Yes on the glasses first.
3. **Hidden instructions are a risk.** An email or web page Hermes reads during your request could try to misuse that access. Use a careful model and keep Hermes's approvals on.

See [everything it can access](#everything-it-can-access) before you install.

## Set up

Apart from turning on Developer Mode, you only need the Meta AI app for step 4, to add the link.

1. **Install the plugin and set it up**, with your own address:

   ```bash
   hermes plugins install siaavush/hermes-pinchlight --enable
   hermes pinchlight setup --url https://glasses.example.com
   hermes gateway restart
   ```

2. **Point your tunnel or proxy at `http://127.0.0.1:8660`.** For example:

   - **Cloudflare Tunnel:** `hostname: glasses.example.com` → `service: http://127.0.0.1:8660`
   - **Tailscale Funnel:** `tailscale funnel 8660`
   - **Caddy:** `glasses.example.com { reverse_proxy 127.0.0.1:8660 }`

   It must pass WebSockets, and either keep the `Host` header or set `X-Forwarded-Host`. Do not put a login page such as Cloudflare Access in front: the glasses cannot get past it, and Pinchlight has its own sign-in.

3. **Check it.** This tests your address, live connections and speech settings, and says how to fix what is wrong:

   ```bash
   hermes pinchlight doctor
   ```

   Add `--speech` to also say and hear one sentence. Paid speech providers charge for it.

4. **Add it to your glasses.** Run `hermes pinchlight link` and send the link to your phone. In the Meta AI app, go to **App Settings → Apps → Web Apps → Connect Web App**, paste it and save. Then open **Pinchlight** on the glasses and pinch to sign in.

   The link works once, for 15 minutes. If it was used or has expired, run the command again, and replace the link in the Meta AI app.

## Use it

| Do this | To |
|---|---|
| **Pinch once** | Talk. Silence or another pinch sends. An orange dot shows that the microphone is on |
| **Pinch while Hermes works** | Add something. It takes your words into account, and goes on if you say nothing. Say "stop" to cancel |
| **Pinch while Hermes speaks** | Silence it and talk |
| **Pinch three times** | Start a new conversation. This also happens after 30 minutes of silence |
| **Swipe left or right** | Look through earlier questions and answers |

**Shortcuts:** "What is this in front of me", "read this" and "record a video" use the camera right away. "Let me type" opens a keyboard. "Read it again" repeats the answer. These work in English and Persian; in other languages, just ask.

**Scheduled jobs:** add `--deliver pinchlight` to send a job to the glasses. If the app is closed, Hermes is told the message did not arrive.

## Good to know

- Something not working? Run `hermes pinchlight doctor`.
- Lost your glasses? `hermes pinchlight devices` lists what is signed in, and `hermes pinchlight sign-out NUMBER` signs one out.
- The first answer after a gateway restart takes several seconds longer.
- Hermes listens for English unless told otherwise. For another language, or several, set `stt.language` to `""` so your speech provider detects it.
- The Hermes plugin SDK is in beta. A Hermes update may need a Pinchlight update.

More: [settings, agent tools and all known limits](docs/reference.md).

## Everything it can access

| | |
|---|---|
| **Signed-in devices** | A signed-in device can use your agent as you. It can read what your agent can read, run its tools and approve its actions. A link signs in one device, once, within 15 minutes. `hermes pinchlight sign-out` removes one device, or all with `--all`. |
| **Listener** | While the gateway runs, a web server listens on `127.0.0.1:8660`. |
| **Public address** | The glasses need an HTTPS address, so you make that listener reachable with a tunnel or proxy of your choice. That provider can see the traffic it decrypts. |
| **Camera** | During a request you started, Hermes can take a photo or a clip of up to 8 seconds without asking again. Scheduled jobs and other chats must get your Yes on the glasses first. |
| **Location** | The same rules as the camera. |
| **Microphone** | Off until you pinch. The recording goes to the speech-to-text provider set in Hermes and is then deleted from Pinchlight's folder. |
| **Speech** | Answers go to the text-to-speech provider set in Hermes. If that is a cloud service, it receives the text. |
| **Photos** | Your photos go to the AI model you use in Hermes. Hermes keeps received photos in its media cache under its own rules. Pinchlight keeps copies of images Hermes *shows you* for 7 days. |
| **Stored on disk** | A key that proves to `doctor` that an address reaches your gateway, in Hermes's secret store. A list of signed-in devices: browser, when added and last used, and hashes that cannot be used to sign in. The current conversation's ID. Your conversations are stored by Hermes, like any other chat. |

Pinchlight has no telemetry, does not update itself, and makes no network calls of its own, except that `hermes pinchlight doctor` opens your own address when you run it. The only other program it runs is `ffmpeg`, if installed, to encode speech.

**People around you:** tell them when you use the camera or microphone, never cover the recording light, and do not use Pinchlight to film people secretly or to identify them. Meta's [Acceptable Use Policy](https://wearables.developer.meta.com/acceptable-use-policy/) applies to you too.

[PRIVACY.md](PRIVACY.md) says where your data goes and how to delete it. [SECURITY.md](SECURITY.md) says how access is protected and how to report a problem.

## Remove it

`hermes plugins remove pinchlight`, then remove the app in the Meta AI app and close your tunnel.

## Development and license

[docs/development.md](docs/development.md) covers building and testing. Licensed under [Apache 2.0](LICENSE); see [NOTICE](NOTICE) and [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
