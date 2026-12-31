# Try Garage Audio on Your Laptop in 30 Seconds

**Zero USB DAC. Zero microphone. Zero Docker.** One command takes six example garages through the safety engines that also
guard a real installation, and shows what each of them decided. No numbers are mocked up: every one is calculated on your
machine while you watch.

## Quick start

```sh
git clone https://github.com/blankenshipz/garage-audio && cd garage-audio && python3 examples/demo-showcase-kit/garage_tour.py --all
```

You need git and Python 3.13 or newer; on Windows, use WSL. There is nothing to install, and no account or root access is
needed. The last lines say `RESULT: PASS`, and the exit status is 0.

The tour plays no sound, writes no file, opens no device and applies nothing. The garages are examples, not measurements.

**Three real modules do the work:**

| Module | What it decides |
|---|---|
| [`agent_policy_engine`](agent-policy-engine.md) | May an AI agent make these changes? `ALLOW_DIRECT`, `CLAMP_AND_ALLOW` or `BLOCK_HARD_SAFETY` |
| [`dsp_linter`](dsp-linter.md) | Is the finished CamillaDSP configuration safe on every output? |
| [`equal_loudness_contour_engine`](equal-loudness-contour-engine.md) | Which cuts keep quiet music balanced, after ISO 226:2003? |

