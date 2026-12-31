# EQ diff, safety audit, A/B level match and rollback engine

This engine compares two CamillaDSP configurations: the **baseline** that you run now and the **candidate** that you want to try. It answers four questions
before you load anything:

- What changes, in dB, over 20 Hz to 20 kHz?
- Does the candidate break a safety rule? Then it is refused.
- Which of the two is louder, and how far must it be turned **down** for a fair comparison?
- To exactly which text do you go back if you do not like it?

The code is `garage_audio/eq_diff_rollback_engine.py`, standard library and this repository only. It is read-only: it plays nothing, opens no device and
applies nothing. The rollback manifest identifies the two texts; keeping them and loading them is up to you.

```mermaid
flowchart LR
    B[Baseline] --> C[Strict check of every field]
    N[Candidate] --> C
    C --> G{Exact RBJ diff<br/>and safety gate}
    G -->|anything unsafe or not verifiable| R[Refused, exit 2<br/>no YAML, no manifest]
    G -->|safe| T[Cut-only A/B trim<br/>and SHA-256 manifest]
    T --> Y[Verified CamillaDSP YAML]
```

## Run it

<!-- exit 0 -->
```sh
python3 -m garage_audio.eq_diff_rollback_engine --preset modal_notch_refinement_safe
```

```text
modal_notch_refinement_safe: pass, CHANGED
  Candidate minus baseline, mean per band
    sub_bass     20 - 80    Hz  -0.88 dB
    midbass      80 - 250   Hz  -0.49 dB
    midrange    250 - 2000  Hz  -0.01 dB
    treble     2000 - 20000 Hz  -0.00 dB
  Highest rise   +0.00 dB
  Deepest fall   -5.01 dB at 56.37 Hz
  RMS delta      0.75 dB
  Midrange shift -0.0060 dB (250 to 4000 Hz)
  A/B trim       -0.0060 dB on the baseline
  Filters added   notch_56
  Filters changed mode_112
  Safety: 0 regressions; dsp_linter: pass, 0 violations, 0 warnings
  Baseline  SHA-256 c8e91054847fe221942aafe4b19d3cdb6c5eaa9fe4dc13ccfa16498648a92780
  Candidate SHA-256 46403d393ca2e470b2897871b8afff33e5111057e1516429bdc0044ba6a3d9ef
Read-only: no sound was played and no setting was applied.
```

The candidate has a new notch at 56 Hz and a deeper cut at 112 Hz. The midrange hardly moves, so hardly any trim is needed. A high shelf reaches into the
midrange, and needs more:

<!-- exit 0 -->
```sh
python3 -m garage_audio.eq_diff_rollback_engine --preset summer_highshelf_glare_tame_safe
```

```text
summer_highshelf_glare_tame_safe: pass, CHANGED
  Candidate minus baseline, mean per band
    sub_bass     20 - 80    Hz  +0.00 dB
    midbass      80 - 250   Hz  +0.00 dB
    midrange    250 - 2000  Hz  -0.02 dB
    treble     2000 - 20000 Hz  -2.10 dB
  Highest rise   +0.00 dB
  Deepest fall   -3.00 dB at 20000 Hz
  RMS delta      1.34 dB
  Midrange shift -0.1858 dB (250 to 4000 Hz)
  A/B trim       -0.1858 dB on the baseline
  Filters added   glare_shelf
  Safety: 0 regressions; dsp_linter: pass, 0 violations, 0 warnings
  Baseline  SHA-256 c8e91054847fe221942aafe4b19d3cdb6c5eaa9fe4dc13ccfa16498648a92780
  Candidate SHA-256 3fda09793073ab62f617359b2b9fa25f2a318ab808c3ebe4cfcc3ce05f91c3bc
Read-only: no sound was played and no setting was applied.
```

An unsafe candidate gives the reasons, and nothing else:

<!-- exit 2 -->
```sh
python3 -m garage_audio.eq_diff_rollback_engine --preset unsafe_candidate_lowers_subsonic_below_floor
```

```text
error: candidate refused: output 2 feeds a ported sub: its subsonic high-pass is at 16 Hz; at least 21 Hz is needed. dsp_linter: Output 2 feeds a ported subwoofer and has a high-pass at only 16 Hz; at least 18.2 Hz is needed for a port tuned to 28 Hz.
```

