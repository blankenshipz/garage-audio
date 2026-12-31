# Bass management sum engine

A subwoofer and the mains both play around the crossover. If they arrive out of step there, they cancel, and the kick drum
disappears however far you turn the subwoofer up. This engine adds the two as complex vectors, recommends a polarity and **one
non-negative delay**, and offers a CamillaDSP configuration that **only cuts**. The code is in
`garage_audio/bass_management_sum_engine.py` (standard library only).

It is read-only: it plays nothing, applies nothing, writes no file and opens no audio device. The result is a calculation from the
values you type in, not a measurement.

## Quick start

Run every command from the root of the checkout.

```sh
python3 -m garage_audio.bass_management_sum_engine --list-presets
python3 -m garage_audio.bass_management_sum_engine --preset lr2_vs_lr4_inverted_suckout_fixed
python3 -m garage_audio.bass_management_sum_engine --preset lr2_vs_lr4_inverted_suckout_fixed --json
python3 -m garage_audio.bass_management_sum_engine --preset bw2_overlap_bump_cut_only_trimmed --emit-yaml
```

For your own system, give every value that you know. Options replace the values of the preset, and without `--preset` that is
`lr4_80hz_time_aligned_coherent`, so check the first lines of the output for values that are not yours:

```sh
python3 -m garage_audio.bass_management_sum_engine --crossover-hz 80 --mains-slope lr4 --sub-slope lr4 \
  --mains-natural-f3-hz 65 --mains-distance-m 3.0 --sub-distance-m 4.2 --sub-internal-dsp-latency-ms 6 \
  --current-sub-delay-ms 0 --current-mains-delay-ms 0 --current-sub-polarity normal
```

| Exit status | Meaning |
|---|---|
| 0 | Done |
| 2 | A value is refused or an argument is wrong: the reason is on stderr, and nothing is on stdout |

## Electrical and acoustic slopes

The slope in the DSP is the **electrical** one. What adds up in the room is the **acoustic** one: the filter times the response of
the speaker itself.

- If a driver is flat well past the crossover, the acoustic slope is the electrical one. Two LR4 slopes then add up flat.
- Small mains roll off on their own, often at 50 to 80 Hz. That is a second high-pass near the crossover. With a natural corner of
  65 Hz it turns the phase at 80 Hz by another 74 degrees. Enter it as `mains_natural_f3_hz`.
- The subsonic high-pass of the subwoofer turns the phase too, by about 21 degrees at 80 Hz for 20 Hz. The model includes it, as the
  configuration contains it.

| Slope | Filter | Each side at the crossover | In-phase sum |
|---|---|---|---|
| `lr4` | two 2nd-order Butterworth sections | -6 dB | flat |
| `bw4` | 4th-order Butterworth | -3 dB | +3 dB |
| `bw2` | 2nd-order Butterworth, needs one side inverted | -3 dB | +3 dB |
| `lr2` | 2nd-order Linkwitz-Riley (Q 0.5), needs one side inverted | -6 dB | flat |

An LR2 pair is 180 degrees apart at the crossover, so one side has to be inverted for the two to add up. The configuration
contains the same `LinkwitzRiley` order 2 filter that was modeled.

## Polarity fixes a suck-out, a boost does not

Near 180 degrees the two sides subtract. A boost raises both, so they still cancel, and only the amplifier and the woofer work
harder. A polarity flip turns the subtraction into a sum. `boost_crossover_null` is therefore always refused.

```sh
python3 -m garage_audio.bass_management_sum_engine --preset lr2_vs_lr4_inverted_suckout_fixed
```

