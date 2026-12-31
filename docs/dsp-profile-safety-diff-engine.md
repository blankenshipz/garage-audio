# DSP profile safety diff

Compare the CamillaDSP configuration in use with a candidate before the candidate is applied. The engine reports how the
frequency response, the latency and the speaker protection change, gives a verdict, and writes down how to go back.

It only reads: it never plays sound, opens an audio device, writes a configuration or applies one. Python's standard
library is enough. The transfer functions and the general checks are those of the [DSP linter](dsp-linter.md).

## Compare two files

```bash
python3 -m garage_audio.dsp_profile_safety_diff_engine compare current.yml candidate.yml \
  --speaker-mode biamp --tweeter-channel 0 1 --ported-sub-channel 4 5 --port-tuning-hz 28
```

- **Declare the speakers.** Outputs count from 0. Without `--tweeter-channel` or `--speaker-mode biamp` no tweeter
  high-pass is checked, and without `--ported-sub-channel` no subsonic high-pass. The engine cannot see the wiring.
- Put the two files before the channel options, which take several numbers.
- `--sample-rate-hz` is only for a configuration without `devices.samplerate`.
- `--json` prints the full report, `--manifest` only the rollback manifest. With both, the full report is printed; it
  contains the manifest.

Files are YAML or JSON; `{"config": {...}}` works too. The YAML reader knows what CamillaDSP configurations normally use.
It refuses anchors, tags, block text, several documents and keys that are given twice.

The report quotes changed values, including device names. Look through it before you share it.

## Verdicts and exit codes

| Verdict | Exit | Meaning |
| --- | --- | --- |
| `SAFE_TO_APPLY` | 0 | No lint violation, every bound holds, response change below 3 dB, latency change below 15 ms, same limiter thresholds |
| `APPLY_WITH_CAUTION` | 0 | No lint violation and every bound holds, but one of the other limits is reached, or the response cannot be compared |
| `REFUSE_UNSAFE` | 2 | A bound or a lint check fails for the candidate |

Invalid input also exits with 2 and prints `{"ok": false, "error": {"code": ..., "message": ...}}`: on the standard output
with `--json`, otherwise on the standard error. A script that has to stop on caution must read `verdict`, because the
exit code is 0.

`SAFE_TO_APPLY` compares two files. It is no permission to play loud: the engine does not know the drivers, the
amplifiers or the volume. Swapped channels and an inverted polarity do not change the magnitude either; a note appears
when the routing or the filter chain changes.

## Safety bounds

These apply to the candidate, in every filter and mixer that is defined, even if it is not in use.

| Value | Bound |
| --- | --- |
| Limiter `clip_limit`, and the effective ceiling of every output | -12.0 to -0.1 dBFS; no output without a limiter |
| High-pass of a declared tweeter | at least 800 Hz |
| High-pass of a declared ported sub | at least 18 Hz and at least 0.7 times the port tuning |
| Every delay | 0 to 20 ms |
| Sum of the linear source gains of a mixer output | at most 1.0 |
| Gain of peaking, shelf and gain filters | at most 0 dB, even if headroom covers a boost |
| Q of high and low shelves | at most 0.7071 |

- The mixer sum has a tolerance of 0.01 dB, so two sources at -6.02 dB pass and two at -6.0 dB do not.
- Write a shelf Q as `0.7071` or less; `0.70711` is refused.
- A graphic equalizer, a five-point equalizer and a tilt are checked band by band. A tilt always lifts one end, so any
  tilt other than 0 is refused.
- A limiter filter can be renamed or removed as long as every output still has a limiter within the bound.

## Examples

A small change:

```console
$ python3 -m garage_audio.dsp_profile_safety_diff_engine preset workshop_to_warm_evening_safe
Verdict: SAFE_TO_APPLY (exit 0)
  - The candidate passes dsp_linter and every safety bound.
  - The response changes by at most 1.50 dB, the latency by +0.00 ms, and no limiter threshold changes.
Lint:    baseline pass, 0 violations, 0 warnings; candidate pass, 0 violations, 0 warnings
Delta:   +0.00 / -1.50 dB at most, headroom +0.00 dB
  output          sub_bass        mid_bass        midrange          treble
  0            +0.00/-1.00     +0.00/-0.52     +0.00/-0.02     +0.00/-1.50
  1            +0.00/-1.00     +0.00/-0.52     +0.00/-0.02     +0.00/-1.50
Latency: 21.33 -> 21.33 ms (+0.00 ms)
Bounds:  6 of 6 pass
Changed: filters room_mode modified (parameters.gain: -2.0 -> -3.0)
Changed: filters treble_shelf modified (parameters.gain: -1.0 -> -2.5)
Note:    No tweeter output was declared, so no tweeter high-pass was checked.
Baseline SHA-256:  b99afdc9b1b3cb9335e43269381e48351315834468e9d7a4775cd5ab22985e44
Candidate SHA-256: 95a22b7088149f123ce203c3a7d2921ddccdc40ef9a2019811d8f6ba03bac1f0
Read-only: nothing was applied and no sound was played.
```

