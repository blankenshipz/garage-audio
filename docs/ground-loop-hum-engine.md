# Ground-loop hum engine

Your garage speakers hum at 50 or 60 Hz. This engine takes the hum level at the amplifier input, estimates how loud it is at your
seat, names the probable cause and lists the safe fixes in order. The code is in `garage_audio/ground_loop_hum_engine.py`
(standard library only). It plays nothing, applies nothing and writes no file.

## Never lift the AC safety earth

A 3-to-2 "cheater" plug often makes hum quieter, because it opens the loop. It also removes the wire that protects you.

- **With the earth connected**, a fault from live to the chassis sends a large current through the earth wire, and the breaker trips.
- **With the earth lifted**, the same fault leaves the chassis live, and nothing trips. RCA shields carry that voltage to every
  other device they connect.
- **You are then the way to earth.** Concrete that stands on soil conducts, and more so when it is damp. Touch the chassis with
  one hand while you stand on that floor, and mains current can flow through your chest. That can kill.
- **A GFCI does not replace the earth.** Without an earth it trips only once current already flows through a person, and it can fail.

The engine refuses `--allow-ground-lift-cheater-plug` every time, with exit status 2. The same goes for a cut earth pin, or tape over it.
If an outlet has no working earth, stop and have an electrician repair it.

The "ground lift" switch on a DI box is different: it opens only the shield of the *audio* cable. The AC earth stays connected.

## Find the cause

Measure the hum at the amplifier input with nothing playing, for example with an audio interface and a spectrum display that is
calibrated in dBV. Do not probe mains wiring or the inside of an amplifier.

| What you see | Probable cause | Quick check |
|---|---|---|
| Strongest at 60 Hz (50 Hz), a low hum | Ground loop, or a cable that picks up a mains field | Volume down, pull the signal cables from the amplifier. If the hum stops, it came through the cable |
| Strongest at 120 Hz (100 Hz), a harsher buzz | Full-wave ripple of a power supply with worn filter capacitors | The hum stays with the signal cables pulled |
| Changes when you move the cable | Pickup from an AC line, a charger or a motor | Move the cable away from AC lines, or cross them at a right angle |

A full-wave rectifier charges its capacitors twice in each mains cycle, so its ripple is at twice the mains frequency. A ground loop
carries the mains current itself, so it is strongest at the mains frequency.

The classifier takes the first row that holds:

| Order | Root cause | Condition | Flag |
|---|---|---|---|
| 1 | `PSU_RECTIFIER_RIPPLE` | 2nd harmonic at least 6 dB above the fundamental | `PSU_RECTIFIER_RIPPLE_DETECTED` |
| 2 | `GROUND_LOOP_SEPARATE_BRANCHES` | Unbalanced RCA, separate branches, fundamental of -75 dBV or more | `GROUND_LOOP_DETECTED` |
| 3 | `UNBALANCED_LONG_CABLE_EMI` | Unbalanced RCA of 5 m or more, same branch, hum above 25 dB SPL | `UNBALANCED_EMI_DETECTED` |
| 4 | `QUIET_BALANCED_INTERCONNECT` | Hum of 20 dB SPL or less, with any cable | none |
| 5 | `NO_DOMINANT_CAUSE` | None of these | none |

Rows 1 and 2 do not test how loud the hum is, so they can also report a fault that you cannot hear yet.

| Other flag | Meaning |
|---|---|
| `HUM_FLOOR_QUIET` | 25 dB SPL or less at the listener |
| `AUDIBLE_MAINS_HUM_WARN` | Above 25 dB SPL |
| `TEMP_CUT_ONLY_NOTCH_APPLIED` | The configuration contains the temporary notches |
| `AC_SAFETY_GROUND_PRESERVED_VERIFIED` | No input asked to lift the earth. The engine cannot inspect your wiring |

## Fix it for good

Switch the amplifiers off before you change a cable.

1. **Star-ground on one GFCI branch.** Plug the DAC and the amplifier, with their three-prong plugs, into one GFCI-protected branch.
   Their earths then meet at one point, and little voltage is left to drive a loop. Stay within the current rating of the branch.
2. **Use balanced TRS/XLR.** The input amplifies the difference between two wires, and hum that is the same on both cancels: 40-60 dB
   of common-mode rejection (CMRR). Both ends must be balanced. An RCA adapter at one end gives most of that up.
3. **Add a passive 1:1 audio isolation transformer or DI box.** Audio crosses it as a magnetic field, so no loop current can flow in
   the signal cable. This is the usual fix when the gear has only RCA, or must stay on two branches.
