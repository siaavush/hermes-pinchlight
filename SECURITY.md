# Security

## Report a vulnerability

Use **Security → Report a vulnerability** on this repository. Please do not open a public issue. Include how to reproduce it and the commit you tested. Only the latest `main` gets fixes.

## What protects your agent

- **Single-use links:** a link holds a random 256-bit code that works once, within 15 minutes. Only one unused link exists at a time. The part after `#` is never in a web address sent to a server, so it stays out of proxy logs. It is used only when someone presses the button, so a preview does not use it up.
- **Separate sign-ins:** each device gets its own random 256-bit sign-in, in an HttpOnly, Secure, SameSite=Lax cookie. It ends after a year without use, or when you sign the device out. Only hashes of codes and sign-ins are stored.
- **One user:** the channel accepts only the wearer. There is no pairing, and there are no guests.
- **Same origin:** requests and WebSockets from other websites are refused.
- **No other sites:** a Content-Security-Policy keeps the app from loading or contacting anything else.
- **Camera and location:** used without asking again only while a request the wearer started is running. Everything else needs a Yes on the glasses.
- **Approvals:** Hermes decides what needs approval. Pinchlight shows the whole command and offers Approve only after you have read to the end, and only when that request is the only one waiting. A command too long to show can only be denied. Invisible characters are shown as codes.
- **One helper program:** `ffmpeg`, if installed, turns speech from Hermes into MP3. It gets fixed arguments and only audio, never text.
- **Local by default:** the server listens on `127.0.0.1`.

Reachable without signing in: `/healthz`, the sign-in page and its script, the app's name and icon, and `/ws/check`. `hermes pinchlight doctor` uses that last one to confirm that your address reaches your gateway. It answers a one-time challenge and never sends or reveals the key, and the key cannot sign anyone in.

## What it does not protect against

- Someone who uses your link before you do, or has your unlocked glasses.
- Your tunnel or proxy provider, if it decrypts HTTPS.
- Hidden instructions in content Hermes reads while it works on your request.

If an unused link leaks, run `hermes pinchlight link`: the old one stops working. If it was already used, or you lose a device, find it with `hermes pinchlight devices` and run `hermes pinchlight sign-out NUMBER`, or `--all`. It can send nothing more from then on, and an open app is disconnected within half a minute. No restart is needed.
