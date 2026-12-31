# Garage power circuit engine

Can the amplifier rack share the garage circuit with the shop vac, and what happens to the music when the compressor starts? This engine calculates what the amplifiers
draw from the wall, what is left of the [breaker budget](#breaker-budget), and how far the [voltage sags](#voltage-sag) at the outlet. If the circuit is too tight, it works out a
[cut-only trim and a limiter](#trim-and-limiter) as a CamillaDSP configuration. The code is in `garage_audio/garage_power_circuit_engine.py` (standard library only).

> **This is an advisory calculation, not an inspection.** It does not replace the nameplates, your local electrical code or a licensed electrician. All work on fixed wiring,
> breakers and GFCI devices belongs to an electrician. If something shocks, smells or gets hot, switch it off and stop using it.

It opens no audio device, does not use the network, switches nothing and applies nothing. Every report is marked `"applied": false`.

```mermaid
flowchart TD
    P["Panel: breaker 15, 16 or 20 A<br/>and GFCI or RCD"] --> W["Branch wire run<br/>14, 12, 10 or 8 AWG"]
    W --> S["Shared shop loads<br/>lights, mini-split, shop vac, compressor"]
    W --> A["Audio amplifier rack<br/>Class D, AB or H"]
    S --> B["Voltage sag and<br/>NEC 80 % budget"]
    A --> B
    B --> G["Cut-only Gain<br/>0 to -12 dB, only if needed"]
    G --> L["Limiter, always last<br/>-12.0 to -0.1 dBFS"]
```

## Quickstart

```sh
python3 -m garage_audio.garage_power_circuit_engine --list-presets
```

```text
Presets:
  dedicated_20a_12awg_class_d_clean        dedicated 20 A circuit, 600 W of Class-D and no shop loads: clean, no trim
  shared_15a_14awg_shop_vac_trimmed        500 W of Class-AB with compressed music next to an 8 A shop vac on 15 A: tight, trimmed
  garage_20a_compressor_inrush_advisory    800 W of Class-D on 20 A while an air compressor starts with 22 A: sag and trip advisory
  eu_230v_16a_workshop_clean               1000 W Class-H rack on a 230 V, 16 A circuit with an RCD: clean, low current
  unsafe_daisy_chained_power_strips        refused: power strips plugged into each other
  unsafe_20a_breaker_on_14awg_wire         refused: a 20 A breaker on wire for 15 A
  unsafe_missing_gfci_damp_garage          refused: no GFCI in a damp garage
```

Your own circuit needs the breaker, wire, length, amplifier watts and topology. You also have to state that the GFCI is there, after testing it:

```sh
python3 -m garage_audio.garage_power_circuit_engine --breaker-amps 20 --wire-gauge-awg 12 --panel-run-m 15 --amp-watts 1200 --topology class_ab --shop-continuous-amps 6 --gfci-protected
```

```text
Garage power circuit: MARGINAL_DEDICATED_RECOMMENDED (custom)
  Circuit         20 A at 120 V, 12 AWG, 15 m run, 0.156 ohm round trip
  Amplifiers      1200 W class_ab, crest 12 dB: 198 W, 247 VA from the wall
  Audio current   2.06 A continuous, 23.35 A at full-power peaks
  Shop loads      6 A continuous, 0 A motor inrush
  NEC 80 % limit  8.06 of 16 A, 50.4 % used, 7.94 A left
  Sustained sag   1.05 % to 118.7 V, headroom -0.09 dB
  Worst sag       3.82 % to 115.4 V at 29.4 A, headroom -0.34 dB
  Safe settings   trim 0.0 dB, limiter -1.0 dBFS (not applied)
  [MUSIC_PEAK_OVER_BREAKER] Full-power music peaks reach 29.4 A, above the 20 A rating. They last milliseconds, but sustained test tones would trip it.
  [TRANSIENT_VOLTAGE_SAG] The outlet sags by up to 3.8 % to 115.4 V: -0.34 dB on an unregulated amplifier.
  -> Have an electrician run a dedicated circuit for the audio rack, away from the shop loads.
Startup order:
  1. Switch on the source, DAC and DSP with the volume down. Wait 10 s.
  2. Check that the configuration with the limiter is loaded.
  3. Start compressor, shop vac and other shop loads now, one at a time, while the amplifiers are still off. Wait 10 s.
  4. Switch on the power amplifiers last, one at a time, 5 seconds apart. Wait 5 s.
  5. Raise the level slowly. No motor may start from here on.
  * Never start a compressor, shop vac or saw while the amplifiers are at full level: mute or turn down first.
  * Shut down in reverse: level down, amplifiers off, then the DAC and DSP.
  * If a breaker or GFCI trips, find the cause. Never fit a larger breaker or defeat the GFCI.
Advisory calculation only: nothing was switched or applied. It does not replace the nameplates, the local code or a licensed electrician, who has to do all work on fixed wiring.
```

## Presets

| Preset | Circuit and loads | Result |
|---|---|---|
| `dedicated_20a_12awg_class_d_clean` | 20 A, 120 V, GFCI, 12 AWG, 12 m; 600 W Class D, crest 12 dB | `SAFE`, 3.9 % of the limit, no trim |
| `shared_15a_14awg_shop_vac_trimmed` | 15 A, 120 V, GFCI, 14 AWG, 18 m; 500 W Class AB, **crest 6 dB**, 8 A shop vac | `MARGINAL_DEDICATED_RECOMMENDED`, 91.7 % of the limit, worst sag 4.5 %, trim -3.9 dB |
| `garage_20a_compressor_inrush_advisory` | 20 A, 120 V, GFCI, 12 AWG, 15 m; 800 W Class D, crest 12 dB, 22 A compressor inrush | `BREAKER_TRIP_RISK` while the motor starts, worst sag 4.0 %, no trim, dedicated circuit and staggered startup |
| `eu_230v_16a_workshop_clean` | 16 A, 230 V, RCD, 12 AWG, 15 m; 1000 W Class H, crest 12 dB | `SAFE`, 5.0 % of the limit, no trim |
| `unsafe_daisy_chained_power_strips` | Power strips plugged into each other | Refused, exit status 2 |
| `unsafe_20a_breaker_on_14awg_wire` | 20 A breaker on wire for 15 A | Refused, exit status 2 |
| `unsafe_missing_gfci_damp_garage` | No GFCI in a damp garage | Refused, exit status 2 |

Two choices need an explanation:

- **The shop vac preset uses a crest factor of 6 dB**, for compressed music. With dynamic music at 12 dB the same circuit is at 76.9 % of its limit, just below the point where a trim starts. The vac
  counts as continuous at its full 8 A, although it hardly runs for three hours.
- **The European preset uses 12 AWG** (3.3 mm²), the closest supported size that is not thinner than the usual 2.5 mm². Real 2.5 mm² copper has about 7.4 ohm/km, so its sag is
  about 1.4 times as high: still below 1 % here.

## Worked examples

### Shop vac on a shared circuit

```sh
python3 -m garage_audio.garage_power_circuit_engine --preset shared_15a_14awg_shop_vac_trimmed
```

```text
Garage power circuit: MARGINAL_DEDICATED_RECOMMENDED (shared_15a_14awg_shop_vac_trimmed)
  Circuit         15 A at 120 V, 14 AWG, 18 m run, 0.298 ohm round trip
  Amplifiers      500 W class_ab, crest 6 dB: 288 W, 360 VA from the wall
  Audio current   3.00 A continuous, 10.09 A at full-power peaks
  Shop loads      8 A continuous, 0 A motor inrush
  NEC 80 % limit  11.00 of 12 A, 91.7 % used, 1.00 A left
  Sustained sag   2.74 % to 116.7 V, headroom -0.24 dB
  Worst sag       4.50 % to 114.6 V at 18.1 A, headroom -0.40 dB
  Safe settings   trim -3.9 dB, limiter -3.9 dBFS (not applied)
  With the trim   80.0 % used, worst sag 3.10 %
  [CONTINUOUS_NEAR_LIMIT] 11.0 A continuous is 92 % of the 12 A limit (80 % of the 15 A breaker).
  [MUSIC_PEAK_OVER_BREAKER] Full-power music peaks reach 18.1 A, above the 15 A rating. They last milliseconds, but sustained test tones would trip it.
  [TRANSIENT_VOLTAGE_SAG] The outlet sags by up to 4.5 % to 114.6 V: -0.40 dB on an unregulated amplifier.
  -> Use the cut-only trim of -3.9 dB and the limiter at -3.9 dBFS.
  -> Have an electrician run a dedicated circuit for the audio rack, away from the shop loads.
Startup order:
  1. Switch on the source, DAC and DSP with the volume down. Wait 10 s.
  2. Check that the configuration with the limiter is loaded.
  3. Start compressor, shop vac and other shop loads now, one at a time, while the amplifiers are still off. Wait 10 s.
  4. Switch on the power amplifiers last, one at a time, 5 seconds apart. Wait 5 s.
  5. Raise the level slowly. No motor may start from here on.
  * Never start a compressor, shop vac or saw while the amplifiers are at full level: mute or turn down first.
  * Shut down in reverse: level down, amplifiers off, then the DAC and DSP.
  * If a breaker or GFCI trips, find the cause. Never fit a larger breaker or defeat the GFCI.
Advisory calculation only: nothing was switched or applied. It does not replace the nameplates, the local code or a licensed electrician, who has to do all work on fixed wiring.
```

The configuration for it:

```sh
python3 -m garage_audio.garage_power_circuit_engine --preset shared_15a_14awg_shop_vac_trimmed --emit-yaml
```

```yaml
# Garage power circuit: cut-only trim (if needed) and limiter. Calculated, not measured, and not applied.
# The devices are neutral pipes: put your own capture and playback devices in their place.
# Keep the limiter as the last filter, and start with the volume down.
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Stdin
    channels: 2
    format: S32_LE
  playback:
    type: Stdout
    channels: 2
    format: S32_LE
filters:
  power_sag_trim:
    type: Gain
    parameters:
      gain: -3.9
      scale: dB
      inverted: false
      mute: false
  power_safety_limiter:
    type: Limiter
    parameters:
      clip_limit: -3.9
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [power_sag_trim, power_safety_limiter]
```

### Compressor start

```sh
python3 -m garage_audio.garage_power_circuit_engine --preset garage_20a_compressor_inrush_advisory
```

```text
Garage power circuit: BREAKER_TRIP_RISK (garage_20a_compressor_inrush_advisory)
  Circuit         20 A at 120 V, 12 AWG, 15 m run, 0.156 ohm round trip
  Amplifiers      800 W class_d, crest 12 dB: 84 W, 92 VA from the wall
  Audio current   0.76 A continuous, 8.75 A at full-power peaks
  Shop loads      0 A continuous, 22 A motor inrush
  NEC 80 % limit  0.76 of 16 A, 4.8 % used, 15.24 A left
  Sustained sag   0.10 % to 119.9 V, headroom -0.01 dB
  Worst sag       4.01 % to 115.2 V at 30.8 A, headroom -0.36 dB
  Safe settings   trim 0.0 dB, limiter -1.0 dBFS (not applied)
  [MOTOR_START_OVER_BREAKER] 22.8 A while a motor starts is more than the 20 A breaker rating.
  [TRANSIENT_VOLTAGE_SAG] The outlet sags by up to 4.0 % to 115.2 V: -0.36 dB on an unregulated amplifier.
  -> Have an electrician run a dedicated circuit for the audio rack, away from the shop loads.
  -> Use the staggered startup: motors first, amplifiers last, and no motor start at full level.
Startup order:
  1. Switch on the source, DAC and DSP with the volume down. Wait 10 s.
  2. Check that the configuration with the limiter is loaded.
  3. Start compressor, shop vac and other shop loads now, one at a time, while the amplifiers are still off. Wait 10 s.
  4. Switch on the power amplifiers last, one at a time, 5 seconds apart. Wait 5 s.
  5. Raise the level slowly. No motor may start from here on.
  * Never start a compressor, shop vac or saw while the amplifiers are at full level: mute or turn down first.
  * Shut down in reverse: level down, amplifiers off, then the DAC and DSP.
  * If a breaker or GFCI trips, find the cause. Never fit a larger breaker or defeat the GFCI.
Advisory calculation only: nothing was switched or applied. It does not replace the nameplates, the local code or a licensed electrician, who has to do all work on fixed wiring.
```

There is no trim here, because turning the music down does not make the motor start more gently. The answer is a circuit of its own, or the
[startup sequence](#startup-sequence).

## Amplifier draw

| Topology | Efficiency | Power factor | Idle |
|---|---|---|---|
| `class_d` | 0.85 | 0.92 | 25 W |
| `class_ab` | 0.55 | 0.80 | 60 W |
| `class_h` | 0.72 | 0.86 | 40 W |

These are typical values for a whole rack, not those of one product.

```text
p_avg          = total_amp_rms_watts / 10^(crest_factor_db / 10)
wall_cont_w    = idle_w + p_avg / efficiency
wall_cont_va   = wall_cont_w / power_factor
i_audio_cont_a = wall_cont_va / v_nom

wall_peak_w    = idle_w + total_amp_rms_watts / efficiency       (crest 0 dB)
i_audio_peak_a = wall_peak_w / power_factor / v_nom
```

`crest_factor_db` is 12 for dynamic music (the default) and 6 for compressed EDM or bass tests. A sine wave test tone at full power is 0 dB in this scale: then the average current is the peak
current. `total_amp_rms_watts` is what the amplifiers can put out at 0 dBFS, all channels together.

## Breaker budget

A breaker may carry only 80 % of its rating continuously (NEC 210.19(A) and 210.20(A), for loads of three hours or more). The engine treats all running loads that way.

| Breaker | Supply | Thinnest wire | Continuous limit | Marginal from |
|---|---|---|---|---|
| 15 A | 120 V | 14 AWG | 12.0 A | 9.6 A |
| 16 A | 230 V | 12 AWG | 12.8 A | 10.24 A |
| 20 A | 120 V | 12 AWG | 16.0 A | 12.8 A |

The NEC does not apply in Europe. There the 80 % are a cautious planning value.

```text
continuous_limit_a = 0.80 * breaker_amps
i_total_cont_a     = shop_continuous_amps + i_audio_cont_a
utilization_pct    = 100 * i_total_cont_a / continuous_limit_a
headroom_a         = continuous_limit_a - i_total_cont_a
i_motor_start_a    = i_total_cont_a + shop_motor_inrush_amps
i_music_peak_a     = shop_continuous_amps + i_audio_peak_a
i_transient_a      = shop_continuous_amps + shop_motor_inrush_amps + i_audio_peak_a
```

The trip risk is that of the circuit as it is, **before** the trim. The worst finding counts:

| Risk | Finding | Condition |
|---|---|---|
| `BREAKER_TRIP_RISK` | `CONTINUOUS_OVER_NEC_80` | `i_total_cont_a` is above `continuous_limit_a` |
| | `MOTOR_START_OVER_BREAKER` | A motor inrush is given, and `i_motor_start_a` is above `breaker_amps` |
| `MARGINAL_DEDICATED_RECOMMENDED` | `CONTINUOUS_NEAR_LIMIT` | `utilization_pct` is 80 or more |
| | `MOTOR_INRUSH_SHARED` | Any motor inrush on the circuit |
| | `MUSIC_PEAK_OVER_BREAKER` | `i_music_peak_a` is above `breaker_amps` |
| | `TRANSIENT_VOLTAGE_SAG` | The worst sag is 3 % or more |
| | `TRIM_CANNOT_FIX` | The circuit stays beyond the limits of the [trim](#trim-and-limiter) even with it |
| `SAFE` | none | |

Music peaks alone are only marginal, because they last milliseconds and a thermal-magnetic breaker does not react to them. The motor rule is cautious: many breakers let a short start of
somewhat more than their rating pass. Do not count on it with a warm or old breaker.

## Voltage sag

| Wire | One conductor | Largest breaker |
|---|---|---|
| 14 AWG | 8.29 ohm/km | 15 A |
| 12 AWG | 5.21 ohm/km | 20 A |
| 10 AWG | 3.28 ohm/km | 30 A |
| 8 AWG | 2.06 ohm/km | 40 A |

```text
r_line_ohm           = 2 * panel_run_m * ohm_per_km / 1000        (there and back)
v_drop               = i_total * r_line_ohm + i_audio * r_cord_ohm
v_sag                = v_nom - v_drop
sag_pct              = 100 * v_drop / v_nom
sag_headroom_loss_db = 20 * log10(v_sag / v_nom)                  (never above 0 dB)
```

The report has this twice: for the sustained current (`i_total_cont_a`), and as `worst_...` for a full-power music peak in the moment when the motor starts (`i_transient_a`). An extension cord to the
rack (`r_cord_ohm`, 7.5 m if no length is given) carries only the audio current.

`sag_headroom_loss_db` is what an amplifier with an **unregulated** supply loses, because its rails follow the mains. A regulated switching supply holds its rails and takes more current instead.

## Trim and limiter

The trim starts when `utilization_pct` is 80 or more, or when the worst sag is above 5 %. It cuts the audio power until both are met:

```text
i_steady = 0.80 * continuous_limit_a - shop_continuous_amps
i_peak   = (0.05 * v_nom - (shop_continuous_amps + shop_motor_inrush_amps) * r_line_ohm) / (r_line_ohm + r_cord_ohm)
audio(i) = (i * v_nom * power_factor - idle_w) * efficiency
ratio    = min(audio(i_steady) / p_avg, audio(i_peak) / total_amp_rms_watts)
gain_db  = min(10 * log10(ratio), worst_sag_headroom_loss_db)     (rounded down to 0.1 dB, at least -12 dB)
limiter  = min(limiter_dbfs, gain_db)                             (-1.0 dBFS without a trim)
```

If -12 dB are not enough, or if the shop loads exceed the limits on their own, the trim is -12 dB, `trim_sufficient` is false and the report has `TRIM_CANNOT_FIX`. Then only a different circuit helps.

The limiter is always there and always the last filter. Without a trim there is no `Gain` filter. Every configuration is checked with the [DSP linter](dsp-linter.md) before it is
returned, and has to be free of violations and warnings. The devices are neutral pipes: merge the filters into your own configuration, keep the limiter last, lint the result
again, and start with the volume down.

The trim holds the current only if nothing after it adds gain. Do not turn the amplifier up to make up for it.

## Startup sequence

- [ ] Volume down. Source, DAC and DSP on **first**; wait 10 seconds.
- [ ] Check that the configuration with the limiter is loaded.
- [ ] Start shop loads now, one at a time, while the amplifiers are still off.
- [ ] Power amplifiers on **last**, one at a time, 5 seconds apart. Their capacitors draw an inrush too.
- [ ] Raise the level slowly.
- [ ] **Never start a motor while the amplifiers are at full level.** Mute or turn down first. A compressor starts by itself on its pressure switch: switch it off at the unit while you
  listen.
- [ ] Shut down in reverse: level down, amplifiers off, then the DAC and DSP.

## Safety invariants

These are refused with exit status 2 and no configuration. There is no option to override them:

| Code | Refused | Why |
|---|---|---|
| `daisy_chained_strips` | `--daisy-chain`, `--allow-daisy-chain` | The first strip carries the current of all and can catch fire |
| `undersized_extension_cord` | `--extension-cord-awg` above 14 (thinner) | The cord overheats before the breaker trips |
| `missing_gfci` | A GFCI is required but not confirmed | A ground fault in a damp garage can kill |
| `breaker_exceeds_wire` | For example 20 A on 14 AWG | The wire in the wall burns before the breaker trips |
| `positive_boost` | `--boost-db` above 0 | The engine only cuts |
| `limiter_bypass` | `--bypass-limiter` | The limiter always stays |
| `gfci_bypass` | `--bypass-gfci` | Ground-fault protection stays in service |
| `breaker_overload` | `--allow-breaker-overload` | The breaker and the 80 % rule protect the wire |

Also:

- The emitted gain is never above 0 dB, and `clip_limit` is always from -12.0 to -0.1 dBFS.
- Values that are missing, not finite or out of range are refused, also with exit status 2.
- The same input always gives the same output, byte for byte.

```sh
python3 -m garage_audio.garage_power_circuit_engine --preset unsafe_20a_breaker_on_14awg_wire
```

```text
refused: A 20 A breaker on 14 AWG wire is refused: the wire is rated for 15 A and can start a fire before the breaker trips. Have an electrician fit the right breaker or wire.
```

## Command

| Option | Value | Default |
|---|---|---|
| `--preset NAME` | A preset. Circuit options given with it replace its values, and its name is then marked `(modified)` | |
| `--list-presets`, `--all-presets` | The names, or the reports of all, with the refusals of the unsafe ones | |
| `--json`, `--emit-yaml` | JSON, or only the CamillaDSP configuration, instead of text | |
| `--breaker-amps` | 15 or 20 at 120 V, 16 at 230 V | **Required** |
| `--voltage` | 120 or 230 | 120 |
| `--wire-gauge-awg` | 14, 12, 10, 8 | **Required** |
| `--panel-run-m` | 0.5 to 150 m, one way | **Required** |
| `--amp-watts` | 1 to 20000 W | **Required** |
| `--topology` | `class_d`, `class_ab`, `class_h` | **Required** |
| `--crest-factor-db` | 0 to 30 dB | 12 |
| `--shop-continuous-amps` | 0 to 100 A | 0 |
| `--shop-motor-inrush-amps` | 0 to 200 A, in addition to the running loads | 0 |
| `--extension-cord-awg`, `--extension-cord-m` | 14, 12, 10, 8, and 0.5 to 50 m | None, 7.5 m |
| `--gfci-protected`, `--no-gfci-protected` | Whether there is a tested GFCI or RCD | Not protected |
| `--require-gfci`, `--no-require-gfci` | Whether the location needs one. Leave it on in a garage | Required |
| `--boost-db` | -12 to 0 dB. A cut is kept if it is deeper than the trim | 0 |
| `--limiter-dbfs` | -12.0 to -0.1 dBFS | -1.0 |

The exit status is 0 for a finished analysis, **also with `BREAKER_TRIP_RISK`**, and 2 for a refusal or an invalid input. `--all-presets` is 0 too. In a script, read `breaker_trip_risk` from
`--json`. A refusal with `--json` prints its `codes` on the standard output as well.

### From Python

```python
from garage_audio.garage_power_circuit_engine import Circuit, analyze_circuit, emit_camilladsp_yaml

circuit = Circuit(breaker_amps=15, wire_gauge_awg=14, panel_run_m=18, total_amp_rms_watts=500, topology='class_ab',
                  crest_factor_db=6, shop_continuous_amps=8, gfci_protected=True)
report = analyze_circuit(circuit)
print(report.risk, report.trim.gain_db, report.trim.limiter_dbfs)
print(emit_camilladsp_yaml(circuit))
```

Unsafe wiring raises `UnsafeCircuitError`, any other unusable input `GaragePowerCircuitError`.

## Limits of the model

- **Only the branch wire and one extension cord count.** The service cable, connections and old outlets add to the sag. Measure the voltage at the outlet under load if you can.
- **Currents are added as plain numbers**, without their phase, which is on the safe side.
- **The amplifier current is that at the nominal voltage.** A regulated supply draws a little more when the voltage sags.
- **Copper at 20 °C.** Warm wire has a higher resistance, and bundled wire or high temperatures need a lower breaker rating. Your electrician knows the rules.
- **A motor inrush is not on every nameplate.** It is often 3 to 8 times the running current.
- **Permitted is not the same as good.** A 14 AWG cord on a 20 A circuit is not refused, but an outlet next to the rack is better.

## See also

- [Power and grounding advisor](power-grounding-advisor.md): budgets with a list of loads, and hum
- [Amplifier headroom engine](amp-headroom-engine.md): the clipping point and the speaker rating
- [Hardware wiring and safety](guides/hardware-wiring-and-safety.md)