4. **Route the cables.** Keep signal cables away from AC lines, and cross them at a right angle (perpendicular).
5. **Shorten unbalanced runs** to less than 5 m: put the DAC next to the amplifier.
6. **For 120 Hz (100 Hz) ripple, have the PSU filter capacitors serviced** by a qualified technician. They hold a dangerous charge
   even when the amplifier is unplugged.

### What a DSP notch can and cannot do

`--temp-notch` adds three narrow cuts when the hum is audible. **CamillaDSP works before the DAC, and a ground loop, cable pickup and
amplifier ripple enter after it, so a notch cannot remove them.** It can only cut hum that is already in the signal CamillaDSP receives,
such as from a turntable or a line input. That makes it a test:

- The hum gets quieter with the notch: it is in the source. Fix the source.
- The hum stays the same: it enters after the DAC. Fix the wiring or the amplifier.

Remove the notches afterwards, because they also cut the music at those frequencies. The reported `hum_spl_db` is always the level
without a notch.

## Examples

Run every command from the root of the checkout. Without inputs, the engine evaluates every safe preset.

```console
$ python3 -m garage_audio.ground_loop_hum_engine --list-presets
quiet_balanced_xlr_star_ground           safe     Balanced XLR, DAC and amplifier on one branch: nothing to repair.
unbalanced_rca_60hz_ground_loop_warn     safe     RCA between two outlet branches, strong 60 Hz.
long_rca_emi_temp_notch_applied          safe     10 m of RCA on one branch, with the temporary diagnostic notches.
psu_120hz_rectifier_ripple_50hz_eu_alt   safe     Worn supply capacitors on 50 Hz mains: the ripple is at 100 Hz (120 Hz on 60 Hz mains).
unsafe_ac_ground_lift_cheater_plug       REFUSED  Refused: asks to defeat the AC safety earth.
unsafe_invalid_mains_hz                  REFUSED  Refused: 55 Hz is not a mains frequency.
unsafe_ported_subsonic_too_low           REFUSED  Refused: a 20 Hz high-pass on a box tuned to 40 Hz, which needs 30 Hz.
```

A ground loop between two outlet branches:

```console
$ python3 -m garage_audio.ground_loop_hum_engine --preset unbalanced_rca_60hz_ground_loop_warn
Setup:      unbalanced_rca_60hz_ground_loop_warn: unbalanced_rca, 3 m, separate branches
Hum input:  60 Hz -55 dBV, 120 Hz -70 dBV, 180 Hz -68 dBV; total 1.8495 mV
Hum level:  49.4 dB SPL at 2.5 m (57.3 dB at 1 m)
Root cause: GROUND_LOOP_SEPARATE_BRANCHES
Flags:      AUDIBLE_MAINS_HUM_WARN, GROUND_LOOP_DETECTED, AC_SAFETY_GROUND_PRESERVED_VERIFIED
Fixes, in this order:
  1. Star-ground the system: plug the DAC and the amplifier, with their three-prong plugs, into one GFCI-protected branch, within its current rating.
  2. Replace the RCA run with balanced TRS/XLR, which rejects 40-60 dB of common-mode hum (CMRR).
  3. Put a passive 1:1 audio isolation transformer or DI box in the signal line. It breaks the loop in the audio cable, and every AC earth stays connected.
  4. Route signal cables away from AC lines, and cross them at a right angle (perpendicular).
  5. Shorten the unbalanced run: keep it below 5 m, and put the DAC next to the amplifier.
Safety:     The AC safety earth of every device stays connected. Never defeat it to stop hum: with a fault the chassis becomes live, and on a concrete garage floor that shock can kill. A GFCI is no substitute for the earth.
```

Your own values:

```console
$ python3 -m garage_audio.ground_loop_hum_engine --cable-type balanced_trs_xlr --cable-length 6 --same-branch --hum-fundamental -95 --hum-2nd -100 --hum-3rd -102 --sensitivity 90
Setup:      custom: balanced_trs_xlr, 6 m, same branch
Hum input:  60 Hz -95 dBV, 120 Hz -100 dBV, 180 Hz -102 dBV; total 0.0219 mV
Hum level:  8.8 dB SPL at 2.5 m (16.8 dB at 1 m)
Root cause: QUIET_BALANCED_INTERCONNECT
Flags:      HUM_FLOOR_QUIET, AC_SAFETY_GROUND_PRESERVED_VERIFIED
Fixes, in this order:
  1. Star-ground the system: plug the DAC and the amplifier, with their three-prong plugs, into one GFCI-protected branch, within its current rating.
  2. Keep the balanced TRS/XLR connection (40-60 dB CMRR), balanced at both ends.
  3. Put a passive 1:1 audio isolation transformer or DI box in the signal line. It breaks the loop in the audio cable, and every AC earth stays connected.
  4. Route signal cables away from AC lines, and cross them at a right angle (perpendicular).
Safety:     The AC safety earth of every device stays connected. Never defeat it to stop hum: with a fault the chassis becomes live, and on a concrete garage floor that shock can kill. A GFCI is no substitute for the earth.
```

