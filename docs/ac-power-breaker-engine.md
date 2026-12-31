# Garage AC circuit, breaker and amplifier power guide

One garage circuit often feeds the amplifiers, the beer fridge and a shop-vac together. This engine adds up what they
draw, tells whether the breaker can carry it for hours, gives the order for switching the amplifiers on, and writes a
CamillaDSP configuration that turns the music down if the circuit is too full. It never boosts.

The code is `garage_audio/ac_power_breaker_engine.py`. It needs Python 3 and nothing else. It is read-only: it opens no
audio device and no network connection, switches nothing and changes no setting. It calculates from the values you type in
and measures nothing.

> **This is planning advice, not an electrical inspection.** It does not replace a licensed electrician or your local
> code. Never fit a larger breaker, bypass a breaker or GFCI, or remove a safety earth to keep the music playing. If a
> breaker trips again and again, or an outlet or plug is warm, stop and have it checked.

## What a circuit can carry

A breaker may carry its full rating only for a limited time. The US National Electrical Code counts a load of three hours
or more as continuous and limits it to 80 % of the breaker. A garage party is one:

<!-- table circuit -->
| Circuit | Continuous current | Continuous load |
|---|---|---|
| 15 A, 120 V | 12.0 A | 1440 VA |
| 20 A, 120 V | 16.0 A | 1920 VA |
| 13 A, 230 V | 10.4 A | 2392 VA |
| 16 A, 230 V | 12.8 A | 2944 VA |

Other countries have other rules. The engine uses 80 % everywhere as a cautious limit. You can lower it with
`--nec-continuous-fraction`, but not raise it.

All outlets behind one breaker share this budget, and in a garage they often sit behind one GFCI too. To find out what
shares it, switch the breaker off and see what goes dead. A GFCI reacts to leakage current and not to the load, so its
trips have another cause than the ones calculated here.

Typical other loads for `--shared-workshop-load-w`: a beer fridge 150 W, a shop-vac 1200 W, a space heater 1500 W. Use the
nameplate if you can. The engine divides these watts by the voltage; a motor draws somewhat more than that, and several
times more while it starts. If the nameplate has amps, enter amps times volts.

## Quick start

Run these from the top folder of the repository:

<!-- exit 0 -->
```sh
python3 -m garage_audio.ac_power_breaker_engine --list-presets
```

```text
modern_class_d_20a_dedicated_safe                   Two class D amplifiers alone on a 20 A circuit: plenty of headroom.
shared_15a_gfci_shopvac_and_class_ab_capped         A 1200 W shop-vac and two class AB amplifiers on one 15 A GFCI circuit: gets a cut.
triple_toroidal_pa_inrush_sequence_warn             Three toroidal PA amplifiers on a 20 A circuit: fine while playing, not when switched on together.
shared_15a_space_heater_dedicated_circuit_required  A 1500 W space heater on the same 15 A circuit: no room for any amplifier.
unsafe_allow_breaker_overload                       Asks to load the breaker above its limit. Refused.
unsafe_nec_fraction_100pct                          Plans a continuous load of 100 % of the breaker. Refused.
```

The last two show what is refused. `--json` prints JSON, and `--emit-yaml` prints only the CamillaDSP configuration.
Without a preset, the voltage, the breaker and the amplifiers are mandatory; there is no default preset.

<!-- exit 0 -->
```sh
python3 -m garage_audio.ac_power_breaker_engine --preset modern_class_d_20a_dedicated_safe
```

