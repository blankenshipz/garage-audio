# Migrating to Garage Audio & How It Compares

You already have sound in your garage or workshop, and wonder if Garage Audio is worth the switch. This page helps you decide, and shows
how to move from five common setups without buying or rewiring anything first.

| You want to | Go to |
|---|---|
| Try it now, without hardware | [Try before you buy or rewire](#try-before-you-buy-or-rewire) |
| Know what is proven and what is not | [How mature is it?](#how-mature-is-it) |
| Compare it with what you have | [Side by side](#side-by-side) |
| Plan the move | [Migration playbooks](#migration-playbooks) |
| Help | [Try it, then tell us](#try-it-then-tell-us) |

## Try before you buy or rewire

You need Git and Python 3.13 or newer. There is nothing to install and no account to create:

```text
git clone https://github.com/blankenshipz/garage-audio
cd garage-audio
```

Run these from the root of the checkout. After the clone, they take about half a minute:

```sh
python3 -m garage_audio.cli --help
python3 -m garage_audio.cli room-modes analyze --length 6 --width 5.5 --height 2.7
python3 -m garage_audio.cli target synthesize --measurement examples/measurements/example-2car-garage-raw.json --target harman-garage --max-bands 6 --max-freq 300
python3 -m garage_audio.cli limiter design --driver-preset bookshelf_6in --amp-power 60 --amp-gain-db 26
```

**These planners play nothing, contact nothing and apply nothing.** They calculate from the numbers you type or the file you name. The third
command reads a synthetic garage measurement and answers with cuts only:

```text
Cut-only plan for harman-garage: 3 bands. Nothing was applied.
       55.0 Hz   -8.77 dB  Q 4.98
      109.9 Hz   -6.29 dB  Q 5.70
      169.5 Hz   -2.75 dB  Q 7.65
RMS error 4.26 -> 3.79 dB, highest peak +8.77 -> +0.64 dB (predicted).
```

Now use the size of your own garage (add `--units ft` for feet), and ask how long it rings:

```sh
python3 -m garage_audio.cli decay analyze --length 6 --width 5.5 --height 2.7 --surface concrete
```

```text
RT60: 5.00 s (mid band mean), target 0.30 to 0.70 s: too live
```

That is a rough estimate for an empty concrete box, and no EQ can fix it. Panels can, whatever system you end up with.
`decay treatment` with the same dimensions suggests some.

If the answers are useful, you have gained something even if you never switch.

## How mature is it?

Garage Audio is an early project, version 0.1.0, with one reference installation. Please read this before you sell anything:

| | State |
|---|---|
| **Reported on real hardware** | Spotify Connect stereo on a Behringer UMC1820, by the author. Nobody else has reproduced it |
| **Tested in software only** | Subwoofers, bi-amp, the limiter, measurement sweeps and applying corrections |
| **Full stack** | A porting job on Linux x86_64 with Docker. No images are published, and nobody has installed it on a second machine |
| **Not supported** | arm64, such as a Raspberry Pi, and anything that is not Linux |
| **Ready to use today** | The offline planners and the linter. They need only Python |

More: the [status table](../README.md#status) and [every blocker of the port](guides/quickstart.md#path-3-the-full-audio-stack-is-a-porting-job).

**The safety limits bound the digital signal.** They are not a loudness guarantee. They do not protect against sustained amplifier power or
wrong amplifier settings, and they do not protect your hearing.

## Side by side

What is said about other products is **general knowledge about the class, not a test** of a model. Products change, so check the current
manual. This table compares features, not sound: nobody has compared how these systems sound, and we do not claim that ours sounds better.

| | Garage Audio | Bluetooth or portable smart speaker (JBL, Sonos Move) | Consumer AVR in the garage | miniDSP 2x4 HD or Flex | Hand-edited CamillaDSP with PipeWire or ALSA | Music Assistant or Home Assistant, no room DSP |
|---|---|---|---|---|---|---|
| **Cost** | Free software (MIT). You supply a PC, USB DAC, amplifier and speakers, and a lot of time | One purchase | One purchase plus speakers; often cheap used | The box, plus amplifier, speakers and a microphone | Free software, the same hardware, your time | Free software, plus a computer and players |
| **Room-mode correction** | Cut-only EQ from a measurement. Applying it is tested in software only | Automatic on some, with few controls | Often guided and automatic | Strong, usually with REW; Dirac on some models | Whatever filters you make, FIR too | None from a measurement; simple tone or EQ settings at most |
| **Speaker and tweeter protection** | [Fixed in code](#what-the-limits-are) on the Docker stack | Chosen by the maker for its own drivers | Protects its own amplifier; bass management for a sub | Crossovers and limiters are there, and you configure them | You configure it; nothing insists on a limiter | Not its job |
| **AI agent and MCP control** | Two MCP servers with typed tools | Through an app or a hub | Often network control; you build the rest | Scripts, if at all | A websocket; you build the rest | An API, and integrations of its own |
| **Offline planning tools** | Room, parts, gain, limiter, crossover and more | None | None beyond its setup | REW covers measuring very well | None built in | Not its job |
| **Linux amd64 and Docker** | **Required for the full stack.** The planners need only Python | No | No | No; a computer only for setup | A computer; other systems work too | A computer or appliance; more platforms than here |
| **When it is the better choice** | You run Linux, like to tinker and want an agent inside fixed limits | You want background music with no project, or something sealed against dust that you can put away | You need HDMI, surround, a remote and a warranty | You want proven DSP that runs without a computer | You need FIR, more than four outputs or full freedom | You want many sources and rooms, and the sound is fine |

For most people who want measured 2.1 or active two-way sound today, REW with a miniDSP is the safer choice. The longer discussion is in
[comparing Garage Audio with the alternatives](guides/comparing-garage-audio.md).

### What the limits are

On the Docker stack, the only process that opens the DAC checks these every time:

| Limit | Value |
|---|---|
| Correction EQ | Cut-only, -12 to 0 dB. A boost is refused |
| Limiter | Last step on every routed output, -12 to -0.1 dBFS. There is no "off" |
| Music playback | Stops after 4 hours |
| Bi-amp tweeter high-pass | Mandatory, 800 Hz or higher. Many tweeters need much more |

**They do not follow you everywhere.** If you run your own CamillaDSP, nothing here enforces them while it plays. The ops MCP server checks
only the changes that go through it, and does not stop the music after 4 hours. Details: [safety invariants](guides/safety-invariants.md).

### What about a miniDSP Flex?

There is a built-in [hardware profile](hardware-profiles.md#built-in-profiles) that treats a Flex as a **USB DAC**:
[minidsp-flex.json](../config/hardware-profiles/minidsp-flex.json), with 4 channels, `S32_LE`, 48000 Hz, outputs 1 and 2, and output 3 for a
sub. Its status is `community`: **the maintainers have not tested it**, so confirm every value. Garage Audio does not program the DSP in the
Flex, which still applies its own DSP and routing after USB. A 2x4 HD does not match this profile.

## Migration playbooks

| From | To | Effort |
|---|---|---|
| [A. Bluetooth speaker or boombox](#a-from-a-bluetooth-speaker-to-a-budget-20-or-21-rig) | Budget 2.0 or 2.1 rig | Medium: parts and wiring |
| [B. Old garage AVR](#b-from-an-old-avr-to-a-usb-dac-camilladsp-and-music-assistant) | USB DAC, CamillaDSP and Music Assistant | High |
| [C. miniDSP 2x4 HD](#c-from-a-minidsp-2x4-hd-to-a-linux-host-and-an-agent) | Linux host, CamillaDSP and an agent | High |
| [D. Hand-edited CamillaDSP YAML](#d-from-hand-edited-camilladsp-yaml-to-linted-profiles) | Linted, reversible profiles | **Low: start here if you can** |
| [E. Music Assistant without DSP](#e-from-music-assistant-without-dsp-to-cut-only-correction) | Cut-only correction and protection | Low to plan, high to apply |

Three rules for all of them:

1. **Keep the old system working** until the new one has played for some weeks. That is your best rollback.
2. **Run the offline commands first.** All of them work from the root of the checkout, without hardware.
3. **Before the first power-on**, go through the [pre-power-on checklist](guides/hardware-wiring-and-safety.md#pre-power-on-checklist), with the
   amplifiers turned down.

Some playbooks write practice files. Run this once in the same terminal, so that they stay outside of the checkout:

```sh
work=$(mktemp -d)
```

### A. From a Bluetooth speaker to a budget 2.0 or 2.1 rig

**Keep** the Bluetooth speaker, for the yard and for days with a lot of dust.

**Add** a USB DAC, a small amplifier and two passive speakers. For 2.1, add a powered sub and a DAC with at least three outputs. The full stack
also needs a Linux x86_64 computer. You can use the same parts with any player until you are ready for that.

**Check it offline.** The [budget-2car-21-shop](guides/garage-build-blueprints.md#budget-2-car-garage-21-shop) blueprint has a parts list with
example prices. This passes it to the budget check:

```sh
python3 -c 'import json; b = json.load(open("examples/garage-builds/budget-2car-21-shop.json")); print(json.dumps(next(c["payload"] for c in b["checks"] if c["name"] == "parts_budget")))' > "$work/parts.json"
python3 -m garage_audio.cli bom budget "$work/parts.json"
```

The output includes:

```text
Total cost: 879.00 USD, 21.00 USD under the budget
Verdict: within budget
Status: PASS
```

Edit `parts.json` with the prices you were quoted, and 0 for what you own. Then check the room, and the level from DAC to amplifier:

```sh
python3 -m garage_audio.cli room-modes analyze --length 6.1 --width 6.1 --height 2.7
python3 -m garage_audio.cli gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 1.4 --speaker-sensitivity 87 --distance-m 3
python3 -m garage_audio.cli gain-staging matrix --topology 2.1 --dac-channels 4
```

The second one finds a common mismatch:

```text
  Amplifier input  1.400 Vrms (+5.14 dBu) for full power: CLIPS from -3.10 dBFS up (3.10 dB too much)
Recommended: digital trim -3.10 dB, limiter ceiling -3.10 dBFS
```

**Gotchas**

- The prices are examples, not quotes, and the total leaves out your time.
- A square garage piles its length and width modes on the same frequencies. Move the speakers and the seat before you reach for EQ.
- Open amplifiers and sawdust do not mix. A sealed portable speaker may remain the more sensible answer.
- 2.1 has been tested in software only. Start with [stereo](recipes/stereo-2.0.md), then add [the sub](recipes/sub-2.1.md).

### B. From an old AVR to a USB DAC, CamillaDSP and Music Assistant

**Keep** the speakers, the cables if they are thick enough, and at first the AVR itself: with its room correction and tone controls off, an
analog input makes it a plain amplifier. That lets you test the new source before you buy an amplifier.

**Replace** the source and the processing: a USB DAC, CamillaDSP for EQ and limiting, and Music Assistant for the music. Later, a power
amplifier can replace the AVR.

There are two ways to run it:

| Way | What you take on |
|---|---|
| Your own CamillaDSP and Music Assistant, with the planners and the [ops MCP server](ops-mcp.md) beside them | You build and maintain the audio path. The server has been tested with fakes, not with a second installation |
| The full Docker stack | [The porting job](guides/quickstart.md#path-3-the-full-audio-stack-is-a-porting-job), with the fixed limits enforced for you |

**Check it offline.** Use the values from your data sheets:

```sh
python3 -m garage_audio.cli gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 1.0
python3 -m garage_audio.cli limiter design --driver-preset bookshelf_6in --amp-power 60 --amp-gain-db 26
python3 -m garage_audio.ops_mcp --config config/ops-mcp.example.json --check-config
```

For these example values, the limiter should sit far below the default of -1 dBFS:

```text
  Limiter ceiling  -8.22 dBFS, set by the thermal limit with a margin of 3.01 dB
  High-pass        37.5 Hz, 24 dB/octave (subsonic_hpf, required)
```

The last command validates the example configuration of the ops MCP server. It starts no server.

To see which USB DACs a Linux host has, without playing or changing anything:

```sh
python3 scripts/bootstrap-container-audio.py --inspect
```

An empty list `[]` means that Linux sees no USB sound card. Next step: [set up your DAC](hardware-profiles.md#set-up-your-dac).

**Gotchas**

- **You lose HDMI, surround decoding and the remote control.** If you watch films in the garage, keep the AVR.
- Correct the room in one place. AVR correction and CamillaDSP EQ on top of each other give a result nobody planned.
- An AVR handled the sub crossover for you. Now it is your job: turn the low-pass of the sub fully open, or two crossovers work in a row.
- Not every AVR passes an analog input through unprocessed. Look for a "direct" mode in the manual.
- Only the UMC1820 has been used on real hardware. Any other DAC makes you the first tester.

More reasons for and against: [why you might not just buy an AVR](guides/why-not-an-avr.md).

### C. From a miniDSP 2x4 HD to a Linux host and an agent

If your miniDSP does what you want, **keep it**. Move only if you want an agent, a music player and the DSP in one place, and accept a computer
that must run whenever music plays.

**Keep** the amplifiers, speakers, microphone and REW. Write down every setting of the miniDSP: crossovers, slopes, delays, gains, limiters and
the order of the outputs. Garage Audio cannot read its configuration files.

**Replace** the 2x4 HD with a Linux host and a multichannel USB DAC. A sub makes three outputs, and a two-way active pair makes four.

**Check it offline.** REW filter settings come over as text. The converter drops every boost and adds a limiter:

```sh
python3 examples/rew-interop/convert_rew_peq_to_camilladsp.py examples/rew-interop/example-rew-generic-peq.txt --standalone --format json > "$work/from-rew.json"
python3 -m garage_audio.cli lint-dsp check "$work/from-rew.json"
```

The converter says what it left out:

```text
WARNING: Filter 2 (Peaking, 68 Hz, +4 dB) is a boost above 0 dB and was dropped.
```

The linter ends with `Verdict: PASS`. For an active two-way system, use the crossover of your own drivers:

```sh
python3 examples/rew-interop/convert_rew_peq_to_camilladsp.py examples/rew-interop/example-rew-generic-peq.txt --biamp --tweeter-hpf 2500 --woofer-lpf 2500 --format json > "$work/biamp.json"
python3 -m garage_audio.cli lint-dsp check "$work/biamp.json" --speaker-mode biamp --tweeter-channel tweeter_left --tweeter-channel tweeter_right
python3 -m garage_audio.cli limiter design --driver-preset compression_tweeter_1in --amp-power 60 --amp-gain-db 26
```

In REW, choose the equaliser "Generic" and set the maximum boost to 0 dB, then export again. The whole route is in
[import EQ from REW and AutoEQ](guides/rew-and-autoeq-interop.md).

**What the agent can do.** With the [ops MCP server](guides/mcp.md#ops-mcp), `room_import_measurement` takes a REW measurement export,
`room_propose_peq` turns it into a proposal, and `limiter_design` and `gain_staging_analyze` are the planners above. Start
[read-only](guides/agent-prompt-library.md#connect-read-only-first): **outside of that mode, changes apply directly, without an approval
step.**

**Gotchas**

- **A wrong output order can destroy a tweeter at once.** Leave the tweeters disconnected until every output is identified, and
  [protect them](guides/hardware-wiring-and-safety.md#bi-amp-protect-the-tweeters) with a capacitor. Bi-amp is tested in software only.
- The two REW exports differ. The converter takes *filter settings*, and `room_import_measurement` takes the *measurement*.
- The Docker stack does not load converted profiles. It builds its own configuration, and takes the cuts through `dsp_eq_set`.
- On the Docker stack, `room_apply_correction` refuses a proposal fitted to an imported REW measurement. It wants a sweep of its own, and
  those sweeps have not been verified on real hardware.
- Bi-amp together with a sub is [not supported](recipes/README.md#not-supported), and neither is FIR on the Docker stack.
- Using the 2x4 HD behind the DAC for a while? Then make sure that crossover and EQ are not applied twice.

### D. From hand-edited CamillaDSP YAML to linted profiles

This is the easiest move, because your CamillaDSP can stay as it is. Start by checking the file you already have.

**Keep** CamillaDSP, PipeWire or ALSA, and your YAML in version control.

**Add** a check before each change. For complete examples, see the [starter profiles](guides/starter-dsp-profiles.md) in
[examples/dsp-profiles](../examples/dsp-profiles/21-bookshelf-sealed-sub.yml). They are for a CamillaDSP that you run yourself, and their EQ and
delays are placeholders.

**`lint-dsp` reads JSON only.** Give it YAML, and it stops with `not valid JSON [invalid_file]` and exit status 1. Converting needs a Python with
PyYAML, which Garage Audio does not ship: [check a profile](guides/starter-dsp-profiles.md#check-a-profile) has the commands.

**Check it offline.** This example is already JSON:

```sh
python3 -m garage_audio.cli lint-dsp check examples/measurements/example-2car-garage-tuned-camilladsp.json --speaker-mode 2.1
```

Next, save `active.json` and `new.json` from the [worked examples](dsp-linter.md#worked-examples) of the linter, a woofer and a tweeter before and
after a careless edit, and compare them:

```text
python3 -m garage_audio.cli lint-dsp check active.json --speaker-mode biamp --tweeter-channel tweeter
python3 -m garage_audio.cli lint-dsp diff active.json new.json --tweeter-channel tweeter
```

The first passes. The second fails with exit status 1, so a script can stop there:

```text
New violation: Output 1: the chain reaches +3.00 dB at 2.4e+04 Hz; the limit is 0 dB.
New violation: Output 1 feeds a tweeter and has a high-pass at only 600 Hz; at least 800 Hz is needed.
```

`dsp-linter` runs the same checks on [one JSON object](dsp-linter.md#command-with-json-input) that holds the configuration and the options.

To plan a change in the right order, describe both profiles to `profile-diff`:

```sh
cat > "$work/change.json" <<'JSON'
{
  "before": {"topology": "biamp", "limiter_ceiling_dbfs": -1, "tweeter_highpass_hz": 2000,
             "tweeter_highpass_slope_db_per_oct": 24, "peq_bands": []},
  "after": {"topology": "biamp", "limiter_ceiling_dbfs": -3, "tweeter_highpass_hz": 2000,
            "tweeter_highpass_slope_db_per_oct": 24, "peq_bands": [{"freq_hz": 55, "gain_db": -6, "q": 5}]}
}
JSON
python3 -m garage_audio.cli profile-diff diff "$work/change.json"
python3 -m garage_audio.cli profile-diff plan "$work/change.json"
```

The verdict is `safe_upgrade`, followed by a checklist that starts with a snapshot. For an agent, the ops MCP tools are `dsp_lint_check`,
`dsp_lint_diff`, `profile_diff_compare` and `profile_diff_migration_plan`. All four are read-only and judge only what you pass to them.

**Ways back.** Which one you have depends on what runs your DSP:

| Your setup | Way back |
|---|---|
| Your own files | Version control, and a copy of the profile that works |
| Your own CamillaDSP, changed through the ops MCP server | An automatic backup before every write: `dsp_list_backups`, `dsp_restore_backup` |
| Docker stack, last change | `dsp_revert` on the Garage Audio MCP server, `room_revert_correction` on the ops server |
| Docker stack, older state | `dsp_snapshot_save` before you start, `dsp_snapshot_list`, then `dsp_snapshot_restore` |
| Imported scenes, snapshots and room profiles | `bundle rollback` with the backup id that the import printed; `bundle_rollback` for an agent |

**Gotchas**

- **Name your tweeters and ported subs**, or their high-pass is not properly checked. `skipped` does not mean passed.
- **A pass is not a permission to play loud.** The linter does not know your speakers, amplifier or volume setting.
- Coefficient files for FIR, `Volume`, `Loudness` and processors such as compressors cannot be evaluated, and fail the check.
- `profile-diff` does not read CamillaDSP files. It judges the short description you write.
- **The snapshot tools do not work with your own CamillaDSP.** They need the Docker stack.
- A [profile bundle](profile-bundles.md) carries Garage Audio's own records, not CamillaDSP files. A rollback restores stored records and does
  not change the sound in use.
- The device worker of the Docker stack does not load your YAML. Moving there means entering your layout and cuts again.

### E. From Music Assistant without DSP to cut-only correction

**Keep** Music Assistant, your library, your players and your Home Assistant automations. Music Assistant finds and queues the music; the
correction comes after it.

**Add** a measurement microphone, and later a DSP step between the player and the DAC.

**Check it offline.** First get a plan from a measurement, then walk through a complete tuning session with example data, and back out:

```sh
python3 -m garage_audio.cli target synthesize --measurement examples/measurements/example-2car-garage-raw.json --target harman-garage --max-bands 6 --max-freq 300
python3 -m garage_audio.cli tune start --state-dir "$work/tune" --profile-name first-try
python3 -m garage_audio.cli tune next --state-dir "$work/tune"
python3 -m garage_audio.cli tune next --state-dir "$work/tune" --input examples/measurements/example-2car-garage-tune-session.json
python3 -m garage_audio.cli tune next --state-dir "$work/tune"
python3 -m garage_audio.cli tune next --state-dir "$work/tune"
python3 -m garage_audio.cli tune ab candidate --state-dir "$work/tune"
python3 -m garage_audio.cli tune rollback --state-dir "$work/tune"
```

The session cuts the peaks and leaves the dips alone:

```text
  left: +11.2 dB at 53 Hz, stable, can be cut
  left: a 10.8 dB dip at 76 Hz; do not equalise it, move the speaker or the seat
```

`tune` is offline, so `ab` and `rollback` change only the session record, not what you hear. For an agent, `target_peq_synthesize`,
`guided_tuning_start` and `guided_tuning_rollback` do the same.

**Then choose how to connect it.** The two ways are very different:

| | The ops MCP server beside your Music Assistant | The full Docker stack |
|---|---|---|
| **Music Assistant** | The one you have. The server needs its URL and a file with a long-lived token | A **patched image** that you build from `Dockerfile.ma`, with the Spotify Connect plugin set up. It does not attach to the one you have |
| **What you get** | Tools for players and queues, the room model, proposals and all planners | The audio path with CamillaDSP and the [fixed limits](#what-the-limits-are) |
| **Room correction** | Proposals. Applying them needs a CamillaDSP of your own in the audio path, with a websocket the server can reach | Applied by the device worker |
| **Tested** | With fakes, not with a second real installation | Stereo playback on one system; corrections in software only |
| **Effort** | Dependencies and one [configuration file](guides/quickstart.md#path-2-the-ops-mcp-server-against-your-own-music-assistant-or-camilladsp) | A [porting job](guides/quickstart.md#path-3-the-full-audio-stack-is-a-porting-job) |

For a trial that changes nothing in your system, set `allow_write`, `allow_playback` and `allow_measure` to `false`. The agent can then still
import a REW export with `room_import_measurement` and make a proposal with `room_propose_peq`; both write only to the server's own records.
`room_apply_correction` is refused in that mode. **With `allow_write` on, it applies the change at once, without an approval step**, unless you
set `require_approval`.

**Gotchas**

- **The ops MCP server is not an audio processor.** Connecting it to Music Assistant adds no EQ, limiter or tweeter protection to the sound.
- Undo is `dsp_restore_backup` with your own CamillaDSP, and `room_revert_correction` on the Docker stack.
- On the Docker stack a change stops playback and takes effect at the next Play. `room_apply_correction` there needs a sweep made by the
  stack, not an imported one.
- The planned improvement is filter math at the measured positions. Only a second measurement and your ears tell if it helped.
- Correct only peaks, and mostly in the bass. Move the speaker or the seat for a dip.

## Try it, then tell us

Trying the planners on the speakers you own costs nothing: no purchase, no rewiring and no risk to them, because nothing is played. If you like
what you see, here is how to go on:

1. **Try it** on your own garage: your dimensions, your data sheets, your CamillaDSP configuration.
   The [five-minute sandbox](guides/open-source-adoption.md#five-minute-sandbox-without-hardware) has more to explore.
2. **Star or fork** the [repository](https://github.com/blankenshipz/garage-audio). A star helps others find it, and a fork is a good place to
   describe your DAC or your garage.
3. **Is a migration step missing or wrong?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with what you moved from and
   where you got stuck, or send a pull request. [Contributing](../CONTRIBUTING.md) explains how; documentation fixes need no hardware.
4. **Did you try the full stack?** A report from a second installation is worth more than most patches, also if it stopped halfway.

Remove addresses, host names, serial numbers and tokens before you post. Security problems go through [SECURITY.md](../SECURITY.md), not public
issues.

Not switching is a fine result too. If the planners helped you place a speaker or avoid a boost, they did their job.

## Where next

- [Quickstart](guides/quickstart.md): three paths, and what each one needs
- [The `garage-audio` command](guides/cli.md): every planner and its options
- [Hardware buying guide](guides/hardware-buying-guide.md): what to look for before you spend money
- [Try the measurement workflow with example data](guides/measurement-walkthrough.md)
- [Set up your MCP client](guides/mcp-client-setup.md): connect an agent, read-only first
