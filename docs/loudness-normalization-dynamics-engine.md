# Loudness normalization and dynamics engine

One playlist, and one song is twice as loud as the next. A brickwalled EDM master sits at -7 LUFS, a vinyl transfer at -18 LUFS. This engine works out
how far to turn each source **down** so that they play equally loud, and what the result means for your ears and for the neighbors. The code is in
`garage_audio/loudness_normalization_dynamics_engine.py` (standard library only).

It opens no device, does not use the network, plays nothing and applies nothing. **It is a calculation from the values you type in, not a
measurement**, and it is no medical or legal advice.

## Quick start

Run it from the root of the checkout. Without `--preset` and `--source` it uses `mixed_spotify_workshop`.

```sh
python3 -m garage_audio.loudness_normalization_dynamics_engine --preset mixed_spotify_workshop; echo "exit $?"
```

```text
Loudness normalization: PASS (workshop_background)
  Target         -23 LUFS, matched at -23 LUFS (inventory)
  Listener       74.04 dBA, 83.54 dBC at 2.5 m
  Exposure       240 min asked, 240 min allowed (NIOSH 100.7 h, play cap 240 min)
  Property line  40.48 dBA, 55.98 dBC at 15 m, door_closed_single_steel; day limit 55 dBA
  Limiter        -1 dBFS
  Source       LUFS   dBTP  trim dB  new LUFS  new dBTP
  modern_pop     -7    0.8      -16       -23     -15.2
  indie_rock    -10   -0.2      -13       -23     -13.2
  jazz_trio     -18   -1.5       -5       -23      -6.5
  podcast       -16     -1       -7       -23        -8
Findings:
  [PASS] TRUE_PEAK_OK: The highest true peak after the trims is -6.5 dBTP.
  [PASS] CONFIG_TRIM: The configuration has the trim of modern_pop (-16 dB) and fits that source; write one for each other source with --config-source.
  [PASS] PROFILE_LEVEL: 74.04 dBA at the listener, the profile allows 80 dBA.
  [PASS] PROFILE_DURATION: 240 min asked, the profile allows 240 min.
  [PASS] HEARING_EXPOSURE: 240 min asked, 240 min allowed at 74.04 dBA.
  [PASS] PROPERTY_LINE: 40.48 dBA and 55.98 dBC at 15 m, the day limit is 55 dBA.
  [PASS] DSP_LINT: The DSP linter says pass: 0 violations, 0 warnings.
Recommendations:
  - Replace the CHANGE_ME devices and check the file with camilladsp --check before you load it.
Read-only: nothing was changed and no sound was played.
exit 0
```

Output is text, `--json` or `--yaml`. Exit status: **0** pass, **1** flagged (level, duration, exposure or ordinance), **2** refused. A refusal prints
one line on standard error.

```sh
python3 -m garage_audio.loudness_normalization_dynamics_engine --list-presets; echo "exit $?"
```

```text
Presets:
  mixed_spotify_workshop           a mixed streaming playlist while working, single steel door closed
  late_night_door_closed_suburban  quiet late session, insulated door closed, bass shelved down for the neighbors
  weekend_party_door_open_check    a daytime party with the door open, to see what the neighbors get
  dynamic_vinyl_and_edm_playlist   quiet vinyl transfers next to brickwalled EDM; everything follows the vinyl
  unsafe_positive_gain_boost       a request for 3 dB of digital boost, which is refused
  unsafe_play_cap_exceeded         a request to play for 300 minutes, which is refused
exit 0
```

## Your own sources

`--source NAME:LUFS:DBTP:LRA:CREST` is repeatable: integrated loudness, true peak in dBTP, loudness range in LU and crest factor in dB. A loudness
meter such as the `ebur128` filter of FFmpeg gives the first three.

`--sensitivity-db` is the dB SPL at 1 m that your system gives for a 0 dBFS RMS signal **at your volume setting**, not the figure from the
loudspeaker's data sheet. To find it, play pink noise of a known low level, read an SPL meter at 1 m and add the number of dB the noise is below 0 dBFS.

| Profile | Target | Highest level | Longest session | Ordinance limit |
|---|---|---|---|---|
| `workshop_background` | -23 LUFS | 80 dBA | 240 min | day |
| `critical_listening` | -18 LUFS | 83 dBA | 120 min | day |
| `weekend_party` | -14 LUFS | 90 dBA | 240 min | day |
| `late_night_quiet` | -27 LUFS | 65 dBA | 120 min | night |

