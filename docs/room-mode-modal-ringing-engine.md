# Room modes, ringing and where the bass booms or disappears

A garage is a hard box. At some low notes the air in it keeps swinging after the music stops, and the loudness changes
a lot from one spot to another. This tool predicts, from the size of the room and where things stand:

- which notes the room rings at, and for how long;
- whether your seat is on a peak (booming) or a null (the note almost vanishes);
- where to move to, and which gentle cuts a CamillaDSP filter could make.

It only calculates. It does not measure, play, listen or change your system. Start with one of the example rooms:

```
python3 -m garage_audio.room_mode_modal_ringing_engine analyze --preset two-car-standard-concrete
```

Then use your own room. Positions are `X,Y,Z`: distance from the front wall, from the left wall and from the floor.

```
python3 -m garage_audio.room_mode_modal_ringing_engine analyze --units ft --length 20 --width 18 --height 9 \
  --speaker 1.5,4,3.5 --listener 12,8,3.5
```

`--units ft` applies to lengths and positions. Set the air temperature with `--temp-c` or `--temp-f`: a cold garage
and a hot one ring at slightly different notes. Describe each surface with `--front`, `--back`, `--left`, `--right`,
`--floor` and `--ceiling` as `concrete`, `drywall`, `steel-door`, `treated` or `open-bay`.

## The subcommands

Every subcommand accepts `--json`. The exit status is 0 for pass, 1 for warn, and 2 for fail, a refusal or wrong
arguments. `presets` and `thresholds` only list things and exit 0.

| Subcommand | What you get |
| --- | --- |
| `analyze` | Room summary, positions, cuts and findings |
| `modes` | The table of room modes |
| `position` | Pressure at the speaker, subwoofer and seat for each mode |
| `compare` | Two setups side by side (`--against`, or `--alt-speaker`, `--alt-sub`, `--alt-listener`) |
| `dsp-config` | A draft CamillaDSP file with cuts only |
| `presets` | The example rooms and their verdicts |
| `thresholds` | Every limit and threshold the tool uses |

## Reading the results

- **Mode `(n,m,p)`**: how many times the pressure flips along the length, width and height. One direction is *axial*
  (strongest), two is *tangential*, three is *oblique*. The tool goes up to 4th order (`--order`).
- **T60** is the time the note takes to fade by 60 dB (also given as `rt_m_s` in JSON). **-30 dB s** is half of it.
- **Q** says how narrow the ringing is. **Overlap** (M) says how much neighbouring modes blend; below about 1 each
  one is heard on its own.
- **Schroeder** is roughly the frequency above which single modes stop mattering.
- **booming_peak**: speaker and seat both sit where the pressure is high. **cancellation_null**: the seat is on a
  node. **not_excited**: the speaker is on a node, so the mode is hardly played. **uncertain**: see the open bay
  limit below. **partial**: anything in between.
- **A null cannot be equalised.** More power also raises the reflection that cancels it. Move instead: the tool prints
  how far, and the new spot stays inside the room. For an axial mode it moves you to where
  that mode is at half its peak pressure (for the first mode, a third or two thirds of the way along), because the
  quarter points are nulls of the mode an octave up. Run it again after moving, because one move
  can change other modes.
- **Booming advice** says `Cut it` only when the draft filter has a cut for that mode, its own or a close neighbour's
  that it was merged into. Otherwise it says why there is none, and gives only the move. In a 2.1 setup both answers
  are about the output that mainly plays the note: `No subwoofer cut` or `No main speaker cut` does not mean the other
  output has none.
- **warn** means there is something to act on. **fail** means you asked for something unsafe, such as a boost.
  Peaks and nulls raise a warning only for the strongest modes (axial, 1st and 2nd order); the rest are in the table.
  So **pass does not mean the seat has no nulls**: the `OTHER_NULLS` line says how many others it found, up to the
  frequency and `--order` it names.

The example rooms:

