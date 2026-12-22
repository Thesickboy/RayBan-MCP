# Contributing / Contribuer

Thanks for helping! / Merci de ton aide ! English or French, both are fine.

## Ways to help

- **Test on real hardware** and open an issue with the **Hardware test report** template: glasses
  model and firmware, iPhone model and iOS version, free or paid Apple account, what worked and what
  did not (`cli-anything-rayban --json status` output is very useful; remove your token and IP
  addresses). Most wanted right now: video streaming, conversation mode, and the paid-account Wi-Fi
  build. Working setups are added to the *Tested hardware* table of the README.
- **Setup docs**: if a step of the README (Sideloadly, Meta developer verification…) did not match
  what you saw, tell us what the screen said instead.
- **iOS build failures**: attach the `error:` lines from the `build-log` artifact.
- **Pull requests**: bug fixes, the Android bridge, an English UI for the app, new tools…

## Ground rules

- Keep the HTTP contract in `docs/bridge-protocol.md` as the single source of truth. If you change
  a route, update the doc, the mock bridge (`tests/mock_bridge.py`) and the tests in the same PR.
- Python: run `python -m pytest` in `rayban/agent-harness` before pushing (CI runs it on Ubuntu
  and Windows).
- CLI commands must keep supporting `--json` (CLI-Anything convention).
- Never commit tokens, IP addresses, IPA files, Apple certificates or provisioning profiles.
- Developer mode in Meta AI needs your own identity-verified Meta developer account: never share
  accounts, test links or verification documents in issues.
- Privacy first: no feature should capture photos or audio without an explicit user request.