`--target-lufs` replaces the target, `--period day` or `night` the choice of the limit.

## Cut-only normalization and true-peak headroom

Two rules set the highest loudness each source can reach:

- **No boost.** A trim is never above 0 dB, so a source can only get quieter.
- **1 dB of headroom.** The true peak after the trim is at most -1.0 dBTP. The peaks between the samples can be above 0 dBFS even if no sample is, and
  they clip in the converter.

So `reachable = min(LUFS, LUFS - 1 - true peak)`. By default (`--matching inventory`) all sources are cut to the lowest of the profile target and every
reachable loudness: the whole inventory follows its weakest member and stays matched. With `--matching independent` each source gets as near the
target as it can, and the weak ones play quieter. Trims are rounded down to 0.01 dB.

Here the vinyl transfer peaks at 0 dBTP. It needs a cut of 1 dB, ends at -19 LUFS, and everything else follows:

```sh
python3 -m garage_audio.loudness_normalization_dynamics_engine --preset dynamic_vinyl_and_edm_playlist; echo "exit $?"
```

```text
Loudness normalization: PASS (critical_listening)
  Target         -18 LUFS, matched at -19 LUFS (inventory)
  Listener       73.04 dBA, 82.54 dBC at 2.5 m
  Exposure       120 min asked, 240 min allowed (NIOSH 126.8 h, play cap 240 min)
  Property line  32.48 dBA, 48.98 dBC at 15 m, door_closed_insulated; day limit 55 dBA
  Limiter        -1 dBFS
  Source       LUFS   dBTP  trim dB  new LUFS  new dBTP
  vinyl_jazz    -18      0       -1       -19        -1
  edm            -7      1      -12       -19       -11
  vinyl_soul    -16     -2       -3       -19        -5
Findings:
  [PASS] TARGET_NOT_REACHED: vinyl_jazz cannot reach -18 LUFS without a boost or with 1 dB of headroom; every source is cut to -19 LUFS instead.
  [PASS] TRUE_PEAK_OK: The highest true peak after the trims is -1 dBTP.
  [PASS] CONFIG_TRIM: The configuration has the trim of edm (-12 dB) and fits that source; write one for each other source with --config-source.
  [PASS] PROFILE_LEVEL: 73.04 dBA at the listener, the profile allows 83 dBA.
  [PASS] PROFILE_DURATION: 120 min asked, the profile allows 120 min.
  [PASS] HEARING_EXPOSURE: 120 min asked, 240 min allowed at 73.04 dBA.
  [PASS] PROPERTY_LINE: 32.48 dBA and 48.98 dBC at 15 m, the day limit is 55 dBA.
  [PASS] DSP_LINT: The DSP linter says pass: 0 violations, 0 warnings.
Recommendations:
  - Replace the CHANGE_ME devices and check the file with camilladsp --check before you load it.
Read-only: nothing was changed and no sound was played.
exit 0
```

One very quiet source pulls all others down with it. Leave it out, or use `--matching independent`.

## Level at the listener

```text
dBA = LUFS + trim + master gain + sensitivity at 1 m - 20 log10(listening distance)
dBC = dBA + 8 + 0.5 x (10 - crest factor), with the added part held between 4 and 12 dB
```

LUFS stands for the RMS level in dBFS and, because its K-weighting discounts deep bass too, for the A-weighted level. The dBC figure is a rough planning
estimate. The model is a free field: **a hard, closed garage is often several dB louder**, so check with a meter. EQ, shelves and the limiter only
lower the level and are not counted. `loud_passage_dba` in the JSON adds half of the loudness range.

## Hearing exposure

The NIOSH recommended limit is 85 dBA for 8 hours, halved for every 3 dB: `hours = 8 / 2^((dBA - 85) / 3)`. Garage Audio also never plays longer than 240
minutes, so the allowed time is the shorter of the two.

| Level | NIOSH | Allowed here |
|---|---|---|
| 85 dBA | 8 h | 240 min |
| 88 dBA | 4 h | 240 min |
| 91 dBA | 2 h | 120 min |
| 94 dBA | 1 h | 60 min |

The loudest source counts for the whole session. A session that is too long for its level is flagged. Power tools and other noise of the day add
to the dose and are not in it; see [the ambient noise floor engine](ambient-noise-floor-engine.md).

