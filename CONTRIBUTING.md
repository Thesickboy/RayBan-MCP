# Contributing / Contribuer

Thanks for helping! / Merci de ton aide ! English or French, both are fine.

## Ways to help

- **Test on real hardware** and open an issue with: glasses model and firmware, iPhone model and
  iOS version, free or paid Apple account, what worked and what did not (`cli-anything-rayban
  --json status` output is very useful; remove your token).
- **iOS build failures**: attach the `error:` lines from the `build-log` artifact.
- **Pull requests**: bug fixes, the Android bridge, an English UI for the app, new tools…

## Ground rules

- Keep the HTTP contract in `docs/bridge-protocol.md` as the single source of truth. If you change
  a route, update the doc, the mock bridge (`tests/mock_bridge.py`) and the tests in the same PR.
- Python: run `python -m pytest` in `rayban/agent-harness` before pushing (CI runs it on Ubuntu
  and Windows).
- CLI commands must keep supporting `--json` (CLI-Anything convention).
- Never commit tokens, IPA files, Apple certificates or provisioning profiles.
- Privacy first: no feature should capture photos or audio without an explicit user request.
