<!-- Please read CONTRIBUTING.md first. Keep host-specific values, serial numbers and tokens out of the diff and out of this description. -->

## What and why

<!-- One or two sentences. Link the issue if there is one. -->

## How I verified it

<!-- The exact commands you ran and what they printed. Name the test files. -->

## What I could not verify

<!-- Hardware, Docker builds, root-run paths, a real LAN. "Nothing" is a valid answer only for changes that have no such path. -->

## Speaker safety

Tick what still holds after this change, also if the change does not touch it. **If you cannot tick a box, say so first, at the top.**

- [ ] EQ only cuts: 0 dB at most.
- [ ] The limiter is mandatory, and the last step on every output.
- [ ] Measurement signals stay at -12 dBFS or lower, identification tones at -20 dBFS or lower.
- [ ] A bi-amp tweeter always has a high-pass of 800 Hz or more.
- [ ] Delays, also for a sub, are never negative.
- [ ] A ported sub needs a subsonic high-pass.
- [ ] Playback stops after 4 hours, and nothing extends it.
- [ ] No safety check is weaker, no permission wider, no generation container has a restart policy, no control socket is published, and nothing starts sound or raises volume without the documented authority.

## Open-source hygiene

- [ ] The change does one thing.
- [ ] `python3 scripts/check-no-host-values.py` exits 0 (run `git add -N .` first), and I checked the diff for my own host values and secrets.
- [ ] `python3 scripts/check-mcp-docs.py` exits 0.
- [ ] `python3 scripts/gen-audio-boot-inputs.py --check` exits 0. If a pinned file changed, I say above which and why.
- [ ] `python3 scripts/run-synthetic-tests --web` passes, or I explain above what fails and why.
- [ ] New behavior has a test with synthetic data that runs without hardware, or I explain above why it cannot.
- [ ] Documentation is updated, and `python3 -m unittest tests/docs_links.py` passes.
- [ ] No new dependency, or it is pinned in both requirements files and justified above.
- [ ] `CHANGELOG.md` has an entry under "Unreleased" for anything a user would notice.