The two floors differ because the linter allows 0.65 of the port tuning, and this engine is stricter.

Check all presets at once:

<!-- exit 0 -->
```sh
python3 -m garage_audio.eq_diff_rollback_engine --all-presets
```

```text
ok   modal_notch_refinement_safe                   pass, CHANGED
ok   summer_highshelf_glare_tame_safe              pass, CHANGED
ok   ported_sub_subsonic_tightened_safe            pass, CHANGED
ok   identical_noop_config_safe                    pass, NO_CHANGE
ok   unsafe_candidate_positive_boost               refused
ok   unsafe_candidate_drops_limiter                refused
ok   unsafe_candidate_lowers_subsonic_below_floor  refused
Read-only: no sound was played and no setting was applied.
```

| Option | What it does |
|---|---|
| `--preset NAME` | Compare the two configurations of a preset |
| `--list-presets` | List the presets |
| `--all-presets` | Check that every preset passes or is refused as it should |
| `--json` | Print JSON; with `--preset` the whole report, with both YAML texts |
| `--emit-candidate-yaml` | Print only the candidate as CamillaDSP YAML; needs `--preset` |
| `--emit-rollback-manifest` | Print only the manifest; needs `--preset` |
| `--allow-safety-regression`, `--allow-positive-ab-boost`, `--bypass-limiter` | Always refused with exit status 2 |