```console
$ python3 -m garage_audio.room_mode_modal_ringing_engine presets; echo "exit $?"
two-car-standard-concrete    warn  2.1     Two-car garage, concrete floor, steel door, 2.1 with a sealed sub
one-car-narrow-tunnel        warn  bi-amp  Narrow one-car garage, bi-amped speakers
cube-worst-case-clustering   warn  stereo  Cube-shaped room, every axial mode coincides, stereo
three-car-shop-treated       pass  2.1     Three-car workshop with treated walls and ceiling, 2.1
open-bay-door-garage         warn  stereo  Two-car garage used with the door open, stereo
corner-loaded-sub-boom       warn  2.1     Ported sub in a front corner of a bare garage, 2.1
center-room-null-warn        warn  stereo  Listener in the middle of the floor, on the nodes of the first modes
unsafe-null-boost-fail       fail  stereo  The same seat with a +6 dB boost asked for on its first null: refused
exit 0
```

A room where nothing needs attention (first order only, to keep it short):

```console
$ python3 -m garage_audio.room_mode_modal_ringing_engine analyze --preset three-car-shop-treated --order 1; echo "exit $?"
Room modes and ringing: PASS
  Room               9.00 x 7.00 x 3.20 m, 201.6 m3, 20 C (343.21 m/s)
  Schroeder          87.58 Hz (diffuse T60 0.387 s)
  Proportions        outside the Bolt area, Bonello passes
  Close mode pairs   1 within 5% below 87.58 Hz
  mode           Hz  speaker      sub  listener  class
  (1,0,0)     19.07    +0.98    +0.98     +0.38  partial
  (0,1,0)     24.52    +0.66    +0.96     +0.37  partial
  (1,1,0)     31.06    +0.65    +0.95     +0.14  cancellation_null
  (0,0,1)     53.63    +0.47    +0.96     +0.38  partial
  (1,0,1)     56.92    +0.46    +0.94     +0.14  cancellation_null
  (0,1,1)     58.97    +0.31    +0.92     +0.14  cancellation_null
  (1,1,1)     61.97    +0.30    +0.91     +0.05  cancellation_null
Cuts: none
Findings:
  [info] OTHER_NULLS: Nulls at the seat that raise no warning: 4, the lowest (1,1,0) at 31.06 Hz. Counted up to 87.58 Hz and order 1; only 1st and 2nd order axial modes warn. The position command lists them.
  [info] BOLT_AREA: The room proportions are outside the approximate Bolt area.
Predictions for an idealised rectangular room, not measurements. Nothing was applied and no sound was played. Filters only cut; a null is never boosted.
exit 0
```

The mode table for a narrow garage, first order only:

```console
$ python3 -m garage_audio.room_mode_modal_ringing_engine modes --preset one-car-narrow-tunnel --order 1; echo "exit $?"
Room modes: WARN
  Room               6.70 x 3.20 x 2.60 m, 55.74 m3, 20 C (343.21 m/s)
  Schroeder          233.8 Hz (diffuse T60 0.762 s)
  Proportions        outside the Bolt area, Bonello fails
  Close mode pairs   1 within 5% below 200 Hz
  mode     kind             Hz    T60 s  -30 dB s      Q   overlap
  (1,0,0)  axial         25.61    0.611     0.305    7.1     0.222
  (0,1,0)  axial         53.63    0.528     0.264   12.9     0.565
  (1,1,0)  tangential    59.43    0.451     0.225   12.2     0.752
  (0,0,1)  axial         66.00    0.582     0.291   17.5     0.668
  (1,0,1)  tangential    70.80    0.489     0.245   15.8     0.872
  (0,1,1)  tangential    85.04    0.435     0.217   16.8     1.268
  (1,1,1)  oblique       88.82    0.381     0.190   15.4     1.539
Findings:
  [warn] MODE_NULL: Null at the seat: (0,1,0) at 53.63 Hz. Do not boost; move listener y +0.53 m.
  [info] OTHER_NULLS: Nulls at the seat that raise no warning: 4, the lowest (1,1,0) at 59.43 Hz. Counted up to 200 Hz and order 1; only 1st and 2nd order axial modes warn. The position command lists them.
  [info] BOLT_AREA: The room proportions are outside the approximate Bolt area.
  [info] BONELLO: The mode count per 1/3 octave falls at 31.2 Hz.
Predictions for an idealised rectangular room, not measurements. Nothing was applied and no sound was played. Filters only cut; a null is never boosted.
exit 1
```