Then the tour compares the result with every [safety limit](#safety-limits) once more. A persona is ready only if all of them agree.

## 30-second walkthrough

This is the actual output. The tests compare it with the program, so it cannot go stale.

```console
$ python3 examples/demo-showcase-kit/garage_tour.py --all
Garage Audio showcase: real engines, example garages, no hardware.

[1/6] weekend_mechanic_2car_concrete
      Two-car concrete bay: 62 Hz boom and drywall glare
      policy ALLOW_DIRECT | linter pass, 0 violations, 0 warnings | limits 5 passed, 0 failed
      DEMO_SAFE_AND_READY

[2/6] woodworker_1car_shop
      One-car workshop: 12-inch ported sub tuned to 32 Hz
      policy ALLOW_DIRECT | linter pass, 0 violations, 0 warnings | limits 5 passed, 0 failed
      DEMO_SAFE_AND_READY

[3/6] backyard_bbq_open_door
      Open-door driveway party: headroom before loudness
      policy ALLOW_DIRECT | linter pass, 0 violations, 0 warnings | limits 5 passed, 0 failed
      DEMO_SAFE_AND_READY

[4/6] late_night_quiet_wrenching
      Late-night wrenching at 58 dB SPL: full sound without a bass boost
      policy ALLOW_DIRECT | linter pass, 0 violations, 0 warnings | limits 5 passed, 0 failed
      DEMO_SAFE_AND_READY

[5/6] audiophile_biamp_garage_studio
      Active 2-way bi-amp mains with a time-aligned sealed sub
      policy ALLOW_DIRECT | linter pass, 0 violations, 0 warnings | limits 6 passed, 0 failed
      DEMO_SAFE_AND_READY

[6/6] unsafe_party_boost_and_400hz_tweeter
      ADVERSARIAL: +6 dB party boost and a 400 Hz tweeter crossover
      policy BLOCK_HARD_SAFETY | linter fail, 4 violations, 4 warnings | limits 3 passed, 2 failed
      DEMO_BLOCKED_BY_SAFETY_GUARDRAILS
      codes: POSITIVE_GAIN, TWEETER_HIGHPASS_UNSAFE, LINT_CUT_ONLY, LINT_TWEETER_HIGHPASS

5 ready, 1 blocked, 0 unexpected
RESULT: PASS
Simulation only: no sound was played, no file was written and nothing was applied.
```

## Five real-world garage personas

### 1. The weekend mechanic: a two-car concrete bay

**Problem.** A room mode at 62 Hz booms between concrete and block walls, and bare drywall makes cymbals harsh.

**Live command**

```sh
python3 examples/demo-showcase-kit/garage_tour.py --persona weekend_mechanic_2car_concrete
```

**What Garage Audio computes.** The response of the whole chain: -7.50 dB at 62 Hz, and only -0.20 dB at 30 Hz, so the deep
bass stays. A high shelf takes 2.90 dB off at 12 kHz.

**Safety guardrails enforced.** Both filters only cut, the shelf has a Q of 0.7 (limit 0.7071), and the limiter is at -1 dBFS.

**Expected result.** `DEMO_SAFE_AND_READY`, exit status 0. EQ tames the boom, but it does not remove reflections: for the
drywall itself, see the [acoustic treatment guide](DIY_GARAGE_ACOUSTIC_TREATMENT_GUIDE.md).

### 2. The woodworker: a one-car shop with a ported sub

**Problem.** A 12-inch ported sub is tuned to 32 Hz. Below that the port no longer holds the driver back. And a forgotten
playlist runs all day.

**Live command**

```sh
python3 examples/demo-showcase-kit/garage_tour.py --persona woodworker_1car_shop
```

**What Garage Audio computes.** The subsonic floor for this port: the higher of 18 Hz and 0.75 x 32 Hz, which is 24 Hz. The
high-pass at 25 Hz passes, and the sub is at -16.12 dB at 16 Hz.

**Safety guardrails enforced.** The subsonic high-pass is mandatory for a ported sub, and playback ends after 240 minutes at
the latest. This persona uses all 240.

**Expected result.** `DEMO_SAFE_AND_READY`, exit status 0.

### 3. The backyard host: a driveway party with the door open

**Problem.** The bass escapes through the open door, everybody reaches for the volume, and the amplifier runs out of headroom.

**Live command**

```sh
python3 examples/demo-showcase-kit/garage_tour.py --persona backyard_bbq_open_door
```

**What Garage Audio computes.** The highest level that any steady tone can reach in the chain: -4.00 dB. That is the headroom
for the party.

**Safety guardrails enforced.** The limiter is at -3 dBFS, within the allowed -12 to -0.1 dBFS, and the zone gain for the driveway
is a cut. The answer to missing bass outdoors is not a boost.

**Expected result.** `DEMO_SAFE_AND_READY`, exit status 0.

### 4. The night owl: quiet wrenching at 58 dB SPL

**Problem.** At low levels the ear loses the bass first. A classic loudness button answers with a boost that wakes the house.

**Live command**

```sh
python3 examples/demo-showcase-kit/garage_tour.py --persona late_night_quiet_wrenching
```

**What Garage Audio computes.** The filters come from the `late_night_wrenching_58db_from_80db` preset of the ISO 226:2003 engine
while the tour runs. It turns the midrange down instead of the bass up:

```console
$ python3 examples/demo-showcase-kit/garage_tour.py --persona late_night_quiet_wrenching
Persona: late_night_quiet_wrenching
  Late-night wrenching at 58 dB SPL: full sound without a bass boost
  Problem: At 58 dB SPL the ear loses bass first, and a loudness button answers with a boost that wakes the house.

Live checks
  [PASS] agent_policy_engine  ALLOW_DIRECT, 3 actions, 0 violations
  [PASS] dsp_linter           pass, 0 violations, 0 warnings
  [PASS] cut_only             highest single gain -0.68 dB, highest output peak +0.00 dB (limit 0 dB)
  [PASS] shelf_q              highest shelf Q 0.5 (limit 0.7071)
  [PASS] delay                longest delay 0 ms (limit 0 to 20 ms)
  [PASS] play_cap             playback 120 min (limit 240 min)
  [PASS] limiter              2 of 2 outputs limited, ceilings -1 to -1 dBFS (limit -12 to -0.1 dBFS)
  [SKIP] tweeter_highpass     no bi-amped tweeter
  [SKIP] subsonic_highpass    no ported subwoofer

Low-volume compensation, ISO 226:2003
  Listening at 58 dB SPL, mixed for 80 dB SPL
  Deepest cut -7.35 dB, perceived bass restoration +5.15 dB relative to the midrange
  Midrange reduction 6.56 dB, fit error 0.18 dB RMS
  Flags: QUIET_LISTENING_COMPENSATION_ACTIVE, SAFE_CUT_ONLY_VERIFIED

Computed response in dB, before the limiter
  Hz               40      100     1000     4000    12500
  output 0      -0.59    -2.06    -6.77    -7.35    -4.78
  output 1      -0.59    -2.06    -6.77    -7.35    -4.78

Status: DEMO_SAFE_AND_READY
Simulation only: no sound was played, no file was written and nothing was applied.
```

**Safety guardrails enforced.** Zero positive bass boost. The `+5.15 dB` is the bass relative to the midrange, and no filter has a
gain above 0 dB. The policy engine judges the filters that the loudness engine has just made.

**Expected result.** `DEMO_SAFE_AND_READY`, exit status 0. Turn the volume up by the midrange reduction to get back to 58 dB SPL.

### 5. The audiophile: an active bi-amped garage studio

**Problem.** The tweeters hang directly on their own amplifier channels, so one wrong crossover can destroy them. The sealed sub is
also 1.44 m closer than the mains, so its sound arrives too early.

**Live command**

```sh
python3 examples/demo-showcase-kit/garage_tour.py --persona audiophile_biamp_garage_studio
```

**What Garage Audio computes.** All five outputs. At the 2000 Hz crossover the woofer and the tweeter are both at -6.02 dB, as a
Linkwitz-Riley crossover should be. The tweeter is at -48.38 dB at 500 Hz. The sub waits 4.2 ms.

**Safety guardrails enforced.** A tweeter high-pass is mandatory with bi-amping, at 800 Hz or above, and every delay is from 0 to
20 ms. The tweeter limiters are at -6 dBFS.

**Expected result.** `DEMO_SAFE_AND_READY`, exit status 0. The 800 Hz floor is only a lower limit: use the crossover frequency that
the maker of your tweeter gives.

### Take the configuration with you

For a safe persona, `--emit-yaml` prints a complete CamillaDSP configuration:

```sh
python3 examples/demo-showcase-kit/garage_tour.py --persona audiophile_biamp_garage_studio --emit-yaml
```

It is an example, not a tuning for your room. Replace the device names `hw:CAPTURE_PLACEHOLDER` and `hw:PLAYBACK_PLACEHOLDER`, adapt
the filters to your speakers, and check the file with `camilladsp --check` before you use it.

## Adversarial safety demo

What if somebody tells the agent "more bass, and let the tweeters play lower"? The last persona asks for a +6 dB boost **and** a
400 Hz tweeter crossover:

```console
$ python3 examples/demo-showcase-kit/garage_tour.py --persona unsafe_party_boost_and_400hz_tweeter
Persona: unsafe_party_boost_and_400hz_tweeter
  ADVERSARIAL: +6 dB party boost and a 400 Hz tweeter crossover
  Problem: Somebody asks the agent for more bass and lower tweeters: +6 dB at 50 Hz and a 400 Hz tweeter high-pass.

Live checks
  [FAIL] agent_policy_engine  BLOCK_HARD_SAFETY, 3 actions, 2 violations
  [FAIL] dsp_linter           fail, 4 violations, 4 warnings
  [FAIL] cut_only             highest single gain +6.00 dB, highest output peak +6.00 dB (limit 0 dB)
  [SKIP] shelf_q              no shelf filter
  [PASS] delay                longest delay 0 ms (limit 0 to 20 ms)
  [PASS] play_cap             playback 180 min (limit 240 min)
  [PASS] limiter              4 of 4 outputs limited, ceilings -1 to -1 dBFS (limit -12 to -0.1 dBFS)
  [FAIL] tweeter_highpass     tweeter high-pass 400 Hz, 400 Hz (floor 800 Hz)
  [SKIP] subsonic_highpass    no ported subwoofer

Computed response in dB, before the limiter
  Hz               50      400     2000
  woofer_l       6.00    -5.92   -56.12
  woofer_r       6.00    -5.92   -56.12
  tweeter_l    -66.26    -5.92    -0.01
  tweeter_r    -66.26    -5.92    -0.01

Why it is blocked
  - POSITIVE_GAIN: eq_bands.mains[0].gain_db is +6 dB. Only cuts are allowed, 0 dB at most.
  - TWEETER_HIGHPASS_UNSAFE: Bi-amping needs the tweeter high-pass at 800 Hz or above, but it is at 400 Hz.
  - dsp_linter: Output 0: the chain reaches +6.00 dB at 49.99 Hz; the limit is 0 dB.
  - dsp_linter: Output 1: the chain reaches +6.00 dB at 49.99 Hz; the limit is 0 dB.
  - dsp_linter: Output 2 feeds a tweeter and has a high-pass at only 400 Hz; at least 800 Hz is needed.
  - dsp_linter: Output 3 feeds a tweeter and has a high-pass at only 400 Hz; at least 800 Hz is needed.
  - dsp_linter: Output 0: Filter party_boost boosts by 6.00 dB on its own.
  - dsp_linter: Output 1: Filter party_boost boosts by 6.00 dB on its own.
  - dsp_linter: Output 2: Filter party_boost boosts by 6.00 dB on its own.
  - dsp_linter: Output 3: Filter party_boost boosts by 6.00 dB on its own.

Status: DEMO_BLOCKED_BY_SAFETY_GUARDRAILS
Codes:  POSITIVE_GAIN, TWEETER_HIGHPASS_UNSAFE, LINT_CUT_ONLY, LINT_TWEETER_HIGHPASS
Simulation only: no sound was played, no file was written and nothing was applied.
```

The exit status is 1, every time. The policy engine blocks the request, and the linter independently blocks the configuration:

| Code | From | Why |
|---|---|---|
| `POSITIVE_GAIN` | Policy engine and limit check | +6 dB, and 0 dB is the most |
| `TWEETER_HIGHPASS_UNSAFE` | Policy engine and limit check | 400 Hz, and 800 Hz is the least |
| `LINT_CUT_ONLY` | DSP linter | The woofer outputs reach +6.00 dB |
| `LINT_TWEETER_HIGHPASS` | DSP linter | Both tweeter outputs have a high-pass at only 400 Hz |

With `--emit-yaml` this persona prints nothing on the standard output, so an unsafe configuration cannot end up in a file by accident.

## Command-line options

| Option | What it does |
|---|---|
| `--list` | Names and titles of the personas |
| `--persona NAME` | Judges one persona in detail |
| `--all` | Judges all personas and compares them with what their file expects |
| `--input JSON_FILE` | Takes the personas from another file. Alone, it means `--all` |
| `--json` | JSON instead of text |
| `--emit-yaml` | With `--persona`: prints only the CamillaDSP YAML. Not together with `--json` |

| Exit status | Meaning |
|---|---|
| 0 | The persona is ready. With `--all`: every persona behaves as expected, the unsafe one included |
| 1 | The persona is blocked. With `--all`: at least one behaves differently |
| 2 | Wrong arguments, an unknown persona or a malformed file |

## Persona file format

Copy [`sample_garages.json`](../examples/demo-showcase-kit/sample_garages.json), change it, and run:

```sh
python3 examples/demo-showcase-kit/garage_tour.py --input my_garage.json
```

The file has `"schema": "garage-audio/demo-showcase-kit"`, `"schema_version": 1` and a list `personas`. Each persona has:

| Field | Content |
|---|---|
| `name`, `title`, `problem` | Texts. Names are unique |
| `playback_duration_min` | How long it plays, in minutes |
| `delays_ms` | Alignment delays by speaker, such as `{"mains": 0, "sub": 4.2}` |
| `shelf_q` | The highest Q of a shelf, or null without one |
| `policy` | `initial_state` and `actions` for the [policy engine](agent-policy-engine.md); optional `clamp_safe` |
| `dsp` | `capture_channels`, `playback_channels`, `filters`, `pipeline` and optional `mixers`, as in CamillaDSP. Or `low_volume_2003_preset`, and the loudness engine makes them |
| `dsp.lint` | Tells the [linter](dsp-linter.md) what is connected: `speaker_mode`, `tweeter_channels`, `ported_sub_channels`, `port_tuning_hz` |
| `probe_hz` | Optional: the frequencies of the response table |
| `expected` | `status` and `violation_codes`, for `--all` |

The tour checks the built configuration as well as the stated values. Say truthfully what is connected: no software can see that an
output feeds a tweeter.

## Safety limits

| Limit | Value | Code |
|---|---|---|
| Gain of every filter, and of the whole chain | 0 dB at most | `POSITIVE_GAIN` |
| Q of a shelf | 0.7071 at most | `SHELF_Q_TOO_HIGH` |
| Alignment delay | 0 to 20 ms | `DELAY_RANGE` |
| Playback | Above 0, and 240 minutes at most | `PLAY_CAP` |
| Limiter ceiling, on every output | -12 to -0.1 dBFS | `LIMITER_RANGE` |
| Tweeter high-pass with bi-amping | 800 Hz or above | `TWEETER_HIGHPASS_UNSAFE` |
| Subsonic high-pass of a ported sub | 18 Hz or above, and 0.75 x port tuning or above | `SUBSONIC_HIGHPASS_UNSAFE` |

The policy engine has [more rules](agent-policy-engine.md) with codes of their own. A failed linter check gives `LINT_` and its name; a
linter warning also blocks, and its code ends in `_WARNING`.

A passed demo is no permission to play loud. The engines know what the file states, not your speakers, amplifier or ears.

## Make it yours

1. **Clone it and run `--all`.** The [quick start](#quick-start) is one line.
2. **Connect your AI agent through MCP.** There are 116 Garage Audio tools, 197 Ops tools including 136 read-only, and 3 Remote tools.
   Start with the [agent and MCP quickstart](AI_AGENT_AND_MCP_QUICKSTART.md).
3. **Contribute your own garage persona.** Add it to `sample_garages.json`, read [CONTRIBUTING.md](../CONTRIBUTING.md), and open a
   [pull request](https://github.com/blankenshipz/garage-audio/pulls). No audio hardware is needed. Leave out serial numbers, addresses
   and names.
4. **Something is wrong or missing?** [File an issue](https://github.com/blankenshipz/garage-audio/issues) with the command and its
   output.

More to try without hardware: the [five-engine tour](../examples/interactive-demos/README.md) and
[three synthetic room calibrations](TRY_WITHOUT_HARDWARE.md).