Exit status: **0** for a safe comparison, also one with notices; **2** for an unsafe or unusable input, or a wrong option. `--all-presets` gives **1** if a preset
does not behave as it should. The command line only knows the presets. Compare your own configurations [from Python](#from-python).

## The difference

Both configurations are calculated at 481 frequencies from 20 Hz to 20 kHz with even steps over log frequency, `f_i = 20 * 1000^(i / 480)`.
Every filter is the biquad of the Audio EQ Cookbook by Robert Bristow-Johnson (RBJ), the same one that CamillaDSP runs. With sample rate `fs`:

```text
w0 = 2 pi f0 / fs      alpha = sin(w0) / (2 Q)      A = 10^(gain / 40)      c = cos(w0)      r = 2 sqrt(A) alpha

Peaking    b = [1 + alpha A,  -2c,  1 - alpha A]
           a = [1 + alpha/A,  -2c,  1 - alpha/A]
Lowshelf   b = [A((A+1) - (A-1)c + r),   2A((A-1) - (A+1)c),  A((A+1) - (A-1)c - r)]
           a = [(A+1) + (A-1)c + r,      -2((A-1) + (A+1)c),  (A+1) + (A-1)c - r]
Highshelf  b = [A((A+1) + (A-1)c + r),  -2A((A-1) + (A+1)c),  A((A+1) + (A-1)c - r)]
           a = [(A+1) - (A-1)c + r,       2((A-1) - (A+1)c),  (A+1) - (A-1)c - r]
Highpass   b = [(1+c)/2,  -(1+c),  (1+c)/2]    a = [1 + alpha,  -2c,  1 - alpha]
Lowpass    b = [(1-c)/2,    1-c,   (1-c)/2]    a = [1 + alpha,  -2c,  1 - alpha]
Gain       H = 10^(gain / 20), negative if inverted

H(e^jw) = (b0 + b1 z + b2 z^2) / (a0 + a1 z + a2 z^2)      with z = e^(-jw), w = 2 pi f / fs
```

The complex responses are multiplied along each chain, and added in the mixers. The limiter counts as a gain of 1, because the comparison is about levels below
its ceiling. An output that gets several capture channels is the power sum of them, as for signals that have nothing in common. The totals are the power sum
of all outputs; `outputs` in the JSON report has the same figures for each output alone.

With `d_i` = candidate minus baseline in dB at point i:

| Figure | Formula |
|---|---|
| `band_mean_delta_db` | mean of `d_i` in sub_bass 20 to 80 Hz, midbass 80 to 250 Hz, midrange 250 to 2000 Hz, treble 2000 to 20000 Hz |
| `max_positive_delta_db` | `max(0, max(d_i))`, with its frequency |
| `max_negative_delta_db` | `min(0, min(d_i))`, with its frequency |
| `rms_delta_db` | `sqrt(mean(d_i^2))` over all points |
| `perceived_midrange_shift_db` | mean of `d_i` from 250 to 4000 Hz |

A point on the border of two bands counts for the upper one. The figures of the report are rounded to 4 decimals. The frequency of a rise or fall that is then 0 is
`null`.

## The A/B level match

The louder of two equal sounds is easily taken for the better one, so the levels have to be matched before you judge. The usual way is to raise the quieter side. This
engine never does that, because every boost costs headroom:

```text
shift = perceived_midrange_shift_db
trim  = -|shift|,  on the candidate if shift > 0, on the baseline if shift < 0
```

So the trim is 0.0 dB or below, always. Turn the named side down by it while you listen. It is a number for the comparison, and is **not** part of the emitted YAML or of
the hashes. It is a calculation from the filters: it does not know the room, the music or how loud you listen.
[Blind ABX verification](BLIND_ABX_CALIBRATION_VERIFICATION.md) tells how to compare without fooling yourself.

## The rollback manifest

<!-- exit 0 -->
```sh
python3 -m garage_audio.eq_diff_rollback_engine --preset identical_noop_config_safe --emit-rollback-manifest
```

```json
{"ab_trim_applied_to":"none","ab_trim_db":0.0,"baseline_sha256":"c8e91054847fe221942aafe4b19d3cdb6c5eaa9fe4dc13ccfa16498648a92780","candidate_sha256":"c8e91054847fe221942aafe4b19d3cdb6c5eaa9fe4dc13ccfa16498648a92780","diff_summary":{"band_mean_delta_db":{"midbass":0.0,"midrange":0.0,"sub_bass":0.0,"treble":0.0},"filters":{"added":[],"changed":[],"removed":[],"routing_changed":false},"max_negative_delta_db":0.0,"max_negative_delta_hz":null,"max_positive_delta_db":0.0,"max_positive_delta_hz":null,"notices":[],"perceived_midrange_shift_db":0.0,"rms_delta_db":0.0,"status":"NO_CHANGE"},"rollback_safe":true}
```

It is canonical JSON: one line, sorted keys, no spaces, no time and no host name, so the same input always gives the same text.

- `baseline_sha256` and `candidate_sha256` are the hashes of the two YAML texts that the engine writes (`baseline_yaml` and `candidate_yaml` in the report), **not** of
  the file that you started from. `sha256sum` of the output of `--emit-candidate-yaml` gives `candidate_sha256`.
- Before hashing, every default is written out and the filters are put in the order of their use. Two inputs that differ only in key order or in written-out defaults have
  the same hash. The names of filters count.
- `status` is `NO_CHANGE` if both hashes are equal, otherwise `CHANGED`.
- `rollback_safe` is always `true`: both sides passed the audit. If one does not, there is no manifest.

Save `baseline_yaml` before you load the candidate. To go back, check its hash against the manifest, and load it.

## Safety invariants

No option relaxes these. Each one gives exit status 2, and an `EqDiffError` in Python:

| Rule | Limit |
|---|---|
| EQ, shelves, Gain filters, every mixer source and `volume_limit` | 0.0 dB or below |
| Whole chain of an output, and the resonance of its high-pass and low-pass filters | no boost, checked by the linter |
| Q of a shelf | 0.7071 or below |
| Limiter | the last filter on **every** output, from -12.0 to -0.1 dBFS |
| Subsonic high-pass, if `ported_fb_hz` is set | at least `max(18, 0.75 * fb)` Hz |
| Tweeter high-pass, if `biamp_tweeter` is set | at least 800 Hz |
| High-pass of an output that is not listed in `ported_sub_channels` or `tweeter_channels` | does not protect less than in the baseline |
| Emitted YAML | read back, equal to the input, and 0 violations and 0 warnings in the [DSP linter](dsp-linter.md) |

The audit fails closed. It knows Biquad filters of the types above, Gain, Limiter, and the steps Filter and Mixer. All else is refused, because its effect cannot be
verified:

- processors such as a compressor, whose `makeup_gain` adds level
- all other filters, also harmless ones such as Delay, BiquadCombo and Conv, and all other biquads
- fields that it does not know
- bypassed steps, and filters or mixers that are defined but not used: a limiter that is not in the pipeline protects nothing
- muted ways, linear gains, and values that are not finite numbers, such as NaN, `true` or a number in quotes

**The baseline has to pass the same rules.** It is played in the comparison, and it is what you go back to. Both sides also need equal `devices`.

These are allowed, but give the verdict `warn` and a notice:

- an output that is louder than in the baseline at some frequency
- a limiter ceiling that is higher than in the baseline, but in range
- a high-pass that is lower than in the baseline, but not below its floor, on an output that you list in `ported_sub_channels` or `tweeter_channels`

With `ported_fb_hz` but without `ported_sub_channels`, every output that is no tweeter is **assumed** to feed the ported sub. That only adds a check of the subsonic
floor. It never allows a lower high-pass: the output could just as well feed a tweeter behind a 3 kHz high-pass.

## What it does not see

- **Delay and polarity between outputs.** The totals are a power sum. How two speakers add up at a crossover, or a sub with the mains, is not in the figures. An inverted
  polarity shows only in `filters`. Delay filters are refused, so a configuration that needs them cannot be compared.
- **The speaker and the room.** Measure again after a change; see [measure, improve, verify](guides/measure-improve-verify.md).
- **What is connected**, unless you declare it. Declare a ported sub and a bi-amped tweeter, or their floors are not checked.

Read [safety invariants](guides/safety-invariants.md) before you load any configuration. The device names of the presets are placeholders.

## From Python

`analyze` takes the name of a preset, or a dict with two configurations in the form of a CamillaDSP file:

```python
import copy
from garage_audio.eq_diff_rollback_engine import EqDiffError, analyze

device = {'type': 'Alsa', 'channels': 1, 'device': 'hw:PLACEHOLDER', 'format': 'S32_LE'}
baseline = {
    'devices': {'samplerate': 48000, 'chunksize': 1024, 'volume_limit': 0.0, 'capture': device, 'playback': device},
    'filters': {'subsonic': {'type': 'Biquad', 'parameters': {'type': 'Highpass', 'freq': 24.0, 'q': 0.7071}},
                'level': {'type': 'Gain', 'parameters': {'gain': 0.0}},
                'limiter': {'type': 'Limiter', 'parameters': {'clip_limit': -1.0}}},
    'pipeline': [{'type': 'Filter', 'channels': [0], 'names': ['subsonic', 'level', 'limiter']}],
}
candidate = copy.deepcopy(baseline)
candidate['filters']['level']['parameters']['gain'] = -1.5
request = {'baseline': baseline, 'candidate': candidate, 'ported_fb_hz': 28.0, 'ported_sub_channels': [0]}

manifest = analyze(request)['manifest']
print(manifest['diff_summary']['status'], manifest['ab_trim_db'], manifest['ab_trim_applied_to'])

candidate['filters']['level']['parameters']['gain'] = 1.5
try:
    analyze(request)
except EqDiffError as error:
    print(error.code)       # error.violations lists every broken rule
```

It prints `CHANGED -1.5 baseline` and `unsafe_candidate`.

| Field | Default | Meaning |
|---|---|---|
| `baseline`, `candidate` | required | The configurations: `devices`, `filters`, `pipeline`, and `mixers` if there are any |
| `name` | `request` | Name in the report |
| `ported_fb_hz` | none | Tuning of the port, 5 to 200 Hz |
| `ported_sub_channels` | every output that is no tweeter, for the floor check only | Outputs that feed the ported sub, counted from 0; only with `ported_fb_hz` |
| `biamp_tweeter` | `false` | `true` if an output feeds a tweeter directly; needs `tweeter_channels` |
| `tweeter_channels` | none | Outputs that feed a tweeter, counted from 0 |

## Related pages

- [DSP linter](dsp-linter.md): the check that both texts have to pass
- [Agent policy engine](agent-policy-engine.md): the owner of the limiter, subsonic and tweeter limits
- [Multi-seat EQ consensus engine](multi-seat-eq-consensus-engine.md) and [multi-mic spatial averaging engine](multi-mic-spatial-averaging-engine.md): find the cuts to try
