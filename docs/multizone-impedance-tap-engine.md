# Multi-zone impedance and transformer tap engine

One amplifier channel often has to feed several speakers: a pair over the workbench, four in the ceiling, six along the patio. How they
are wired decides whether the amplifier sees a load that it can drive. This engine calculates the load of ordinary 4 and 8 ohm speakers in
parallel, in series and in series-parallel, and the load of 70 V and 100 V speakers with transformer taps. It refuses a dangerous load,
and it writes a cut-only CamillaDSP protection chain for the rest. The code is in `garage_audio/multizone_impedance_tap_engine.py`
(standard library only).

It is read-only: it plays nothing, writes no file and changes no setting. **It calculates from the values you type in and measures
nothing**, so a safe result does not prove that your wiring is right. Read the [limitations](#limitations).

To plan the zones, see the [multi-zone garage and patio guide](MULTI_ZONE_GARAGE_AND_PATIO_GUIDE.md). For coverage, cable loss and
weatherproofing outdoors, see the [outdoor zone advisor](outdoor-zone-advisor.md). For wire gauge, see the
[cabling advisor](cabling-advisor.md).

## Before you touch the wiring

- **Switch the amplifier off and unplug it.** A 70 V or 100 V line can give a shock.
- **Never connect an ordinary 4 or 8 ohm speaker to a 70 V or 100 V line**, or a transformer speaker without choosing its tap.
- **Read the minimum load in the manual of the amplifier**, for the mode you use. A bridged channel usually needs twice the impedance.
- Follow the local electrical code, and leave fixed mains wiring to a licensed electrician.

## Low impedance: parallel, series or both

| Wiring | Nominal impedance | Two 8 ohm | Two 4 ohm | Four 8 ohm |
|---|---|---|---|---|
| Parallel | `1 / (1/Z1 + 1/Z2 + ...)` | 4 ohm | 2 ohm | 2 ohm |
| Series | `Z1 + Z2 + ...` | 16 ohm | 8 ohm | 32 ohm |
| Series-parallel | two equal series branches in parallel | - | - | 8 ohm |

```text
parallel                 series                   series-parallel

(+)--+------+            (+)--[ 1 ]--[ 2 ]--(-)   (+)--+--[ 1 ]--[ 2 ]--+--(-)
     |      |                                          |                |
   [ 1 ]  [ 2 ]                                        +--[ 3 ]--[ 4 ]--+
     |      |
(-)--+------+
```

For series-parallel, the first half of the list is one branch and the second half is the other. Both must have the same sum. Otherwise the
branches share the current unevenly, and the engine refuses.

**The impedance dips.** An 8 ohm speaker is not 8 ohm at every frequency. The engine takes the lowest value as 0.75 of the nominal one
(`z_min_ratio`). If the data sheet states a lower minimum, use that. A load is safe if both are true:

```text
nominal impedance >= amp_min_load_ohm
minimum impedance >= 0.75 * amp_min_load_ohm
```

**The power** is estimated for an amplifier with a constant output voltage, and never above its rating:

```text
total          = min(P_amp, P_amp * amp_min_load / nominal impedance)
parallel       speaker i gets  total * (1/Zi) / sum(1/Z)       the lowest impedance gets the most
series         speaker i gets  total * Zi / sum(Z)             the highest impedance gets the most
series-parallel                total / 2 per branch, then as in series
```

### Two speakers that fit

```console
$ python3 -m garage_audio.multizone_impedance_tap_engine --preset two_8ohm_parallel_4ohm_amp_safe
Mode: low_z
  z_nom_eq_ohm: 4
  z_min_eq_ohm: 3
  total_power_w: 150
  speaker_power_w: 75, 75
  amp_load_safe: true
High-pass: 18 Hz
Trim: 0.00 dB
Limiter: -1 dBFS
Flags:
  IMPEDANCE_LOAD_SAFE
  NO_POSITIVE_GAIN_OR_UNSAFE_LOAD_VERIFIED
```

### Why two 4 ohm speakers in parallel kill a 4 ohm amplifier

Together they are 2 ohm. At the same volume the amplifier has to supply twice the current that it was built for, and its output
transistors get much hotter. It may shut down, or it may fail. In the dips the load is lower still, about 1.5 ohm, and with a speaker
that dips further it is close to a short circuit. Below 1.5 ohm the engine refuses:

```console
$ python3 -m garage_audio.multizone_impedance_tap_engine --preset unsafe_two_4ohm_parallel_short_circuit
error: z_min_eq_ohm is 1.4 ohm, below the short-circuit floor of 1.5 ohm: this load can destroy the amplifier. Rewire in series or use speakers of a higher impedance
```

With the usual ratio of 0.75, the same pair is exactly at 1.5 ohm. The engine then does not refuse, but it flags the load as
`LOW_Z_BELOW_AMP_MIN_LOAD_CAPPED`. **That is not an approval.** Wire the two in series for 8 ohm.

### A load that is too low

```console
$ python3 -m garage_audio.multizone_impedance_tap_engine --preset two_8ohm_parallel_8ohm_amp_capped
Mode: low_z
  z_nom_eq_ohm: 4
  z_min_eq_ohm: 3
  total_power_w: 100
  speaker_power_w: 50, 50
  amp_load_safe: false
High-pass: 18 Hz
Trim: -3.01 dB
Limiter: -1 dBFS
Advice: Rewire from parallel to series: 16 ohm nominal instead of 4 ohm.
Note: The trim lowers the stress on the amplifier. It does not raise the impedance: rewire.
Flags:
  LOW_Z_BELOW_AMP_MIN_LOAD_CAPPED
  NO_POSITIVE_GAIN_OR_UNSAFE_LOAD_VERIFIED
```

The trim is `10 log10(nominal / amp_min_load)`, or `10 log10(minimum / (0.75 * amp_min_load))` if that cuts more. It brings the power back
to the rating of the amplifier, but the current stays higher than at its minimum load: by a factor of 1.41 in this example. Use it only
until you have rewired.

### What series wiring costs

The speakers in a series string share their impedance. Each one has the others between itself and the amplifier, so the amplifier controls
its cone less (less damping), and where the impedance of one rises, the level of the others changes. The flag is
`SERIES_WIRING_DAMPING_NOTE`. Use identical speakers in a string. If one opens, the whole string is silent.

## 70 V and 100 V lines

With many speakers or long cables, a transformer at every speaker makes the wiring simple. All speakers are in parallel, and each takes
the power of its tap. You add watts instead of ohms:

```text
total tap power    = sum of the taps
budget             = amplifier rating * 0.80
line impedance     = line voltage^2 / total tap power
trim               = 10 log10(budget / total)       only if the total is above the budget
```

- **The 80 % rule.** Transformers lose some power as heat, so commercial installers leave about 20 % of the amplifier free. Between the
  budget and 100 % the engine applies a trim. Above 100 % it refuses.
- **The high-pass is mandatory.** The magnetic flux in the iron core grows with voltage divided by frequency. In low bass the core
  saturates: the sound distorts, and the transformer turns into a very low impedance for the amplifier. The engine uses 70 Hz and refuses
  anything below 60 Hz. Put a subwoofer on its own low-impedance channel.

```console
$ python3 -m garage_audio.multizone_impedance_tap_engine --preset patio_70v_six_ceiling_speakers_safe
Mode: constant_voltage
  total_tap_w: 90
  safe_tap_budget_w: 96
  utilization_pct: 75
  equivalent_line_impedance_ohm: 54.4444
High-pass: 70 Hz
Trim: 0.00 dB
Limiter: -1 dBFS
Flags:
  CONSTANT_VOLTAGE_HEADROOM_SAFE
  TRANSFORMER_CORE_SATURATION_HPF_ACTIVE
  NO_POSITIVE_GAIN_OR_UNSAFE_LOAD_VERIFIED
```

The same six speakers on a 100 W amplifier are above the budget:

```console
$ python3 -m garage_audio.multizone_impedance_tap_engine --preset patio_70v_90pct_headroom_capped
Mode: constant_voltage
  total_tap_w: 90
  safe_tap_budget_w: 80
  utilization_pct: 90
  equivalent_line_impedance_ohm: 54.4444
High-pass: 70 Hz
Trim: -0.51 dB
Limiter: -1 dBFS
Note: The taps are above the headroom budget. Lower taps or a larger amplifier are the lasting repair.
Flags:
  CONSTANT_VOLTAGE_HEADROOM_CAPPED
  TRANSFORMER_CORE_SATURATION_HPF_ACTIVE
  NO_POSITIVE_GAIN_OR_UNSAFE_LOAD_VERIFIED
```

Bass on the line is refused:

```console
$ python3 -m garage_audio.multizone_impedance_tap_engine --preset unsafe_70v_25hz_transformer_saturation
error: transformer_hpf_hz must be at least 60 Hz: lower bass saturates the iron cores of the transformers; got 25
```

## CamillaDSP output

`--emit-yaml` prints a stereo configuration with a high-pass, the trim if there is one, and a limiter as the last step, the same for both
outputs. It must pass the [DSP linter](dsp-linter.md) without a violation or a warning, or nothing is printed. Set the names of your
devices, and merge the filters into your own configuration if you already have one.

```console
$ python3 -m garage_audio.multizone_impedance_tap_engine --preset patio_70v_90pct_headroom_capped --emit-yaml
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:Loopback,1"
    format: S32LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:0"
    format: S32LE
filters:
  protection_highpass:
    type: Biquad
    parameters:
      type: Highpass
      freq: 70.0
      q: 0.7071
  power_cap_trim:
    type: Gain
    parameters:
      gain: -0.511526
      scale: dB
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [protection_highpass, power_cap_trim, output_limiter]
```

The digital trim works only while nothing after it adds gain. Do not turn the amplifier up to make up for it.

## Your own values

```console
$ python3 -m garage_audio.multizone_impedance_tap_engine --mode low_z --wiring-topology series_parallel --speaker-impedances-ohm 4,4,4,4 --amp-min-load-ohm 4 --amp-power-at-min-load-w 200 --limiter-db -3
Mode: low_z
  z_nom_eq_ohm: 4
  z_min_eq_ohm: 3
  total_power_w: 200
  speaker_power_w: 50, 50, 50, 50
  amp_load_safe: true
High-pass: 18 Hz
Trim: 0.00 dB
Limiter: -3 dBFS
Note: Speakers in series share their voice-coil impedance: each one sees the others between itself and the amplifier, which reduces the damping, and an impedance peak of one changes the level of the others. Use identical speakers in a series string.
Flags:
  IMPEDANCE_LOAD_SAFE
  SERIES_WIRING_DAMPING_NOTE
  NO_POSITIVE_GAIN_OR_UNSAFE_LOAD_VERIFIED
```

```console
$ python3 -m garage_audio.multizone_impedance_tap_engine --mode constant_voltage --line-voltage-v 100 --speaker-taps-w 30,30,20,20 --amp-rated-w 160
Mode: constant_voltage
  total_tap_w: 100
  safe_tap_budget_w: 128
  utilization_pct: 62.5
  equivalent_line_impedance_ohm: 100
High-pass: 70 Hz
Trim: 0.00 dB
Limiter: -1 dBFS
Flags:
  CONSTANT_VOLTAGE_HEADROOM_SAFE
  TRANSFORMER_CORE_SATURATION_HPF_ACTIVE
  NO_POSITIVE_GAIN_OR_UNSAFE_LOAD_VERIFIED
```

Inputs can also replace those of a preset. `--json` prints everything, with the inputs, the trim, the advice and the flags.
`--list-presets` shows the presets. From Python, use `evaluate(mode, ...)`, `evaluate_preset(name)` and `camilladsp_yaml(result)`.

| Input | Mode | Default |
|---|---|---|
| `wiring_topology`, `speaker_impedances_ohm`, `amp_min_load_ohm`, `amp_power_at_min_load_w` | `low_z` | required |
| `z_min_ratio` | `low_z` | 0.75 |
| `sub_hpf_hz` | `low_z` | 18 |
| `line_voltage_v`, `speaker_taps_w`, `amp_rated_w` | `constant_voltage` | required |
| `headroom_limit_fraction` | `constant_voltage` | 0.80 |
| `transformer_hpf_hz` | `constant_voltage` | 70 |
| `limiter_db` | both | -1 |

## Flags

| Flag | Meaning |
|---|---|
| `IMPEDANCE_LOAD_SAFE` | The low-impedance load is within the rating of the amplifier |
| `LOW_Z_BELOW_AMP_MIN_LOAD_CAPPED` | The nominal load or its dip is too low: rewire. A trim is applied |
| `SERIES_WIRING_DAMPING_NOTE` | Speakers in series affect each other |
| `CONSTANT_VOLTAGE_HEADROOM_SAFE` | The taps are within the budget |
| `CONSTANT_VOLTAGE_HEADROOM_CAPPED` | The taps are between the budget and 100 %. A trim is applied |
| `TRANSFORMER_CORE_SATURATION_HPF_ACTIVE` | The high-pass of at least 60 Hz is in the chain |
| `NO_POSITIVE_GAIN_OR_UNSAFE_LOAD_VERIFIED` | Nothing boosts, and the load passed every refusal below |

## Safety bounds

The command exits with 0 for a result, also a capped one, and with 2 for a refusal. It refuses:

- a nominal or minimum impedance below 1.5 ohm
- series-parallel with fewer than four speakers, an odd number, or two unequal branches
- a line voltage other than 70 or 100 V
- taps that add up to more than the rating of the amplifier
- a transformer high-pass below 60 Hz, or a low-impedance high-pass below 18 Hz
- a headroom fraction of 0 or less, or above 0.85
- a limiter outside -12 to -0.1 dBFS
- `allow_short_circuit_load` and `allow_transformer_saturation`: no option switches the protection off
- an empty list, and values that are missing, not finite, not positive or not of the chosen mode

## Limitations

- The impedance is a nominal value and one ratio, not a curve. The real dips of different speakers may be at different frequencies.
- The power is an estimate. The engine does not know what a speaker can take: compare the share with its rating.
- Cable resistance, bridged amplifiers, the phase of the load and the insertion loss of each transformer are not calculated.
- A limiter and a trim do not protect against a short circuit in the wiring. Measure the resistance of the line with a meter before you
  connect the amplifier. An ordinary speaker reads somewhat below its nominal impedance. On a transformer line the meter shows only the
  low winding resistance, so an impedance meter is needed there.