A change that is within the bounds but clearly audible:

```console
$ python3 -m garage_audio.dsp_profile_safety_diff_engine preset door_closed_to_door_open_caution
Verdict: APPLY_WITH_CAUTION (exit 0)
  - The response changes by up to 4.50 dB; from 3 dB on this needs caution.
  - The latency changes by +21.33 ms; from 15 ms on this needs caution.
Lint:    baseline pass, 0 violations, 0 warnings; candidate pass, 0 violations, 0 warnings
Delta:   +4.50 / +0.00 dB at most, headroom +0.00 dB
  output          sub_bass        mid_bass        midrange          treble
  0            +4.50/+0.00     +1.60/+0.00     +0.11/+0.00     +0.00/+0.00
  1            +4.50/+0.00     +1.60/+0.00     +0.11/+0.00     +0.00/+0.00
Latency: 21.33 -> 42.67 ms (+21.33 ms)
Bounds:  4 of 4 pass
Changed: filters door_resonance modified (parameters.gain: -6.0 -> -1.5)
Changed: devices chunksize modified (chunksize: 1024 -> 2048)
Note:    No tweeter output was declared, so no tweeter high-pass was checked.
Baseline SHA-256:  4ac417e12ace2ac0eee2f567bf1c7030a12ce94ff633f13e5a5aba80cbe8f869
Candidate SHA-256: 636297c0dabd65521370c9d384f1e91c831960eefee005f833639635904a16d5
Read-only: nothing was applied and no sound was played.
```

A candidate that would destroy tweeters:

```console
$ python3 -m garage_audio.dsp_profile_safety_diff_engine preset unsafe_candidate_tweeter_hpf_removed
Verdict: REFUSE_UNSAFE (exit 2)
  - tweeter_highpass_hz of output 0: removed; it must be at least 800 Hz.
  - tweeter_highpass_hz of output 1: removed; it must be at least 800 Hz.
  - dsp_linter: Output 0 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.
  - dsp_linter: Output 1 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.
Lint:    baseline pass, 0 violations, 0 warnings; candidate fail, 2 violations, 0 warnings
Delta:   +120.00 / +0.00 dB at most, headroom +0.00 dB
  output          sub_bass        mid_bass        midrange          treble
  0          +120.00/+0.00   +112.03/+0.00    +72.45/+0.00     +6.02/+0.00
  1          +120.00/+0.00   +112.03/+0.00    +72.45/+0.00     +6.02/+0.00
  2            +0.00/+0.00     +0.00/+0.00     +0.00/+0.00     +0.00/+0.00
  3            +0.00/+0.00     +0.00/+0.00     +0.00/+0.00     +0.00/+0.00
Latency: 21.33 -> 21.33 ms (+0.00 ms)
Bounds:  10 of 12 pass
Changed: filters tweeter_highpass removed
Changed: other pipeline modified
Note:    The routing or the filter chain changes: the response does not show swapped channels or an inverted polarity.
Baseline SHA-256:  00c03699a1dc5d97d716d365f3baa5085fad1eb45789ce5f86c3634af39a1170
Candidate SHA-256: 1e1037aa560d10964b16420de66f1c47853361cd1152b052336d876889a11778
Read-only: nothing was applied and no sound was played.
```

All presets, with placeholder devices:

```console
$ python3 -m garage_audio.dsp_profile_safety_diff_engine presets
workshop_to_warm_evening_safe         SAFE_TO_APPLY       from a bright workshop profile to a warmer one: slightly deeper cuts
door_closed_to_door_open_caution      APPLY_WITH_CAUTION  the open door takes away the bass build-up: a smaller cut and a larger chunk
biamp_tweeter_crossover_shift_safe    SAFE_TO_APPLY       active two-way speakers: the tweeter high-pass moves from 2000 to 2100 Hz
unsafe_candidate_positive_boost       REFUSE_UNSAFE       a bass boost of 4 dB instead of a cut
unsafe_candidate_tweeter_hpf_removed  REFUSE_UNSAFE       active two-way speakers: the high-pass that protects the tweeters is gone
unsafe_candidate_limiter_removed      REFUSE_UNSAFE       the limiter at the end of the chain is gone
```

