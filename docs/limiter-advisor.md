# Limiter advisor

`garage-audio limiter` works out how to keep an amplifier from destroying a speaker driver: the ceiling of a protection
limiter in dBFS, and the high-pass filters the driver needs. It also simulates what one level does to the driver, and
checks a plan against fixed safety limits. The code is in `garage_audio/limiter_advisor.py` (standard library only).

**The safety rule: only cut, never boost.**

- The limiter is always on, with a ceiling of at most 0 dBFS.
- A ported box always has a subsonic high-pass, a tweeter always one of at least 800 Hz.
- No gain anywhere in a plan is above 0 dB.

It is read-only: it plays nothing, reads no device, writes nothing and applies nothing. The CamillaDSP filters in a plan
are a preview, and every report is marked `"applied": false`.

**A plan is a calculation from data sheets, not a guarantee.** It replaces neither the data sheet nor listening for
distress. See the [limitations](#limitations).

For the way from the DAC to the amplifier, see [gain staging](gain-staging.md); for the power a listening level needs, the
[loudness planner](loudness-planner.md).

## Quick start

```sh
garage-audio limiter design --list-presets
garage-audio limiter design --driver-preset garage_pa_10 --amp-power 400 --amp-gain-db 32
garage-audio limiter design --driver-preset garage_pa_10 --amp-power 400 --amp-gain-db 32 --json > plan.json
garage-audio limiter simulate --plan-json plan.json --digital-drive-dbfs -6
garage-audio limiter audit --plan-json plan.json
```

You need the power rating and the impedance of the driver, and the **voltage gain of the amplifier**. The gain matters
most: if the real one is 6 dB higher than stated, the driver gets four times the power.

## How it works

```text
high-pass filters -> limiter -> DAC -> amplifier -> driver
```

All levels are those of a sine: 0 dBFS is a sine whose peaks just reach digital full scale.

| Value | Calculation |
|---|---|
| `rms_limit_vrms` | `sqrt(rms_power_w * impedance_ohms)` |
| `peak_limit_v` | `rms_limit_vrms * 10^(crest_factor_db / 20)` |
| `amp_max_vrms` | `sqrt(amp_power_w * impedance_ohms)`, or `--amp-vrms`; the lower one if both are given |
| `driver_full_scale_vrms` | `dac_max_vrms * 10^(amp_gain_db / 20)`: at the driver at 0 dBFS, if the amplifier did not clip |

From these follow three levels in dBFS:

| Level | Calculation | Protects against |
|---|---|---|
| `thermal` | `20 * log10(rms_limit_vrms / driver_full_scale_vrms)` | A burnt voice coil |
| `peak` | `20 * log10(peak_limit_v / (sqrt(2) * driver_full_scale_vrms))` | Short peaks beyond what the driver takes |
| `amplifier` | `20 * log10(amp_max_vrms / driver_full_scale_vrms)` | Amplifier clipping. Only if its output is known |

The safety margin is taken off each level. Off the thermal level, it is always at least 3.01 dB, also with a smaller
safety margin: that is how much more a square wave heats than a sine. See [clamping](#a-clamping-limiter-and-heat).

The ceiling is the lowest result, at most 0 dBFS, and rounded **down** to 0.01 dB. `binding_limit` names the level that
decided, after the margins.

An example: 200 W into 8 ohm are 40 Vrms. A DAC with 2 Vrms and an amplifier with 32 dB give 79.62 Vrms at 0 dBFS. The
thermal level is `20 * log10(40 / 79.62)` = -5.98 dBFS. The safety margin of 2 dB is less than 3.01 dB, so 3.01 dB are
taken off, and the ceiling is -8.99 dBFS.

The peak level only decides if the crest factor is below the safety margin and below 3.01 dB.

### Crest factor

How far short peaks may exceed the RMS limit. The defaults:

| Driver type | Default |
|---|---|
| `subwoofer` | 6 dB |
| `woofer` | 9 dB |
| `midrange`, `fullrange` | 10 dB |
| `tweeter` | 12 dB |

### High-pass filters

| Driver | Filter | Lowest corner |
|---|---|---|
| Tweeter | `tweeter_hpf`, Linkwitz-Riley, 24 dB/octave. You must state the frequency | 800 Hz |
| Any other in a ported box | `subsonic_hpf`, Butterworth, 24 dB/octave. Added if you state none | `0.75 * port tuning`, but at least 15 Hz |
| Any other | `subsonic_hpf`, only if you ask for it | 15 Hz |

Below the tuning of a ported box, the air no longer holds the cone back, and it moves too far even at little power. A
lower corner than the lowest is refused; one that the plan adds is rounded up to 0.1 Hz. 800 Hz is the lowest corner for
**any** tweeter: most need a higher one, and the data sheet states it. The [crossover advisor](crossover-advisor.md) helps
to choose it.

A tweeter cannot be `ported`. For a `horn` or an `open_baffle` without a subsonic high-pass, there is a warning.

### If the amplifier gain is not known

With `--amp-power` or `--amp-vrms` alone, a gain of 32 dB is assumed, or more if the amplifier needs it to reach its
output. A high gain is the careful assumption, because it gives a lower ceiling. **But it is only an assumption:** with a
higher real gain, the ceiling does not protect the driver. The plan has `"amp_gain_source": "assumed"` and a warning.
Without any amplifier value, `design` refuses.

## Driver presets

| `--driver-preset` | Type, box | Power, impedance | Sensitivity | High-pass |
|---|---|---|---|---|
| `garage_pa_10` | Woofer, ported at 55 Hz | 200 W, 8 ohm | 95 dB | Subsonic, added |
| `compression_tweeter_1in` | Tweeter, horn | 40 W, 8 ohm | 107 dB | 1600 Hz |
| `ported_sub_15` | Subwoofer, ported at 35 Hz | 500 W, 8 ohm | 96 dB | Subsonic, added |
| `sealed_sub_12` | Subwoofer, sealed | 300 W, 4 ohm | 87 dB | None |
| `bookshelf_6in` | Full range, ported at 50 Hz | 60 W, 8 ohm | 86 dB | Subsonic, added |
| `studio_monitor_8in` | Woofer, ported at 42 Hz | 100 W, 8 ohm | 89 dB | Subsonic, added |

These are classes of drivers with plausible values, not products. Use the numbers of your data sheet where you have them:
every other option wins over the preset. The amplifier is never part of a preset. If you choose another box or driver type,
the port tuning or the tweeter high-pass of the preset is dropped when it no longer fits.

The DAC presets are those of [gain staging](gain-staging.md#dac-presets).

## Commands

| Action | What it does |
|---|---|
| `design` | Limiter ceiling and high-pass filters for one driver |
| `simulate` | Heat, peaks and excursion risk of the driver at one level |
| `audit` | Checks a plan against the safety limits |

`design` and `simulate` take the driver options. `simulate` takes either those or `--plan-json`, not both.

| Option | Action | Meaning |
|---|---|---|
| `--driver-preset NAME` | `design`, `simulate` | See [driver presets](#driver-presets) |
| `--driver-type NAME` | `design`, `simulate` | `subwoofer`, `woofer`, `midrange`, `tweeter` or `fullrange`. Required without a preset |
| `--rms-power W` | `design`, `simulate` | Continuous (AES or RMS) rating, 0.01 to 20000. Not the "peak" or "music" power. Required without a preset |
| `--impedance OHM` | `design`, `simulate` | Nominal, 2 to 32. Required without a preset |
| `--sensitivity DB` | `design`, `simulate` | At 1 W and 1 m, 40 to 130. Only for sound levels in `simulate` |
| `--enclosure NAME` | `design`, `simulate` | `sealed`, `ported`, `horn` or `open_baffle`. Default: that of the preset, otherwise `sealed` |
| `--port-tuning-hz HZ` | `design`, `simulate` | 10 to 200. Required for `ported`, refused for the others |
| `--amp-power W` | `design`, `simulate` | Amplifier power into the impedance of this driver, 0.01 to 20000 |
| `--amp-gain-db DB` | `design`, `simulate` | Voltage gain of the amplifier, 0 to 60 |
| `--amp-vrms VRMS` | `design`, `simulate` | Largest output of the amplifier, 0.1 to 1000 |
| `--dac-preset NAME` | `design`, `simulate` | Default: `consumer_2vrms` |
| `--dac-vrms VRMS` | `design`, `simulate` | DAC output at 0 dBFS. Wins over the preset |
| `--crest-factor-db DB` | `design`, `simulate` | 0 to 24. Default: see [crest factor](#crest-factor) |
| `--safety-margin-db DB` | `design`, `simulate` | 0 to 24. Default: 2. Outside 1.5 to 3 there is a warning. Below the thermal level, at least 3.01 dB are always kept |
| `--tweeter-hpf-hz HZ` | `design`, `simulate` | At least 800. Required for a tweeter |
| `--subsonic-hpf-hz HZ` | `design`, `simulate` | See [high-pass filters](#high-pass-filters) |
| `--list-presets` | `design` | Only list the driver presets |
| `--plan-json JSON_OR_PATH` | `simulate`, `audit` | The plan, also as printed by `design --json` |
| `--digital-drive-dbfs DBFS` | `simulate` | Level of a sine before the limiter, -200 to 0 |
| `--target-spl-db DB` | `simulate` | Instead of that, the level wanted at `--distance-m`. Needs the sensitivity |
| `--distance-m M` | `simulate` | 0.1 to 1000. Required with `--target-spl-db` |
| `--frequency-hz HZ` | `simulate` | A frequency to check, 1 to 40000; can be repeated. Default: 11 from 20 to 8000 |
| `--json` | All | Print JSON, also for a refusal (but not for a usage error) |

A `JSON_OR_PATH` that starts with `{` or `[` is read as JSON, anything else as a file.

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | Success. Warnings do not change it, and neither does a `simulate` that finds the driver overloaded |
| 1 | `audit` finds a violation, or a file cannot be read or is not JSON |
| 2 | A usage error, a refused value, or invalid JSON on the command line |

With `--json`, a refusal is `{"ok": false, "error": {"code", "message"}}`.

## Examples

Every output ends with a line that repeats the safety rule. It is left out here.

### Design

```sh
garage-audio limiter design --driver-preset garage_pa_10 --amp-power 400 --amp-gain-db 32
```

```text
Limiter plan for a woofer, ported (garage_pa_10). Nothing was applied.
  Driver           200 W into 8 ohm: at most 40.00 Vrms, peaks of 112.74 V
  Amplifier        56.57 Vrms (400 W), gain 32.0 dB
  0 dBFS           2.000 Vrms from the DAC, 79.62 Vrms at the driver before the amplifier clips
  Limiter ceiling  -8.99 dBFS, set by the thermal limit with a margin of 3.01 dB
  RMS, peak        -8.99 dBFS, -1.99 dBFS
  High-pass        41.3 Hz, 24 dB/octave (subsonic_hpf, required)
  Timing           lookahead 3 ms, attack 10 ms, release 250 ms, if the limiter has such controls
Recommended:
  - The ceiling is 3.01 dB below the thermal limit, more than the safety margin of 2 dB: driven far above it, a clamping limiter makes a square wave, which heats that much more than a sine.
  - Put the limiter last on the channel, after the high-pass filters, and test at a low level first.
Safety audit: passed
Warning: No subsonic high-pass was given for the ported box: the plan adds one at 41.3 Hz. Below the port tuning, the air no longer holds the cone back.
```

A tweeter without a high-pass is refused, with exit status 2:

```sh
garage-audio limiter design --driver-type tweeter --rms-power 40 --impedance 8 --amp-gain-db 26 --json
```

```json
{
  "ok": false,
  "error": {
    "code": "tweeter_hpf_required",
    "message": "tweeter_hpf_hz: a tweeter needs a high-pass of at least 800 Hz"
  }
}
```

### Simulate

The plan from above, driven to full scale:

```sh
garage-audio limiter simulate --plan-json plan.json --digital-drive-dbfs 0 --frequency-hz 30 --frequency-hz 100
```

```text
Protection margin of a woofer, ported. Nothing was played or applied.
  Drive            0.00 dBFS
  Limiter          ceiling -8.99 dBFS, takes off 8.99 dB, margin -8.99 dB
  Heat             169.44 W, 84.7 % of 200 W, headroom 0.72 dB
  Peaks            40.00 V of 112.74 V, headroom 9.00 dB
  Level            115.0 dB SPL at 1 m
       30 Hz       57.01 W, excursion risk moderate: below the port tuning of 55 Hz, and the high-pass takes off only 11.4 dB
      100 Hz       169.43 W, excursion risk low: within the range where the driver is controlled
Warning: The limiter takes off 8.99 dB. The CamillaDSP Limiter clamps, so this is audible distortion.
```

The driver stays within its rating even at full scale, but the clamped sine is distorted. See
[clamping](#a-clamping-limiter-and-heat).

Or start from the level you want to hear:

```sh
garage-audio limiter simulate --driver-preset garage_pa_10 --amp-power 400 --amp-gain-db 32 \
  --target-spl-db 105 --distance-m 3 --frequency-hz 40 --frequency-hz 100
```

```text
Protection margin of a woofer, ported. Nothing was played or applied.
  Drive            -9.45 dBFS
  Limiter          ceiling -8.99 dBFS, takes off 0.00 dB, margin 0.46 dB
  Heat             90.00 W, 45.0 % of 200 W, headroom 3.47 dB
  Peaks            37.95 V of 112.74 V, headroom 9.46 dB
  Level            105.0 dB SPL at 3 m
       40 Hz       39.27 W, excursion risk moderate: below the port tuning of 55 Hz, and the high-pass takes off only 3.6 dB
      100 Hz       89.92 W, excursion risk low: within the range where the driver is controlled
```

If full scale is not enough for the target, 0 dBFS is simulated, with a warning.

### Audit

To let a script stop at an unsafe plan:

```sh
garage-audio limiter audit --plan-json plan.json || exit 1
```

```text
Safety audit: passed
Warning: parameters: the ratings are those the plan states; compare them with the data sheets of the driver and the amplifier.
```

The same plan after somebody raised `limiter.clip_limit` to -3 and lowered `filters[0].freq_hz` to 25:

```text
Safety audit: FAILED
  - limiter.clip_limit: -3 dBFS lets more through than the driver takes, which is -5.98 dBFS
  - limiter.clip_limit: at -3 dBFS a signal driven far above the limiter becomes a square wave with 397 % of the rated power; use at most -8.99 dBFS
  - filters: a ported enclosure needs a high-pass of at least 41.25 Hz
Warning: parameters: the ratings are those the plan states; compare them with the data sheets of the driver and the amplifier.
```

## A clamping limiter and heat

The CamillaDSP `Limiter` has no attack, release or lookahead: it cuts every peak off at the ceiling. A sine that is driven
far above it becomes a square wave, and a square wave heats up to 3.01 dB more than the largest sine that passes
unchanged, which is twice the power. The design, the audit and the simulation all count this.

- **`design`** keeps the ceiling at least 3.01 dB below the thermal level, whatever `--safety-margin-db` says. By this
  calculation, the driver stays within its rating at any drive. If the thermal level decides and the safety margin is
  smaller, a recommendation says so. A margin above 3.01 dB lowers the ceiling further.
- **`audit`** fails a ceiling at which a square wave exceeds the rating, whatever margin the plan states. In the example,
  a ceiling of -7.98 dBFS, 2 dB below the thermal level, would let 126 % of the rated power through.

A plan from an older version can have such a ceiling. It now fails: design it again.

Either way, a protection limiter is for accidents, not a volume control. If it works during normal listening, turn down.

The `timing` of a plan is only for a limiter that has such controls, for example in an active crossover.

## CamillaDSP preview

The preview of the example above:

```json
{
  "applied": false,
  "filters": {
    "subsonic_hpf": {"type": "BiquadCombo", "parameters": {"type": "ButterworthHighpass", "freq": 41.3, "order": 4}},
    "protect_limiter": {"type": "Limiter", "parameters": {"clip_limit": -8.99, "soft_clip": false}}
  },
  "pipeline": [{"type": "Filter", "channels": [0], "names": ["subsonic_hpf", "protect_limiter"]}]
}
```

It is a fragment, not a complete configuration, and channel 0 is a placeholder. The limiter comes last, because a filter
after it could raise the peaks again.

The audio worker accepts a limiter from -12 to -0.1 dBFS. A plan with a lower ceiling has a warning: use less amplifier
gain or an analog pad, which also lowers the hiss. A plan with a ceiling above -0.1 dBFS recommends to set -0.1 dBFS.

## Safety audit

`audit_limiter_plan` checks the result of `design`, or a plan that was written by hand. These are violations:

| Check | Violation |
|---|---|
| `structure` | A section, the driver type or the enclosure is missing or unknown, or the contents cannot be read |
| `finite_numbers` | A number anywhere is NaN or infinite, or a value with a unit in its name is not a number |
| `not_applied` | `applied` is missing, or anything but `false` anywhere in the plan |
| `zero_gain` | A gain, boost or trim anywhere is above 0 dB or not a number, or is linear instead of in dB; or the preview has a filter that cannot be shown to only cut, such as an unknown type, a shelf, or a high-pass or low-pass with a Q above 1.5 |
| `parameters` | The power, impedance, DAC level or amplifier gain is missing, or a value is out of range |
| `limiter` | The limiter is not enabled, its ceiling is missing or above 0 dBFS, or a channel of the preview does not end with it |
| `driver_limit` | The ceiling is above what the driver takes, or closer to it than the safety margin; a square wave at the ceiling exceeds the rated power; a stated voltage does not follow from the parameters, or this cannot be worked out |
| `subsonic_hpf` | A ported box without a port tuning, or without a high-pass at or above the lowest corner |
| `tweeter_hpf` | A tweeter without a high-pass of at least 800 Hz |
| `digital_drive` | A `digital_drive_dbfs` above 0 dBFS or not a number |

The audit works out the limits of the driver again from `parameters`; it does not trust the levels in the plan. The
high-pass filters must be in `filters` **and** in the preview, on every channel. An enabled high-pass counts from the
second order up.

The safety margin is the one in `parameters`. If it is missing, 1.5 dB are assumed, and the message says "assumed safety
margin". A small margin does not excuse a ceiling that is too high for a square wave.

These only give a warning: a ceiling above -0.1 dBFS, an amplifier that clips before the limiter works, an assumed
amplifier gain, and a plan without a preview. One more warning comes with every plan whose limits can be worked out: the
audit cannot know whether the stated ratings are true, so compare them with the data sheets.

It never raises: what is missing or cannot be read is a violation. `checks` is a list of `{"name", "ok", "applicable"}`;
`applicable` is `false` if the plan has nothing to look at for that check.

## JSON output

`design` prints `{"ok": ..., "applied": false, "plan": {...}}`, where `ok` says whether the audit passed. `simulate`
prints `{"ok": true, "applied": false, "simulation": {...}}`; look at `plan_audit`, `within_rating` and `within_limit` for
the result. `audit` prints `schema_version`, `ok`, `safe` (the same), `applied`, `checks`, `violations` and `warnings`.

| Object | Fields |
|---|---|
| Both | `schema_version`, `applied`, `driver_type`, `enclosure`, `warnings` |
| `plan` | `parameters`, `voltages`, `limiter`, `filters`, `camilladsp_preview`, `assumptions`, `recommendations` |
| `plan.limiter` | `enabled`, `type`, `clip_limit`, `binding_limit`, `safety_margin_db`, `rms_ceiling_dbfs`, `peak_ceiling_dbfs`, `amp_ceiling_dbfs`, `levels_before_margin_db`, `timing` |
| `plan.voltages` | `rms_limit_vrms`, `peak_limit_v`, `amp_max_vrms`, `amp_power_w`, `dac_full_scale_vrms`, `driver_full_scale_vrms`, `driver_full_scale_after_clipping_vrms` |
| Each of `plan.filters` | `name`, `type`, `enabled`, `required`, `freq_hz`, `min_freq_hz`, `order`, `alignment`, `reason` |
| `simulation` | `drive`, `limiter`, `thermal`, `peak`, `amplifier`, `spl`, `excursion`, `plan_audit` |
| `simulation.thermal` | `driver_vrms`, `power_w`, `rated_power_w`, `power_pct_of_rating`, `headroom_db`, `power_without_limiter_w`, `within_rating` |
| `simulation.excursion` | `protection_required`, `min_hpf_hz`, `protected`, `unloading_risk`, `tweeter_risk`, `frequency_bands` |

`clip_limit` is the value for the limiter. `safety_margin_db` is the margin you asked for, also where 3.01 dB were kept.
`amp_ceiling_dbfs` is 0 and `amp_max_vrms` is `null` if the output of the
amplifier is not known. `spl` is `null` without a sensitivity; without a distance, it is for 1 m.

| `excursion_risk` | Meaning |
|---|---|
| `low` | Within the range where the driver is controlled, or the high-pass takes off at least 12 dB |
| `moderate` | Below the port tuning (or 800 Hz for a tweeter), and the high-pass takes off less than 12 dB |
| `high` | Below it, without a sufficient high-pass |

## From Python

```python
from garage_audio import limiter_advisor

plan = limiter_advisor.design_limiter_plan('subwoofer', 300, 4, enclosure='ported', ported_tuning_hz=32,
                                           amp_power_w=500, amp_gain_db=29)
result = limiter_advisor.simulate_protection_margin(plan, digital_drive_dbfs=-3, test_frequencies_hz=[20, 40])
report = limiter_advisor.audit_limiter_plan(plan, digital_drive_dbfs=-3)
```

Refusals are `LimiterAdvisorError`, a `ValueError` with a `code`. The audit never raises.

## Limitations

- **Excursion is not calculated.** That would need the Thiele-Small parameters of the driver. The risk only says whether a
  frequency is below the port tuning and what the high-pass does there. Apart from tweeters, a
  driver in a sealed box, a horn or an open baffle is always reported as `low`, although it can reach its limits there too.
- **The levels are those of a steady sine.** Music has a lower RMS level at the same peaks, so it heats less. The rating
  is taken as given; heat that builds up over time, and the power lost as the coil gets hot, are not modelled.
- **The impedance is nominal.** The real one varies with frequency and is often lower than stated in places, which means
  more power there. It is higher at resonance, which means less.
- **The amplifier gain is what you state, or an assumption.** A level control that is turned up later changes it.
- **One driver on one channel.** Several drivers on one amplifier channel share its power and change the impedance. In a
  passive speaker, the plan covers the speaker as a whole and does not know its tweeter.
- The heat and the peaks at the top of a simulation do not count the high-pass filters; the lines per frequency do.
- `simulate` treats the sound level as that of one driver in a free field. A room makes it louder.
- `amp_power_w` is the power into the impedance of the driver. A data sheet often states it for 4 ohm; into 8 ohm it is
  about half.
- The ceiling is for sample peaks. Between the samples, the analog signal can be slightly higher.
