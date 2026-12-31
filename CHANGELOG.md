# Changelog

## 0.1.0 (unreleased)

First version, rebuilt from Hermes Glasses as a Hermes platform plugin.

- The glasses are a Hermes channel. No separate relay, API server or MCP server.
- Speech uses the providers set in Hermes, and starts while it is still being made when the provider can stream and `ffmpeg` is installed.
- After the first one, sentences are spoken in groups, for a steadier tone.
- Optional filter for short stray phrases in an alphabet you do not use.
- Hermes's approvals and questions show on the display.
- Scheduled jobs can deliver to the glasses.