## How the figures are defined

- **Delta:** candidate minus baseline in dB, for each output. The grid has 24 points per octave from 20 Hz to 20 kHz, or
  to 0.49 times a low sample rate, plus the band edges, 63 Hz, 1 kHz and the frequency of every filter.
- **Level:** the highest gain for any signals on the inputs. Levels below -120 dB, and outputs without a signal, count as
  -120 dB. That is why a removed high-pass can show +120 dB.
- **Bands:** sub-bass 20 to 80 Hz, mid-bass 80 to 250 Hz, midrange 250 to 2000 Hz, treble 2 to 20 kHz. The text shows the
  largest rise and fall. The JSON report adds the mean over the regular grid and the delta at both edges.
- **Headroom delta:** peak gain of the baseline minus peak gain of the candidate. Positive means more headroom.
- **Latency:** `1000 * chunksize / samplerate`, in ms. A missing `chunksize` counts as 1024. Device buffers and
  resamplers are not included.

## Rollback manifest

```console
$ python3 -m garage_audio.dsp_profile_safety_diff_engine compare examples/dsp-profiles/active-biamp-dual-sub.yml examples/dsp-profiles/active-biamp-dual-sub.yml --speaker-mode biamp --tweeter-channel 0 1 --ported-sub-channel 4 5 --port-tuning-hz 28 --manifest
{
  "schema_version": 1,
  "verdict": "SAFE_TO_APPLY",
  "baseline": {
    "source": "file",
    "file_name": "active-biamp-dual-sub.yml",
    "sha256": "46694ab1be6e09565f9adda201cf07a4205650946ad366c25af1a9617d941e30",
    "hash_of": "file bytes"
  },
  "candidate": {
    "source": "file",
    "file_name": "active-biamp-dual-sub.yml",
    "sha256": "46694ab1be6e09565f9adda201cf07a4205650946ad366c25af1a9617d941e30",
    "hash_of": "file bytes"
  },
  "identical": true,
  "baseline_passes_safety": true,
  "changed_keys": {
    "filters": {
      "added": [],
      "removed": [],
      "modified": []
    },
    "mixers": {
      "added": [],
      "removed": [],
      "modified": []
    },
    "devices": {
      "added": [],
      "removed": [],
      "modified": []
    },
    "other": {
      "added": [],
      "removed": [],
      "modified": []
    }
  },
  "rollback_steps": [
    "1. Before applying: store an unchanged copy of the baseline file outside the active configuration directory, together with this manifest.",
    "2. Stop playback and turn the amplifiers down.",
    "3. Restore the baseline over the active configuration file.",
    "4. Verify that the SHA-256 of the restored file bytes is 46694ab1be6e09565f9adda201cf07a4205650946ad366c25af1a9617d941e30.",
    "5. Lint the restored configuration again with garage_audio.dsp_linter and the same speaker options.",
    "6. Reload the configuration or restart the CamillaDSP service in the usual way of the installation.",
    "7. Start at a low volume, check every output, and only then return to the normal level."
  ],
  "manifest_sha256": "adf1b9d94c43d70ae9fca91d7c7f3f6bc77653d12ed465e770f459a0f0646d73"
}
```

The hash of a file is that of its bytes, as `sha256sum` prints it. For a dict it is that of its JSON text with sorted
keys and without blanks. The manifest has no time stamp: the same input always gives the same manifest.
`manifest_sha256` covers the rest of the manifest in that JSON form.

If the baseline itself breaks a rule, `baseline_passes_safety` is false and the steps warn about it. Do not go back to
such a configuration without correcting it.

## Python

```python
from garage_audio.dsp_profile_safety_diff_engine import compare_profiles

report = compare_profiles('current.yml', 'candidate.yml', speaker_mode='biamp', tweeter_channels=[0, 1])
print(report['verdict'], report['reasons'])
```

Both arguments can also be dicts. Unusable input raises `DspProfileSafetyDiffError`, a `ValueError` with a `code`.

## Tests

```bash
python3 -m unittest tests/dsp_profile_safety_diff_engine.py
```
