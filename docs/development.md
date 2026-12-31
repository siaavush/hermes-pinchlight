# Development

Back to the [README](../README.md).

`web/` is the app's source; `static/` is its unminified build, which ships with the plugin.

```bash
(cd web && npm ci && npm test && npm run build)   # rebuilds static/
export HERMES_SRC=~/hermes-agent                   # a checkout prepared with `uv sync` and pytest
PYTHONPATH=$HERMES_SRC $HERMES_SRC/.venv/bin/python -m pytest tests --ignore tests/test_gateway.py
scripts/test-gateway.sh                            # a real gateway with a scripted model
scripts/test-browser.sh                            # the same, in Chromium
```

The tests use throwaway Hermes homes and never touch your own.
