# Contributor kit

`verify_engine_pr.py` checks the repository rules that a new engine or test most often breaks, before CI does. It needs Python 3.13 or newer,
Git and this checkout: no packages, no audio hardware, no sound.

```sh
git add -N .                                                    # so that the host-value check sees new files
python3 examples/contributor-kit/verify_engine_pr.py            # everything, in a few seconds
python3 examples/contributor-kit/verify_engine_pr.py --fast     # only the static checks
python3 examples/contributor-kit/verify_engine_pr.py --engine garage_audio.group_delay_advisor
python3 examples/contributor-kit/verify_engine_pr.py --json
```

Run it from the root of the clone, or add `--repo-root <dir>`. **It runs code of that checkout**, except with `--fast` and without `--engine`,
so read a foreign branch first.

## What it checks

| `id` in the JSON | What has to be true | With `--fast` |
|---|---|---|
| `runner_lists` | The lists in `scripts/run-synthetic-tests` can be read | Yes |
| `advisor_adjacency` | `group_delay_advisor.py`, `thermal_compression_advisor.py` and `port_velocity_advisor.py` are neighbours, in this order | Yes |
| `test_inventory` | Every `tests/*.py` file is in a group of `tests/test_inventory.py`, and every listed file exists | Yes |
| `host_values` | `scripts/check-no-host-values.py` passes | Skipped |
| `mcp_docs` | `scripts/check-mcp-docs.py` passes | Skipped |
| `boot_inputs` | `scripts/gen-audio-boot-inputs.py --check` passes | Skipped |
| `untracked_files` | Git knows every new file. Otherwise a **warning**: the host-value check did not read them | Left out |
| `engine_import`, `engine_help` | Only with `--engine`: the module can be imported, and its `--help` prints a usage text | Yes |

`--engine` is for planning engines with a command line of their own. It refuses `garage_audio.audio_*`, the hardware path. Leave it out if the
command of your engine is only in `garage_audio/cli.py`.

## Exit status

| Status | Meaning |
|---|---|
| 0 | Nothing failed. There can be warnings |
| 1 | A check failed |
| 2 | Wrong arguments, or not a checkout of this repository |

The JSON report has `ok`, `exit_code`, `mode`, `engine`, `summary` and `checks`; each check has `id`, `title`, `status` (`pass`, `fail`, `warn`
or `skip`), `detail` and `problems`. For status 2 it has `error` instead of the checks. A failed host-value check quotes the lines that it
found, so read a report before you post it.

## Common failures

| Message | Fix |
|---|---|
| `not adjacent and in order` | Move your line to the end of `TESTS` |
| `is in no group` | Add your test at the end of `TESTS`, or see [where a new test file goes](../../CONTRIBUTING.md#where-a-new-test-file-goes) |
| `the host-value check did not read these` | Run `git add -N .` and repeat |

**A pass is not a review.** It runs no tests and cannot tell whether a formula or a limit is right. `tests/test_inventory.py` also checks more
than the preflight, such as tests that read a variable for live checks. Run it with your own test next:

```sh
python3 scripts/run-synthetic-tests <your_test>.py test_inventory.py docs_links.py
```

Then open a [pull request](https://github.com/blankenshipz/garage-audio/pulls). Something unclear?
[Open an issue](https://github.com/blankenshipz/garage-audio/issues). Background and the checklist for a new engine:
[architecture and safety model](../../docs/ARCHITECTURE_AND_SAFETY_MODEL.md).
