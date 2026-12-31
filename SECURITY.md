# Security

## Report a vulnerability

Use **Security → Report a vulnerability** on this repository. Please do not open a public issue. Include how to reproduce it and the commit you tested. Only the latest `main` gets fixes.

## What protects your agent

- **Sign-in:** a 256-bit secret in your private link, exchanged once for an HttpOnly, Secure, SameSite=Lax cookie. The part of the link after `#` never leaves the browser, so it stays out of proxy logs.
- **One user:** the channel accepts only the wearer. There is no pairing, and there are no guests.
- **Same origin:** requests and WebSockets from other websites are refused.
- **No other sites:** a Content-Security-Policy keeps the app from loading or contacting anything else.
- **Camera and location:** used without asking again only while a request the wearer started is running. Everything else needs a Yes on the glasses.
- **Approvals:** Hermes decides what needs approval. Pinchlight only shows the question and passes on the answer.
- **One helper program:** `ffmpeg`, if installed, turns speech from Hermes into MP3. It gets fixed arguments and only audio, never text.
- **Local by default:** the server listens on `127.0.0.1`.

Reachable without signing in: `/healthz`, the sign-in page and its script, the app's name and icon, and `/ws/check`. `hermes pinchlight doctor` uses that last one to confirm that your address reaches your gateway. It answers a one-time challenge and never sends or reveals the secret.

## What it does not protect against

- Someone who has your link, or your unlocked glasses.
- Your tunnel or proxy provider, if it decrypts HTTPS.
- Hidden instructions in content Hermes reads while it works on your request.

If your link leaks, run `hermes pinchlight setup --new-token`, restart the gateway, and add the new link to the glasses. The old link and every signed-in device stop working.