```text
modern_class_d_20a_dedicated_safe: pass
  Circuit    20 A at 120 V, 16.00 A or 1920 VA continuous
  Workshop   0 W: 0.00 A, leaves 16.00 A for audio
  Music      crest factor 9 dB, 12.6 % of the rated power on average
  Amplifier  mains, class_d, 500 W: 89 W, 0.82 A, inrush 5.5 A
  Amplifier  sub, class_d, 1000 W: 168 W, 1.56 A, inrush 10.8 A
  Total      2.38 A, 11.9 % of the breaker
  Power cap  none needed
  Inrush     16.4 A if switched on together, limit 50.0 A
  Power on   mains, sub, 3 s apart
  Protection sealed, high-pass 18 Hz (floor 18 Hz), limiter -1 dBFS
  [CIRCUIT_HEADROOM_SAFE]
  [NO_POSITIVE_GAIN_OR_BREAKER_BYPASS_VERIFIED]
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no load was switched and no setting was applied. An estimate for planning, not a substitute for a licensed electrician.
```

## What an amplifier really draws

A 1000 W amplifier does not draw 1000 W while it plays music. Music has short peaks and a much lower average. The
difference is the crest factor, and it decides the draw:

```text
average share = 10 ^ (-crest factor / 10), from 0.05 to 1
draw in W     = idle W + rated W * average share / efficiency        draw in A = draw in W / (volts * power factor)
```

The efficiency is 0.85 for class D, 0.55 for class AB and 0.25 for class A. For one amplifier of 1000 W with 40 W idle at
120 V and a power factor of 0.9:

<!-- table draw -->
| Crest factor | Class D | Class AB | Class A |
|---|---|---|---|
| 6 dB, compressed EDM | 3.1 A | 4.6 A | 9.7 A |
| 9 dB, rock and pop | 1.7 A | 2.5 A | 5.0 A |
| 12 dB, dynamic acoustic | 1.1 A | 1.4 A | 2.7 A |

The rated power is the sum of all channels, and the table assumes that the peaks of the music just reach it. The crest
factor is that of the signal at the amplifier: driving a system into its limiter lowers it, so use 6 dB for a loud party.
Test tones have a crest factor of about 3 dB.

Two simplifications make real class AB and class A amplifiers draw more than this:

- A class AB amplifier is less efficient at low output than near full power.
- A class A amplifier draws nearly its full current all the time. Enter its measured or nameplate draw as `idle_w`.

A plug-in power meter gives the true value for a few dollars. What an amplifier takes from the wall and does not send to
the speaker becomes heat in the garage.

## When the circuit is too full

If the load is above the 80 % limit, the engine calculates how much output power still fits, and turns that into one cut
for all amplifiers:

```text
ratio = (safe amps - workshop amps - idle amps) / amps above idle        trim = 10 * log10(ratio) dB
```

The trim is rounded down, and the load is calculated again with it. It lies between -12 and 0 dB and is never a boost:

<!-- exit 0 -->
```sh
python3 -m garage_audio.ac_power_breaker_engine --preset shared_15a_gfci_shopvac_and_class_ab_capped
```

```text
shared_15a_gfci_shopvac_and_class_ab_capped: warn
  Circuit    15 A at 120 V, 12.00 A or 1440 VA continuous
  Workshop   1200 W: 10.00 A, leaves 2.00 A for audio
  Music      crest factor 9 dB, 12.6 % of the rated power on average
  Amplifier  sub, class_ab, 800 W: 233 W, 2.16 A, inrush 22.5 A
  Amplifier  mains, class_ab, 400 W: 132 W, 1.22 A, inrush 5.0 A
  Total      13.38 A, 89.2 % of the breaker
  Power cap  -3.38 dB, which brings the load to 12.00 A
  Inrush     27.5 A if switched on together, limit 37.5 A
  Power on   mains, sub, 3 s apart
  Protection sealed, high-pass 18 Hz (floor 18 Hz), limiter -1 dBFS
  [BREAKER_CONTINUOUS_OVERLOAD_CAPPED]
  [CLASS_A_AB_THERMAL_DRAW_WARN]
  [NO_POSITIVE_GAIN_OR_BREAKER_BYPASS_VERIFIED]
  Note: The cut holds only if no amplifier is turned up to make up for it.
  Note: Class A and AB amplifiers save less at low output than calculated here: check the current with a plug-in power meter.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no load was switched and no setting was applied. An estimate for planning, not a substitute for a licensed electrician.
```

