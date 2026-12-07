<!-- Please read CONTRIBUTING.md first. Keep host-specific values, serial numbers and tokens out of the diff and out of this description. -->

## What and why

<!-- One or two sentences. Link the issue if there is one. -->

## How I verified it

<!-- The exact commands you ran and what they printed. Name the test files. -->

## What I could not verify

<!-- Hardware, Docker builds, root-run paths, a real LAN. "Nothing" is a valid answer only for changes that have no such path. -->

## Checklist

- [ ] The change does one thing.
- [ ] `python3 scripts/check-no-host-values.py` exits 0, and I checked the diff for my own host values, serial numbers, addresses and tokens.
- [ ] `python3 scripts/run-synthetic-tests --web` passes, or I explain above what fails and why.
- [ ] New behaviour has a test that runs without hardware, or I explain above why it cannot.
- [ ] Documentation is updated; links resolve; names and counts quoted from code are still true.
- [ ] No file listed in `config/audio-boot-inputs.json` changed, or I say above which and why.
- [ ] No new dependency, or it is pinned in `requirements.txt` and `requirements.lock` and justified above.
- [ ] `CHANGELOG.md` has an entry under "Unreleased" for anything a user would notice.

## Safety

- [ ] This change does **not** weaken a safety check, widen a permission, add a restart policy to a generation container, publish a control socket, or let anything start sound or raise volume without the documented authority.

<!-- If you cannot tick the box above, describe the effect here first, before anything else. -->