## The neighbors: door open or closed

The level at the property line is the level at 1 m, less `20 log10(distance)`, less the loss of the garage. Both distances are from the
loudspeakers.

| Door state | Loss dBA | Loss dBC |
|---|---|---|
| `door_closed_insulated` | 25 dB | 18 dB |
| `door_closed_single_steel` | 18 dB | 12 dB |
| `door_open` | 3 dB | 2 dB |

These are typical values, not those of your garage. Bass leaks more than the rest, so a neighbor hears the kick drum first: watch the dBC figure too, even
though only dBA is compared with the limit. The limits are 55 dBA by day and 45 dBA by night unless you state yours with `--daytime-limit-dba` and
`--nighttime-limit-dba`. Look them up in your town's ordinance.

```sh
python3 -m garage_audio.loudness_normalization_dynamics_engine --preset weekend_party_door_open_check; echo "exit $?"
```

```text
Loudness normalization: WARN (weekend_party)
  Target         -14 LUFS, matched at -14 LUFS (inventory)
  Listener       84.46 dBA, 93.96 dBC at 3 m
  Exposure       240 min asked, 240 min allowed (NIOSH 9.063 h, play cap 240 min)
  Property line  69.42 dBA, 79.92 dBC at 12 m, door_open; day limit 55 dBA
  Limiter        -1 dBFS
  Source         LUFS   dBTP  trim dB  new LUFS  new dBTP
  edm              -7    0.5       -7       -14      -6.5
  hip_hop        -8.5    0.2     -5.5       -14      -5.3
  classic_rock    -13     -1       -1       -14        -2
Findings:
  [PASS] TRUE_PEAK_OK: The highest true peak after the trims is -2 dBTP.
  [PASS] CONFIG_TRIM: The configuration has the trim of edm (-7 dB) and fits that source; write one for each other source with --config-source.
  [PASS] PROFILE_LEVEL: 84.46 dBA at the listener, the profile allows 90 dBA.
  [PASS] PROFILE_DURATION: 240 min asked, the profile allows 240 min.
  [PASS] HEARING_EXPOSURE: 240 min asked, 240 min allowed at 84.46 dBA.
  [WARN] PROPERTY_LINE: 69.42 dBA and 79.92 dBC at 12 m, the day limit is 55 dBA.
  [PASS] DSP_LINT: The DSP linter says pass: 0 violations, 0 warnings.
Recommendations:
  - Close the door or turn down.
  - Replace the CHANGE_ME devices and check the file with camilladsp --check before you load it.
Read-only: nothing was changed and no sound was played.
exit 1
```

The same party with the insulated door closed passes:

```sh
python3 -m garage_audio.loudness_normalization_dynamics_engine --preset weekend_party_door_open_check --door-state door_closed_insulated; echo "exit $?"
```

```text
Loudness normalization: PASS (weekend_party)
  Target         -14 LUFS, matched at -14 LUFS (inventory)
  Listener       84.46 dBA, 93.96 dBC at 3 m
  Exposure       240 min asked, 240 min allowed (NIOSH 9.063 h, play cap 240 min)
  Property line  47.42 dBA, 63.92 dBC at 12 m, door_closed_insulated; day limit 55 dBA
  Limiter        -1 dBFS
  Source         LUFS   dBTP  trim dB  new LUFS  new dBTP
  edm              -7    0.5       -7       -14      -6.5
  hip_hop        -8.5    0.2     -5.5       -14      -5.3
  classic_rock    -13     -1       -1       -14        -2
Findings:
  [PASS] TRUE_PEAK_OK: The highest true peak after the trims is -2 dBTP.
  [PASS] CONFIG_TRIM: The configuration has the trim of edm (-7 dB) and fits that source; write one for each other source with --config-source.
  [PASS] PROFILE_LEVEL: 84.46 dBA at the listener, the profile allows 90 dBA.
  [PASS] PROFILE_DURATION: 240 min asked, the profile allows 240 min.
  [PASS] HEARING_EXPOSURE: 240 min asked, 240 min allowed at 84.46 dBA.
  [PASS] PROPERTY_LINE: 47.42 dBA and 63.92 dBC at 12 m, the day limit is 55 dBA.
  [PASS] DSP_LINT: The DSP linter says pass: 0 violations, 0 warnings.
Recommendations:
  - Replace the CHANGE_ME devices and check the file with camilladsp --check before you load it.
Read-only: nothing was changed and no sound was played.
exit 0
```