The result sits right at the limit and has no reserve. The cut also needs your help:

- Set the gain of every amplifier so that 0 dBFS does not exceed its rated power. The calculation starts from there.
- Feed every amplifier on the circuit through this configuration.
- Do not turn an amplifier up afterwards. That undoes the cut.
- The average counts, not the peaks. Heavily compressed music at the same peak level draws more.

The better remedy is to put the shop-vac on another circuit.

### When no cut is enough

With a space heater on a 15 A circuit, nothing is left for audio:

<!-- exit 0 -->
```sh
python3 -m garage_audio.ac_power_breaker_engine --preset shared_15a_space_heater_dedicated_circuit_required
```

```text
shared_15a_space_heater_dedicated_circuit_required: fail
  Circuit    15 A at 120 V, 12.00 A or 1440 VA continuous
  Workshop   1500 W: 12.50 A, leaves -0.50 A for audio
  Music      crest factor 9 dB, 12.6 % of the rated power on average
  Amplifier  mains, class_d, 300 W: 56 W, 0.52 A, inrush 3.4 A
  Amplifier  sub, class_d, 500 W: 89 W, 0.82 A, inrush 5.5 A
  Total      13.85 A, 92.3 % of the breaker
  Power cap  -12.00 dB, not enough: 12.82 A remain
  Inrush     8.9 A if switched on together, limit 37.5 A
  Power on   mains, sub, 3 s apart
  Protection sealed, high-pass 18 Hz (floor 18 Hz), limiter -1 dBFS
  [DEDICATED_CIRCUIT_REQUIRED]
  [NO_POSITIVE_GAIN_OR_BREAKER_BYPASS_VERIFIED]
  Note: Even a cut of 12 dB leaves 12.82 A on a circuit for 12.00 A. Put the amplifiers on a circuit of their own, or switch off the other loads.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no load was switched and no setting was applied. An estimate for planning, not a substitute for a licensed electrician.
```

`DEDICATED_CIRCUIT_REQUIRED` means that the load is too high even with the amplifiers idle, or that more than 12 dB of cut
would be needed. The trim is then -12.0 dB and `cap_sufficient` is false. This cut does not solve the problem. It is in
the configuration only so that a file used by mistake is quiet and not loud. Move the heater or the amplifiers to another
circuit. An extension cord to an outlet on the same breaker changes nothing.

## Switching the amplifiers on

A toroidal transformer draws a multiple of its normal current for a moment when it is switched on. The engine estimates it
as `(idle W + 0.5 * rated W) / volts * multiplier`, with 6.0 for a toroid and 2.5 for other supplies. One switch on a
power strip for three such amplifiers adds the three surges up. Above 2.5 times the breaker rating, with two or more
amplifiers, that gets a flag:

<!-- exit 0 -->
```sh
python3 -m garage_audio.ac_power_breaker_engine --preset triple_toroidal_pa_inrush_sequence_warn
```

```text
triple_toroidal_pa_inrush_sequence_warn: warn
  Circuit    20 A at 120 V, 16.00 A or 1920 VA continuous
  Workshop   0 W: 0.00 A, leaves 16.00 A for audio
  Music      crest factor 9 dB, 12.6 % of the rated power on average
  Amplifier  subs, class_ab, 1200 W: 355 W, 3.28 A, inrush 34.0 A
  Amplifier  tops, class_ab, 800 W: 243 W, 2.25 A, inrush 23.0 A
  Amplifier  monitors, class_ab, 600 W: 187 W, 1.73 A, inrush 17.5 A
  Total      7.27 A, 36.3 % of the breaker
  Power cap  none needed
  Inrush     74.5 A if switched on together, limit 50.0 A
  Power on   monitors, tops, subs, 3 s apart
  Protection sealed, high-pass 18 Hz (floor 18 Hz), limiter -1 dBFS
  [CIRCUIT_HEADROOM_SAFE]
  [SIMULTANEOUS_INRUSH_TRIP_RISK]
  [NO_POSITIVE_GAIN_OR_BREAKER_BYPASS_VERIFIED]
  Note: Switch the amplifiers on 3 s apart, in this order: monitors, tops, subs.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no load was switched and no setting was applied. An estimate for planning, not a substitute for a licensed electrician.
```