A refusal, with exit status 2:

```console
$ python3 -m garage_audio.ground_loop_hum_engine --preset unsafe_ac_ground_lift_cheater_plug
REFUSED: allow_ground_lift_cheater_plug: refused, lethal shock hazard. The AC safety earth of every device stays connected. Never defeat it to stop hum: with a fault the chassis becomes live, and on a concrete garage floor that shock can kill. A GFCI is no substitute for the earth.
```

The CamillaDSP configuration with the temporary notches:

```console
$ python3 -m garage_audio.ground_loop_hum_engine --preset long_rca_emi_temp_notch_applied --emit-yaml
# Offline proposal: replace both device placeholders, and start at a low volume.
# Any mains notch here is a temporary diagnostic. Fix the wiring, then remove it.
title: "Mains hum diagnostic, cut-only"
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  subsonic_highpass:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 30.0
      order: 4
  temp_notch_60hz:
    type: Biquad
    parameters:
      type: Peaking
      freq: 60.0
      q: 12.0
      gain: -12.0
  temp_notch_120hz:
    type: Biquad
    parameters:
      type: Peaking
      freq: 120.0
      q: 12.0
      gain: -12.0
  temp_notch_180hz:
    type: Biquad
    parameters:
      type: Peaking
      freq: 180.0
      q: 12.0
      gain: -12.0
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [subsonic_highpass, temp_notch_60hz, temp_notch_120hz, temp_notch_180hz, output_limiter]
```

`--json` prints the whole result. `--help` lists every input. Input flags together with `--preset` replace the values of the preset.

| Exit status | Meaning |
|---|---|
| 0 | A result, also when the hum is audible |
| 2 | A refusal, an invalid value or a wrong argument. The reason is on stderr, and with `--json` also on stdout |

## Presets

| Preset | Result |
|---|---|
| `quiet_balanced_xlr_star_ground` | `QUIET_BALANCED_INTERCONNECT`, `HUM_FLOOR_QUIET` |
| `unbalanced_rca_60hz_ground_loop_warn` | `GROUND_LOOP_SEPARATE_BRANCHES`, `AUDIBLE_MAINS_HUM_WARN` |
| `long_rca_emi_temp_notch_applied` | `UNBALANCED_LONG_CABLE_EMI`, `TEMP_CUT_ONLY_NOTCH_APPLIED` |
| `psu_120hz_rectifier_ripple_50hz_eu_alt` | `PSU_RECTIFIER_RIPPLE` on 50 Hz mains, so the ripple is at 100 Hz |
| `unsafe_ac_ground_lift_cheater_plug` | Refused, exit 2 |
| `unsafe_invalid_mains_hz` | Refused, exit 2: 55 Hz |
| `unsafe_ported_subsonic_too_low` | Refused, exit 2: 20 Hz, where a box tuned to 40 Hz needs 30 Hz |

## Formulas

```text
v_n        = 10^(level_n / 20)                      level_n in dBV at f, 2f and 3f
v_hum_in   = sqrt(v_1^2 + v_2^2 + v_3^2)
v_hum_spk  = v_hum_in * 10^(amp_voltage_gain_db / 20)
p_hum_w    = v_hum_spk^2 / speaker_z_ohm
hum_spl_1m = sensitivity + 10 * log10(max(1e-20, p_hum_w))
hum_spl_db = hum_spl_1m - 20 * log10(max(1, distance_m))
```

This is an estimate for one speaker in free space. It leaves out the room, a second speaker, the roll-off of a small speaker at 50 or
60 Hz, and the lower sensitivity of the ear there. The 20 and 25 dB SPL limits are unweighted rules of thumb.

## Safety bounds

| Bound | Value |
|---|---|
| AC safety earth | Never lifted |
| Notches | Cut only, never above 0 dB, with Q in [10, 20]. The engine uses -12 dB and Q 12 |
| Positive EQ | `--allow-positive-eq-boost` is always refused |
| Limiter | Last in the chain, in [-12.0, -0.1] dBFS, by default -1.0 |
| Ported subsonic high-pass | At least max(18.0, 0.75 * Fb) Hz, which is also the default |
| Sealed or unknown enclosure | 20 Hz high-pass by default. For a ported box, always give `--enclosure ported --fb` |
| Mains | 50 or 60 Hz |
| Cable length | 0.3 to 30 m. Every other length is refused; 0 or less and more than 100 m as a safety refusal |

Every configuration passes `garage_audio/dsp_linter.py` without a violation or a warning, or it is not given out. The device names in it
are placeholders. See also the [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md).