```text
Crossover: 80 Hz, mains lr2, sub lr4, subsonic high-pass 20 Hz
Mains: 3 m, natural f3 65 Hz. Subwoofer: 3 m, sealed, latency 0 ms
Current: sub polarity inverted, sub delay 0.00 ms, mains delay 0.00 ms
  phase delta 142.9 deg, max dip -10.76 dB at 87.2 Hz, RMS error 5.75 dB, overlap bump 0.00 dB
Optimal: sub polarity normal, sub delay 1.00 ms, mains delay 0.00 ms
  phase delta 8.3 deg, max dip -0.24 dB at 49.0 Hz, RMS error 0.16 dB, overlap bump 0.00 dB
Overlap trim: none needed
DSP linter: pass
Flags:
  PHASE_CANCELLATION_SUCKOUT_DETECTED
  POLARITY_INVERSION_RECOMMENDED
  NO_POSITIVE_NULL_BOOST_VERIFIED
```

## A powered subwoofer that is late

The plate amplifier of many powered subwoofers has its own DSP, which can take several milliseconds. No setting can make the
subwoofer play earlier: that would need a negative delay. So the **mains have to wait**. Look up the latency or measure it, and
enter it as `sub_internal_dsp_latency_ms`.

```sh
python3 -m garage_audio.bass_management_sum_engine --preset sub_plate_amp_10ms_latency_mains_delayed
```

```text
Crossover: 80 Hz, mains lr4, sub lr4, subsonic high-pass 21 Hz
Mains: 3 m, natural f3 30 Hz. Subwoofer: 3 m, ported, latency 10 ms
Current: sub polarity normal, sub delay 0.00 ms, mains delay 0.00 ms
  phase delta 62.1 deg, max dip -3.96 dB at 61.7 Hz, RMS error 2.11 dB, overlap bump 0.00 dB
Optimal: sub polarity normal, sub delay 0.00 ms, mains delay 10.25 ms
  phase delta 2.7 deg, max dip -0.02 dB at 46.2 Hz, RMS error 0.01 dB, overlap bump 0.00 dB
Overlap trim: none needed
DSP linter: pass
Flags:
  DELAY_ALIGNMENT_IMPROVES_SUM
  NO_POSITIVE_NULL_BOOST_VERIFIED
```

The delay is a little more than 10 ms because the filters turn the phase as well. If picture and sound have to match, remember that
the mains are now later too.

## A hump is trimmed by a cut

```sh
python3 -m garage_audio.bass_management_sum_engine --preset bw2_overlap_bump_cut_only_trimmed
```

```text
Crossover: 80 Hz, mains bw2, sub bw2, subsonic high-pass 20 Hz
Mains: 3 m, natural f3 30 Hz. Subwoofer: 3 m, sealed, latency 0 ms
Current: sub polarity inverted, sub delay 0.00 ms, mains delay 0.00 ms
  phase delta 11.0 deg, max dip -0.12 dB at 40.0 Hz, RMS error 0.06 dB, overlap bump 2.92 dB
Optimal: sub polarity inverted, sub delay 0.00 ms, mains delay 0.25 ms
  phase delta 3.8 deg, max dip -0.08 dB at 40.0 Hz, RMS error 0.03 dB, overlap bump 2.95 dB
Overlap trim: -2.95 dB at 80 Hz, Q 1
DSP linter: pass
Flags:
  CROSSOVER_SUM_COHERENT
  OVERLAP_BUMP_TRIMMED_CUT_ONLY
  NO_POSITIVE_NULL_BOOST_VERIFIED
```

If the aligned sum is at least 1.5 dB too high at the crossover, a peaking cut (Q 1.0) of that size takes it out, at most 4 dB. It is
on the mains and the subwoofer alike, so it does not change their relative phase.

## What the numbers mean

| Field | Meaning |
|---|---|
| `phase_delta_deg` | Phase between mains and subwoofer at the crossover, 0 to 180 |
| `max_dip_db` | Deepest cancellation from half to twice the crossover (49 points) |
| `rms_flatness_error_db` | RMS of the deviation; the solver makes this as small as it can |
| `max_bump_db` | Highest level of the sum on the grid above the 0 dB passband, 0 or more (overlap peaking) |
| `overlap_bump_db` | Level of the sum at the crossover above the 0 dB passband; decides on the trim |