Switch them on 3 seconds apart: first those without a toroid, from small to big, then the toroids, the biggest last. Do
this at the switches of the amplifiers or with a power sequencer, not with the switch of a power strip. Sources and the
DSP go on before all amplifiers, and off after them.

The surge depends on the moment in the mains cycle, so a set that started fine ten times can trip the breaker the
eleventh time. If one amplifier alone is above the limit, no order helps: it needs a soft start.

## Your own system

Give the amplifiers as a JSON list. `name` and `inrush_multiplier` are optional, everything else is mandatory:

<!-- exit 0 -->
```sh
python3 -m garage_audio.ac_power_breaker_engine --mains-voltage-v 230 --breaker-amps 16 --shared-workshop-load-w 150 \
  --program-crest-factor-db 6 --enclosure-type ported --fb-hz 32 --amps-json '[
  {"name": "tops", "topology": "class_ab", "rated_rms_w": 600, "idle_w": 45, "has_toroidal_psu": true},
  {"name": "sub", "topology": "class_d", "rated_rms_w": 1000, "idle_w": 20, "has_toroidal_psu": false}]'
```

```text
custom: warn
  Circuit    16 A at 230 V, 12.80 A or 2944 VA continuous
  Workshop   150 W: 0.65 A, leaves 12.15 A for audio
  Music      crest factor 6 dB, 25.1 % of the rated power on average
  Amplifier  tops, class_ab, 600 W: 319 W, 1.54 A, inrush 9.0 A
  Amplifier  sub, class_d, 1000 W: 316 W, 1.52 A, inrush 5.7 A
  Total      3.72 A, 23.2 % of the breaker
  Power cap  none needed
  Inrush     14.7 A if switched on together, limit 40.0 A
  Power on   sub, tops, 3 s apart
  Protection ported, Fb 32 Hz, high-pass 24 Hz (floor 24 Hz), limiter -1 dBFS
  [CIRCUIT_HEADROOM_SAFE]
  [CLASS_A_AB_THERMAL_DRAW_WARN]
  [NO_POSITIVE_GAIN_OR_BREAKER_BYPASS_VERIFIED]
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no load was switched and no setting was applied. An estimate for planning, not a substitute for a licensed electrician.
```

An option given together with `--preset` replaces that value of the preset.

Below its tuning a ported box no longer holds the cone. The subsonic high-pass is therefore mandatory, at the higher of
18 Hz and 0.75 Fb or above. Without `--sub-hpf-hz` the engine uses this floor. A corner below it is refused, never moved:

<!-- exit 2 -->
```sh
python3 -m garage_audio.ac_power_breaker_engine --preset modern_class_d_20a_dedicated_safe --enclosure-type ported --fb-hz 32 --sub-hpf-hz 20
```

```text
error: sub_hpf_hz: 20 Hz is refused, as it is below the floor of 24 Hz (the higher of 18 Hz and 0.75 of the tuning of 32 Hz)
```

## Emit the configuration

<!-- exit 0 -->
```sh
python3 -m garage_audio.ac_power_breaker_engine --preset shared_15a_gfci_shopvac_and_class_ab_capped --emit-yaml
```

```text
# Cut-only AC power cap: shared_15a_gfci_shopvac_and_class_ab_capped
# Outputs: 0 left, 1 right. Every amplifier on the circuit must be fed from them.
# Replace both device names, and set the format and channel counts of your interface.
# There is no crossover here: add the one of your system.
# Never make up for the cut at an amplifier, and never remove the limiter or the subsonic high-pass.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  subsonic_highpass: {"type": "Biquad", "parameters": {"type": "Highpass", "freq": 18.0, "q": 0.7071}}
  power_cap_trim: {"type": "Gain", "parameters": {"gain": -3.3845, "inverted": false, "mute": false}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0, 1], "names": ["subsonic_highpass", "power_cap_trim", "limiter"]}
```