A seat in the middle of the floor:

```console
$ python3 -m garage_audio.room_mode_modal_ringing_engine position --preset center-room-null-warn --order 1; echo "exit $?"
Positions: WARN
  Room               6.20 x 4.80 x 2.70 m, 80.35 m3, 20 C (343.21 m/s)
  Schroeder          209.91 Hz (diffuse T60 0.885 s)
  Proportions        outside the Bolt area, Bonello fails
  Close mode pairs   0 within 5% below 200 Hz
  mode           Hz  speaker      sub  listener  class
  (1,0,0)     27.68    +0.98        -     +0.00  cancellation_null
  (0,1,0)     35.75    +0.71        -     +0.00  cancellation_null
  (1,1,0)     45.21    +0.69        -     +0.00  cancellation_null
  (0,0,1)     63.56    +0.29        -     +0.29  partial
  (1,0,1)     69.32    +0.28        -     +0.00  cancellation_null
  (0,1,1)     72.92    +0.20        -     +0.00  cancellation_null
  (1,1,1)     78.00    +0.20        -     +0.00  cancellation_null
Findings:
  [warn] MODE_NULL: Null at the seat: (1,0,0) at 27.68 Hz. Do not boost; move listener x -1.03 m.
  [warn] MODE_NULL: Null at the seat: (0,1,0) at 35.75 Hz. Do not boost; move listener y +0.80 m.
  [info] OTHER_NULLS: Nulls at the seat that raise no warning: 4, the lowest (1,1,0) at 45.21 Hz. Counted up to 200 Hz and order 1; only 1st and 2nd order axial modes warn. The position command lists them.
  [info] BOLT_AREA: The room proportions are outside the approximate Bolt area.
  [info] BONELLO: The mode count per 1/3 octave falls at 31.2 Hz.
Predictions for an idealised rectangular room, not measurements. Nothing was applied and no sound was played. Filters only cut; a null is never boosted.
exit 1
```

Would another subwoofer spot help? (The second column is the proposal and sets the exit status. `--against` takes another
example room as it stands, so your other options apply to the first column only.)

```console
$ python3 -m garage_audio.room_mode_modal_ringing_engine compare --preset corner-loaded-sub-boom --alt-sub 0,2.3,0; echo "exit $?"
Comparison: second is WARN
                        first   second
  verdict                warn     warn
  schroeder_hz         217.95   217.95
  axial_clusters            0        0
  primary_nulls             0        0
  primary_booms             5        4
  cuts                     10        7
Predictions for an idealised rectangular room, not measurements. Nothing was applied and no sound was played. Filters only cut; a null is never boosted.
exit 1
```

Asking for a boost on a null is refused:

```console
$ python3 -m garage_audio.room_mode_modal_ringing_engine dsp-config --preset unsafe-null-boost-fail; echo "exit $?"
refused: A boost of +6 dB at 27.7 Hz is refused: it sits on the null of (1,0,0) at 27.68 Hz, which no power fills; move listener x -1.03 m.
exit 2
```

The fixed numbers:

```console
$ python3 -m garage_audio.room_mode_modal_ringing_engine thresholds; echo "exit $?"
bounds: {"limiter_dbfs": [-12.0, -0.1], "sweep_ceiling_dbfs": [-60.0, -12.0], "identify_ceiling_dbfs": [-60.0, -20.0], "play_cap_min": [1.0, 240.0], "sub_delay_ms": [0.0, 20.0], "tweeter_hpf_hz": [800.0, 8000.0], "crossover_hz": [40.0, 200.0], "port_tuning_hz": [15.0, 80.0], "subsonic_hz": [10.0, 80.0]}
eq_and_shelf_gain_max_db: 0.0
shelf_q_max: 0.7071
ported_subsonic_min_hz: "max(18, 0.7 x port tuning)"
node_pressure_max: 0.2
boom_coupling_min: 0.5
ring_t60_min_s: 0.4
close_modes_share: 0.05
mode_order_max: 4
notch_depth_max_db: 9.0
notches_per_output_max: 8
absorption: {"concrete": 0.02, "drywall": 0.15, "steel-door": 0.2, "treated": 0.5, "open-bay": 1.0}
exit 0
```

## The CamillaDSP draft

```
python3 -m garage_audio.room_mode_modal_ringing_engine dsp-config --preset two-car-standard-concrete
```

Layouts are `stereo`, `2.1` and `bi-amp` (`--layout`). The draft names its devices `hw:CHANGE_ME`. Set them, check
which output is wired to which driver, and check the file with `camilladsp --check` before any sound is played.
Bi-amp outputs 0 and 1 are the woofers and 2 and 3 the tweeters.

### How a cut is chosen and limited

- Only a mode that booms at the seat and rings at least 0.4 s gets a cut. A null never does, nor does a mode within
  1% of a null (nulls are checked up to 4th order, whatever `--order` says). A cut has some width, so it can still
  lower a null that lies further off. Your own `--peq` and shelf cuts go where you put them.
- Depth in dB = 9 x (speaker pressure x seat pressure) x (T60 / 1.2 s), with each factor at most 1. Less than 1 dB is
  not worth a filter.
- The filter Q is `A x Q_mode`, with `A = 10^(gain/40)` (below 1 for a cut). CamillaDSP's peaking filter then has its
  zeros on the ringing mode, so it shortens the ringing and not only the level. Q is kept between 0.5 and 30; at the
  limit of 30 the cut is wider than the mode and cancels it less exactly. The `CUT_Q_LIMITED` line, also written into
  the draft as a comment, names those cuts.
- Cuts within 4% of a deeper one are left out, and there are at most 8 per output.

### Safety bounds

A value outside these is refused. It is never quietly adjusted.

| Setting | Allowed |
| --- | --- |
| Limiter (last step on every output) | -12 to -0.1 dBFS |
| EQ and shelf gain | 0 dB or less |
| Shelf Q | 0.7071 or less |
| Sweep ceiling | -12 dBFS or lower |
| Identify ceiling | -20 dBFS or lower |
| Bi-amp tweeter high-pass | required, 800 Hz or higher |
| Subwoofer delay | 0 to 20 ms, never negative |
| Ported subwoofer subsonic high-pass | at least max(18 Hz, 0.7 x port tuning) |
| Play time cap | 240 minutes or less |

800 Hz is the lowest the tool accepts, not a recommendation: use the figure for your tweeter. The sweep ceiling,
identify ceiling and play cap are written into the draft as comments. CamillaDSP does not enforce them, so keep to
them yourself. The finished draft must also pass the project's DSP linter without a warning, or it is not printed.

## What the model leaves out

These are predictions for an empty, rectangular room with flat, rigid walls. Expect your garage to differ. Measure
before you trust a number.

- Shelving, cars, doors, rafters, a sloped roof or an attached space move and damp the modes.
- The absorption figures are rough, single values for all low frequencies. The ringing times, Q, overlap and the
  depth of the cuts all depend on them.
- **An open bay is not a rigid wall.** It is treated only as a surface that absorbs everything. The frequencies and
  positions of modes along that direction are marked `uncertain` and get no filter.
- One speaker position stands for the speakers. In stereo, the other side can excite modes differently, and the same
  cuts go to both channels.
- Pressure is calculated mode by mode. It does not add up the modes, the direct sound or the speaker's own response,
  so it cannot tell you the final loudness at your seat.
- Only modes up to the order limit and below the Schroeder frequency (held between 80 and 200 Hz) are judged.