The dip and the RMS error are relative to the in-phase sum, the magnitude of the mains plus that of the subwoofer, so they show
cancellation. No sum can be above that reference, so a hump is measured against the 0 dB passband instead: `max_bump_db` over the
grid, and `overlap_bump_db` at the crossover, which decides on the trim.

The solver tries both polarities and 0 to 20 ms in steps of 0.25 ms, on the subwoofer **or** on the mains. If two results are equal,
the shorter delay wins, then the current polarity. The recommendation **replaces** the current delays; do not add it to them.

| Flag | Condition |
|---|---|
| `CROSSOVER_SUM_COHERENT` | Now: phase delta at most 35 degrees and dip above -2.5 dB |
| `PHASE_CANCELLATION_SUCKOUT_DETECTED` | Now: dip of -4 dB or deeper |
| `POLARITY_INVERSION_RECOMMENDED` | The best polarity is not the current one |
| `DELAY_ALIGNMENT_IMPROVES_SUM` | The delay lowers the RMS error by at least 1.5 dB, both against the best polarity without a delay and against the current settings |
| `OVERLAP_BUMP_TRIMMED_CUT_ONLY` | The peaking cut is in the configuration |
| `NO_POSITIVE_NULL_BOOST_VERIFIED` | No gain in the configuration is above 0 dB |

A sum can be coherent and still get a polarity recommendation: a flip together with another delay can be better by a fraction of a
dB. Compare the two RMS errors before you change a system that works.

## Presets

| Preset | Result |
|---|---|
| `lr4_80hz_time_aligned_coherent` | Coherent; the current setting is the best one |
| `lr2_vs_lr4_inverted_suckout_fixed` | Suck-out of almost 10 dB, fixed by normal polarity and 1 ms |
| `sub_plate_amp_10ms_latency_mains_delayed` | Mains delayed by 10.25 ms; ported, so with the port check |
| `bw2_overlap_bump_cut_only_trimmed` | Hump of 3 dB, trimmed by a cut |
| `unsafe_boost_crossover_null` | Refused, exit status 2 |
| `unsafe_negative_sub_delay` | Refused, exit status 2 |

## Safety bounds

Anything outside these is refused, and no configuration is given out. NaN, infinities and booleans are not numbers here.

| Value | Bound |
|---|---|
| Delays, current and recommended | 0 to 20 ms, never negative |
| `sub_internal_dsp_latency_ms` | 0 to 15 ms |
| `crossover_hz` | 30 to 250 Hz, with a note outside 40 to 200 Hz |
| `mains_distance_m`, `sub_distance_m` | 0.5 to 15 m |
| `mains_natural_f3_hz` | 1 to 1000 Hz |
| `speed_of_sound_mps` | 300 to 370 m/s |
| `limiter_db` | -12 to -0.1 dBFS, last on every output |
| `sub_hpf_hz`, sealed | At least 18 Hz, 20 Hz if not given |
| `sub_hpf_hz`, ported | At least 18 Hz and 0.75 of `fb_hz`, which is required; that is also the default |
| Every gain | 0 dB or below |

The subsonic high-pass must also be below the crossover. The configuration is checked by the [DSP linter](dsp-linter.md) and only
given out without a violation or a warning. It has two mains on outputs 0 and 1 and the subwoofer on output 2, and its devices are
placeholders.

## Limits of the model

- The room, the response of the subwoofer box and the level of the subwoofer are not in it. Both sides count as equally loud.
- The mains are taken for a 2nd-order roll-off. A ported main speaker rolls off more steeply and turns the phase further.
- If the mains or the subwoofer have a crossover filter of their own, switch it off. Otherwise it works on top of the one in the
  configuration.
- Measure the sum at the seat after the change, at a low level, before you trust it.

## Related guides

- [Phase advisor](phase-advisor.md)
- [Group delay advisor](group-delay-advisor.md)
- [Crossover designer engine](crossover-designer-engine.md)
- [Multi-subwoofer optimizer engine](multisub-optimizer-engine.md)
- [Subwoofer excursion protection engine](subwoofer-excursion-protection-engine.md)
- [Speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md)