## The CamillaDSP configuration

`--yaml` prints a configuration, with the findings as comments, that can be saved as it is. `--layout biamp` adds a crossover, whose tweeter
high-pass is at 800 Hz or above. `--shelf` and `--eq` add cuts.

```sh
python3 -m garage_audio.loudness_normalization_dynamics_engine --preset late_night_door_closed_suburban --yaml; echo "exit $?"
```

```text
# Cut-only CamillaDSP, stereo, trimmed for modern_pop: PASS
# Findings:
#   [PASS] TRUE_PEAK_OK: The highest true peak after the trims is -10.5 dBTP.
#   [PASS] CONFIG_TRIM: The configuration has the trim of modern_pop (-20 dB) and fits that source; write one for each other source with --config-source.
#   [PASS] PROFILE_LEVEL: 60.04 dBA at the listener, the profile allows 65 dBA.
#   [PASS] PROFILE_DURATION: 120 min asked, the profile allows 120 min.
#   [PASS] HEARING_EXPOSURE: 120 min asked, 240 min allowed at 60.04 dBA.
#   [PASS] PROPERTY_LINE: 21.42 dBA and 37.92 dBC at 12 m, the night limit is 45 dBA.
#   [PASS] DSP_LINT: The DSP linter says pass: 0 violations, 0 warnings.
# Recommendations:
#   - Replace the CHANGE_ME devices and check the file with camilladsp --check before you load it.
# Read-only: nothing was changed and no sound was played.
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: "Alsa"
    format: "S32_LE"
    channels: 2
    device: "hw:CHANGE_ME_CAPTURE"
  playback:
    type: "Alsa"
    format: "S32_LE"
    channels: 2
    device: "hw:CHANGE_ME_PLAYBACK"
filters:
  loudness_trim:
    type: "Gain"
    parameters:
      gain: -20.0
      scale: "dB"
      inverted: false
      mute: false
  master_gain:
    type: "Gain"
    parameters:
      gain: 0.0
      scale: "dB"
      inverted: false
      mute: false
  shelf_1:
    type: "Biquad"
    parameters:
      type: "Lowshelf"
      freq: 80.0
      q: 0.707
      gain: -4.0
  limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - {"type": "Filter", "channels": [0, 1], "names": ["loudness_trim", "master_gain", "shelf_1", "limiter"]}
exit 0
```

A configuration has **one** trim, because one stream plays at a time. By default it is the deepest one, which keeps the headroom of every source but
plays the others too quietly. For each source that you want matched, write its own file with `--config-source NAME`, and load it only for that source.

Replace the `CHANGE_ME` devices and check the file with `camilladsp --check` before you load it. The limiter works on samples, so it does not replace
the true-peak headroom of the trims.

## Safety bounds

Values outside these are refused with exit status 2, and every configuration is checked against them and by the DSP linter before it is printed.

| What | Bound |
|---|---|
| Trims, master gain, EQ and shelves | cuts only, 0 dB or less |
| True peak after the trim | at most -1.0 dBTP |
| Shelf Q | at most 0.7071 |
| Limiter | -12 to -0.1 dBFS, last on every output |
| Tweeter high-pass (biamp) | at least 800 Hz |
| Session | at most 240 min |
| Integrated loudness | -70 to 0 LUFS, and not above the true peak |
| Distances | above 0 (at least 0.25 m), property line not closer than the listener |

```sh
python3 -m garage_audio.loudness_normalization_dynamics_engine --preset unsafe_positive_gain_boost; echo "exit $?"
```

```text
error: positive_gain: master_gain_db: a boost is refused, only cuts (0 dB or less) are allowed
exit 2
```

```sh
python3 -m garage_audio.loudness_normalization_dynamics_engine --preset unsafe_play_cap_exceeded; echo "exit $?"
```

```text
error: play_cap_exceeded: play_minutes: the play cap is 240 min
exit 2
```

```sh
python3 -m garage_audio.loudness_normalization_dynamics_engine --limiter-dbfs 0; echo "exit $?"
```

```text
error: limiter_out_of_bounds: limiter_dbfs: must be a finite number from -12 to -0.1
exit 2
```