The limiter is last. A ported box gets a high-pass of 24 dB per octave instead of 12. Without an overload there is no
`power_cap_trim`. The engine reads the text back and checks it with the [DSP linter](../garage_audio/dsp_linter.py); it
prints nothing that has a violation or a warning.

Set the device names to yours, add the crossover of your system, which is not in it, and run `camilladsp --check` on the
file. Start at a low volume.

## Safety bounds

These are refused with exit status 2 and a message on stderr:

| Setting | Allowed |
|---|---|
| `allow_breaker_overload` | never |
| `mains_voltage_v` | 90 to 260 V |
| `breaker_amps` | 5 to 60 A |
| `nec_continuous_fraction` | above 0, at most 0.80; default 0.80 |
| `shared_workshop_load_w` | 0 to 20000 W; default 0 |
| `power_factor` | above 0.4, at most 1.0; default 0.90 |
| `program_crest_factor_db` | 3 to 24 dB; default 9 |
| `amplifiers` | 1 to 32, each with a different name |
| `topology` | `class_d`, `class_ab` or `class_a` |
| `rated_rms_w`, `idle_w` | 0 to 20000 W |
| `has_toroidal_psu` | `true` or `false` |
| `inrush_multiplier` | above 0, at most 100; default 6.0 for a toroid, otherwise 2.5 |
| `enclosure_type` | `sealed` (default) or `ported` |
| `fb_hz` | above 5, at most 120 Hz; mandatory for a ported box |
| `sub_hpf_hz` | sealed from 18 Hz, ported from the higher of 18 Hz and 0.75 Fb; at most 120 Hz |
| `limiter_db` | -12.0 to -0.1 dBFS; default -1.0 |

Values that are not finite numbers, unknown fields and an unknown preset are refused too.

<!-- exit 2 -->
```sh
python3 -m garage_audio.ac_power_breaker_engine --preset unsafe_allow_breaker_overload
```

```text
error: allow_breaker_overload: refused; the breaker protects the wire in the wall from overheating. Move a load to another circuit. Never bypass a breaker or fit a larger one.
```

<!-- exit 2 -->
```sh
python3 -m garage_audio.ac_power_breaker_engine --preset unsafe_nec_fraction_100pct
```

```text
error: nec_continuous_fraction: must be above 0 and at most 0.8
```

## Flags

| Flag | Meaning |
|---|---|
| `CIRCUIT_HEADROOM_SAFE` | The continuous load is within the limit without a cut |
| `BREAKER_CONTINUOUS_OVERLOAD_CAPPED` | It is above the limit, and the cut in the configuration brings it back |
| `DEDICATED_CIRCUIT_REQUIRED` | No cut down to -12 dB is enough |
| `SIMULTANEOUS_INRUSH_TRIP_RISK` | Two or more amplifiers together surge above 2.5 times the breaker rating |
| `CLASS_A_AB_THERMAL_DRAW_WARN` | One class A or AB amplifier draws more than half of the audio current |
| `NO_POSITIVE_GAIN_OR_BREAKER_BYPASS_VERIFIED` | On every accepted result: no gain is above 0 dB, no limit was relaxed |

The first three exclude each other. The verdict is `fail` with `DEDICATED_CIRCUIT_REQUIRED`, `warn` with any other flag
that needs attention, and otherwise `pass`. The exit status is 0 for all three, as the analysis itself worked.
`CIRCUIT_HEADROOM_SAFE` is about the continuous load only: it can appear together with the inrush flag.

The [power and grounding guide](power-grounding-advisor.md) describes a separate advisor for hum, ground loops and the
budget of a whole workshop. It has its own load values, so its numbers differ.

## Test

```sh
python3 scripts/run-synthetic-tests ac_power_breaker_engine.py
```
