# Outdoor patio, driveway and 70V distributed audio setup guide

How to bring the music from the garage to a patio, a driveway or a backyard deck: which kind of speaker line to use, how to protect it
from bass, water and sun, how loud it gets, and how far away the neighbors still hear it. A small script checks a whole plan at once.

> **Status:** the numbers on this page are calculated from example values. **Nothing here was measured on a real patio or a real
> 70 V line.** The script judges only the values that you type in. It is no electrical approval and no permit to be loud.

| You want to | Go to |
|---|---|
| Know what can hurt somebody | [Safety first](#safety-first) |
| Choose between 8 ohm and 70 V / 100 V | [8 ohm or 70 V](#8-ohm-or-70-v) |
| Choose taps and an amplifier | [Taps and the 20 % reserve](#taps-and-the-20--reserve) |
| Know why the line needs a high-pass | [The mandatory high-pass](#the-mandatory-high-pass) |
| Choose an IP rating and route the cable | [Weatherproofing](#weatherproofing) |
| Know how loud it gets, and for whom | [Coverage and neighbors](#coverage-and-neighbors) |
| Check your own plan | [Run the planner](#run-the-planner) |
| Get started | [Checklist](#checklist) |

Files: [`plan_patio_zone.py`](../../examples/outdoor-zone/plan_patio_zone.py), standard library only, and
[its tests](../../examples/outdoor-zone/test_patio_zone.py). The script only prints a report: it plays, writes and applies nothing. All
limits and formulas are those of the [outdoor zone advisor](../outdoor-zone-advisor.md).

## Safety first

- **A 70 V or 100 V line can give a shock.** It is not the harmless low voltage of a normal speaker cable. Switch the amplifier off and
  **unplug it before you touch the wiring**, and cover every terminal.
- **Outdoors, use only mains outlets with GFCI (RCD) protection** and a weatherproof cover. If it trips, find out why; never bypass it.
  The GFCI watches the mains side. Do not count on it to protect you from the speaker line behind the amplifier.
- **Secure every speaker overhead with a safety cable** on its own structural anchor. See the
  [mounting advisor](../mounting-advisor.md#safety-rules).
- **Follow the local electrical code**, for the speaker line too, and leave fixed mains wiring to a licensed electrician. Never run the
  speaker line in one conduit or box with mains wiring.
- **Check the local noise rules** and quiet hours before you play.
- **Protect your ears.** It is louder close to the speakers than at the far edge. From 85 dBA, long exposure can harm hearing.

## 8 ohm or 70 V

**A cable is a resistor in series with the speakers.** The two share the power in proportion to their resistance. What counts is
therefore not the resistance of the cable alone, but its size compared with the load.

- **8 ohm run.** The load is small, so a long, thin cable is a large part of the whole. It turns amplifier power into heat, and the
  speakers get quieter.
- **70.7 V or 100 V line** ("constant voltage"). Each speaker has a step-down transformer, and the line carries the same power at a higher
  voltage and a lower current. The loss in a cable is current² x resistance, so a small current loses little.

60 W into 8 ohm needs 21.9 V and 2.74 A. The same 60 W needs only 0.85 A at 70.7 V, and 0.60 A at 100 V. "70.7 V" is the voltage at the
full rated output of the amplifier; music at a normal level stays below it.

### A worked comparison

An example load of 60 W, once as one 8 ohm load and once as four taps of 15 W, with everything at the far end of the cable. The
resistances come from the table of the advisor, for copper at 20 °C:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from math import log10
from garage_audio.outdoor_zone_advisor import COPPER_OHM_PER_KM

watts = 60
loads = {'8 ohm': 8, '70.7 V': 70.7 ** 2 / watts, '100 V': 100 ** 2 / watts}
print('length  AWG  loop ohm  load      load ohm  lost in cable  loss_db  level_drop_db')
for length, awg in ((10, 14), (80, 14), (80, 18)):
    loop = 2 * length * COPPER_OHM_PER_KM[awg] / 1000      # there and back
    for name, load in loads.items():
        ratio = (load + loop) / load
        print(f'{length:>4} m  {awg:>3}  {loop:>8.2f}  {name:<8}{load:>10.1f}  {100 * loop / (load + loop):>11.1f} %'
              f'  {10 * log10(ratio):>7.2f}  {20 * log10(ratio):>13.2f}')
PY
```

```text
length  AWG  loop ohm  load      load ohm  lost in cable  loss_db  level_drop_db
  10 m   14      0.17  8 ohm          8.0          2.0 %     0.09           0.18
  10 m   14      0.17  70.7 V        83.3          0.2 %     0.01           0.02
  10 m   14      0.17  100 V        166.7          0.1 %     0.00           0.01
  80 m   14      1.33  8 ohm          8.0         14.2 %     0.67           1.33
  80 m   14      1.33  70.7 V        83.3          1.6 %     0.07           0.14
  80 m   14      1.33  100 V        166.7          0.8 %     0.03           0.07
  80 m   18      3.35  8 ohm          8.0         29.5 %     1.52           3.04
  80 m   18      3.35  70.7 V        83.3          3.9 %     0.17           0.34
  80 m   18      3.35  100 V        166.7          2.0 %     0.09           0.17
```

- **At 10 m, 8 ohm is fine.** Ordinary speaker cable does the job.
- **At 80 m the same cable takes 14 % of the power** at 8 ohm, and thin 18 AWG takes 30 % and makes the speakers 3 dB quieter. On the
  70.7 V line it is 1.6 % and 3.9 %.
- **100 V loses about half as much as 70.7 V**, for the same wattages at the speakers.

### `loss_db` is not `level_drop_db`

| Field | Meaning | Judged |
|---|---|---|
| `loss_db` | The part of the amplifier power that heats the cable | Above 1 dB warns, above 2.5 dB fails |
| `level_drop_db` | How much quieter the speakers get than with a perfect cable | No, only reported |

**`level_drop_db` is always twice as many dB**, because the cable resistance also lowers the power that the line draws. A line that just
passes with a loss of 1 dB plays 2 dB quieter, and one at the maximum of 2.5 dB plays 5 dB quieter.

The planner checks the cable of a 70 V / 100 V line only. For an 8 ohm run use the [cabling advisor](../cabling-advisor.md). **Its "loss" is
the level drop of this page**, and its limits are stricter: it warns above 0.5 dB or 5 % of the
speaker impedance, and answers `do_not_use_as_is` above 1 dB.

### Which one for you

| Your zone | Usual choice |
|---|---|
| One or two speakers, a short run | 8 ohm. Simple, more bass, no transformers |
| Many speakers, or a long run | 70 V or 100 V. All speakers share one pair, each with its own tap |
| Real bass outdoors | 8 ohm for the bass, on its own amplifier channel. The transformers do not want it |

Three things to know before you mix them up:

- **The amplifier needs a 70 V or 100 V output**, or a step-up transformer made for it.
- **Never connect a plain 8 ohm speaker to a 70 V line.** Without a transformer it would try to draw 625 W (70.7² / 8). Many outdoor speakers
  have a switch for both: check its position before you connect.
- **Do not put many 8 ohm speakers in parallel on one channel.** Four of them make 2 ohm, too little for many amplifiers, and the cable
  loses even more. See [amplifier matching](../amp-matching.md).

## Taps and the 20 % reserve

The tap on the transformer sets how many watts a speaker takes from the line. On one line the taps simply add up: four taps of 15 W are
60 W. All speakers are wired in parallel, with the same polarity.

**Leave 20 % of the amplifier unused.** That is the common rule in professional audio, and the advisor implements it like this:

```text
amp_utilization_pct   = 100 * sum of the taps / amp_rated_watts
recommended_amp_watts = sum of the taps / 0.8
```

| Utilization | Verdict | With an 80 W amplifier |
|---|---|---|
| Up to 80 % | Pass | Up to 64 W of taps |
| Above 80 %, up to 100 % | Warn | Above 64 W, up to 80 W |
| Above 100 % | Fail: overloaded | Above 80 W |

- Use the rating of the amplifier channel **at your line voltage**, not its 8 ohm figure.
- **A tap that is marked for 70 V takes twice the power on 100 V.** Four "15 W" taps for 70 V load a 100 V line with 120 W, not 60 W. Read
  the label for your voltage. `--tap-watts` always means the watts at the voltage you state.
- Half the tap is 3 dB quieter. So use a small tap for the speaker beside the table and a larger one for the far corner.

## The mandatory high-pass

**Bass saturates the transformers.** The core of a transformer can carry only so much magnetic flux. At the same voltage the flux rises as
the frequency falls: a tone of 30 Hz needs twice the flux of one of 60 Hz. Small speaker transformers have small cores.

**A saturated core is nearly a short circuit.** Its inductance collapses, and that inductance is what kept the current small. What
remains is little more than the resistance of the wire. The current shoots up, the sound distorts, and the amplifier is overloaded: it can
trip or be damaged. All transformers of the line can do this on the same bass note.

A lower tap or a larger amplifier does not replace the filter. The cure is to keep deep bass off the line:

| High-pass | Verdict |
|---|---|
| None, or below 40 Hz | Fail |
| From 40 to below 50 Hz | Warn |
| 50 to 70 Hz | Pass, recommended |
| Above 70 Hz | Pass. Safe for the transformers, but the sound gets thinner |

- Set it in the amplifier or in the DSP **before** the amplifier of this line. A filter behind the transformer, in the speaker, does not help.
- Give the line its own filtered channel. Do not let a scene or another source go around it.
- **The advisor does not know the slope.** A gentle filter lets more bass through than a steep one at the same frequency, so prefer a
  steep one. If the data sheet of the transformer asks for a higher frequency, use that.
- The script checks the number that you type. It neither sets the filter nor sees if it is on.

## Weatherproofing

### Choose the IP rating

The first digit stands for dust and the second for water. **They are compared one by one**: a high water digit does not make up for a low
dust digit.

| Place | `--exposure-tier` | Smallest rating | Missing drip loop |
|---|---|---|---|
| Under a roof or an eave | `covered_eave` | IP44 | Warns |
| In the open, partly sheltered | `open_patio` | IP55 | Warns |
| Fully in the rain and the sun | `full_rain_sun` | IP65 | **Fails** |
| Near the sea | `coastal_salt` | IP66 | **Fails** |

- **A water digit of 7 or more is a test under water, or with steam for 9. It does not include the one with water jets** (5 and 6). Look for
  a double rating such as IP66/IP67 if rain or a hose hits the speaker. The script lets IP67 pass, and adds this advice outside of
  `covered_eave`.
- **`coastal_salt` always warns**, with any rating: the IP test says nothing about corrosion.
- An IP rating holds for a new product with its covers closed. An open cable gland makes it worthless.

### Make a drip loop

Water runs along a cable to its lowest point. If that point is a terminal or a hole in the wall, the water goes in. **Let the cable hang
lower than both**, so that the lowest point is in free air and the water drips off there:

```text
      wall
       |
 hole  o--.              .--[ speaker ]
       |   \            /
       |    \          /
       |     `--------'
       |         |
       |         drips off here, below the hole and the terminals
```

- Make one at the speaker, one where the cable enters the wall, and one at an outdoor junction box.
- Seal the hole as well, and let it slope down to the outside.
- Let cables enter a box from below, not from the top.

### Weather checklist

- [ ] Both IP digits are at least those of the place.
- [ ] Every cable has a drip loop, and the holes are sealed.
- [ ] **Sun:** the jacket and the enclosure are UV-rated, or the cable is in conduit. Direct sun always warns, as a reminder, because the
      script has no input for the UV rating.
- [ ] **Temperature:** below -20 °C or above 50 °C warns. Check what the speaker and the cable are rated for, do not bend cold cable, and
      start quietly in the cold.
- [ ] **Underground:** the wire is rated for direct burial, or it is wire for wet locations in a conduit. The local code sets the depth. Have
      the buried utilities marked before you dig.
- [ ] **Coast:** marine-grade (316) stainless steel hardware and sealed or gel-filled connectors. Rinse the salt off.
- [ ] Joints are in a weatherproof box, with covered terminals.
- [ ] The amplifier stays inside, dry and ventilated.
- [ ] Mounts, safety cables and seals are inspected every year. See
      [seasonal maintenance and care](seasonal-maintenance-and-care.md#humid-and-coastal-garages).

## Coverage and neighbors

**Outdoors there is no room that helps.** Inside, walls and ceiling send the sound back and keep the level up. In the open (the "free field")
it just spreads out, and **each doubling of the distance costs about 6 dB**. The bass that a room adds is missing too.

The advisor puts the speakers at the front edge of the area, and `area_depth_m` runs away from them. It answers four questions:

| Question | Field | Verdict |
|---|---|---|
| Is it even enough from front to back? | `dropoff_db` | Above 8 dB warns |
| Does the far edge get the target level? | `headroom_db` | Below 0 dB fails |
| Is the music above the noise? | `ambient_noise` (a check) | A target less than 10 dB above the noise warns |
| How far does it carry? | `d_quiet_m` | Never judged. **Read it yourself** |

**Front-to-back drop.** The near listener is close to the speaker and the far one is not. Above 8 dB it is too loud in front or too quiet
at the back. More power does not change this. Use two rows of speakers at a lower level, or mount them higher, which makes the two
distances more alike.

**Headroom at the far edge.** This is what is left of one speaker at full power after the target and the peaks of the music (12 dB above the
average in the presets). Each speaker has to reach the target alone; what the others add is left out. On a 70 V line, full power is
the tap. Each doubling of the tap adds 3 dB, and loads the amplifier twice as much.

**Many small speakers are better than one large one.** Close to the listeners they can play quietly, so less sound leaves the garden.

### How far the neighbors hear it

`d_quiet_m` is the distance at which all speakers together have dropped to `--neighbor-limit-dba`. In the driveway example it is
109 m, for an area that is 5 m deep. **The `PASS` of the coverage says nothing about the neighbors.**

If you play only as loud as the target, divide it by `10^(headroom_db / 20)`: 76 m in the example. For a property line at 15 m, take
the distance loss from `source_avg_spl_1m_db` in the JSON report:

```text
all speakers at 1 m, full power    95.8 dB
distance loss to 15 m           -  23.5 dB      20 * log10(15)
at the property line            =  72.3 dB      17.3 dB above a limit of 55 dBA
```

So this example at full power is far above a limit of 55 dBA at 15 m. Even the 72 dB target, 3.1 dB below full power, does not
fit. It needs fewer dB, speakers closer to the people, or speakers aimed away from the property line.

What the estimate leaves out:

- **It is for full power**, and takes all speakers as one source at one point. Close to a wide row that does not hold.
- **No walls, fences, ground, air or wind.** A fence can take some away; a house wall behind the speaker or beside the neighbor can add
  several dB.
- **It compares dB with dBA.** That overstates bass, which A-weighting discounts. But bass can still annoy where a dBA meter shows little.

For the limits by day and night, the bass limit in dBC and how to measure at the line, see
[neighbor noise and the open garage door](neighbor-noise-and-open-door.md#the-property-line-budget). Its calculator is made for sound that
leaves through the garage door, not for speakers on the patio; the limits and the way to measure apply to both.

## Run the planner

You need Python 3.13 or newer and a checkout. Run every command from its root. The presets are made-up examples. Start from the one that
is most like your zone, and replace its values with options.

```sh
python3 examples/outdoor-zone/plan_patio_zone.py --list-presets
```

```text
covered-eave-patio     Two low-impedance 8 ohm speakers under the eave of a small patio, no 70 V line
driveway-70v-4speaker  Four speakers with 15 W taps along a driveway, on a long 70.7 V line
coastal-exposed-deck   Four speakers with 20 W taps on a deck near the sea, on a 100 V line
```

| Exit status | Meaning |
|---|---|
| 0 | The plan passes **or only warns**. Read the warnings |
| 1 | The plan fails. Do not build it like this |
| 2 | An option cannot be used. One line says why, and there is no report |

In the output below, `...` stands for lines that are left out here, blank ones included. All other lines are unchanged, and the last one is the exit status
from `echo $?`.

### A driveway on a 70 V line

Four speakers with 15 W taps on 80 m of 14 AWG. This is the full report:

```sh
python3 examples/outdoor-zone/plan_patio_zone.py --preset driveway-70v-4speaker
echo $?
```

```text
Outdoor zone plan. Read-only: nothing is played, written or applied.
Preset: driveway-70v-4speaker - Four speakers with 15 W taps along a driveway, on a long 70.7 V line

== Coverage (free field): PASS ==
  Inputs: area_depth_m 5; area_width_m 12; mount_height_m 3.5; ear_height_m 1.5; speaker_sensitivity_db_1w_1m 90; target_spl_db 72; crest_factor_db 12; ambient_noise_dba 50; neighbor_limit_dba 55; speaker_count 4; speaker_max_watts 15
  Nearest listener                             2.236 m  (d_near_m)
  Far edge                                     5.385 m  (d_far_m)
  Front-to-back drop                          7.634 dB  (dropoff_db)
  Highest average level at the far edge      75.137 dB  (max_avg_spl_db)
  Headroom at the far edge                    3.137 dB  (headroom_db)
  Required power per speaker                   7.284 W  (required_watts_per_speaker)
  Neighbor limit reached at (full power)     109.415 m  (d_quiet_m)
  Checks:
  [PASS] front_to_back: The level drops by 7.64 dB from the front to the back of the area.
  [PASS] target_level: One speaker reaches an average of 75.13 dB at the far edge, and 3.13 dB of headroom above the target peak is left.
  [PASS] ambient_noise: The target is 22.00 dB above the ambient noise.

== Distributed line (70.7 V / 100 V): PASS ==
  Inputs: line_voltage 70.7; tap_watts_list 15, 15, 15, 15; amp_rated_watts 80; cable_length_m 80; wire_awg 14; hpf_hz 60
  Sum of the taps                             60.000 W  (total_tap_watts)
  Amplifier utilization                       75.000 %  (amp_utilization_pct)
  Smallest amplifier with 20 % reserve        75.000 W  (recommended_amp_watts)
  Line impedance                            83.308 ohm  (line_impedance_ohm)
  Cable loop resistance                      1.326 ohm  (loop_resistance_ohm)
  Power loss in the cable                     0.069 dB  (loss_db)
  Level drop at the speakers                  0.137 dB  (level_drop_db)
  Checks:
  [PASS] amp_load: The taps add up to 60 W, 75.00 % of the 80 W amplifier.
  [PASS] cable_loss: The cable loses 0.07 dB.
  [PASS] high_pass: The high-pass at 60.00 Hz keeps bass out of the transformers.

== Weatherproofing: WARN ==
  Inputs: ip_rating IP65; exposure_tier full_rain_sun; min_ambient_c -15; max_ambient_c 45; uv_direct_sun yes; has_drip_loop yes; direct_burial_wire yes
  Smallest IP rating for this place               IP65  (required_ip)
  Checks:
  [PASS] dust_rating: The dust digit 6 of the IP rating is enough for full_rain_sun, which needs 6.
  [PASS] water_rating: The water digit 5 of the IP rating is enough for full_rain_sun, which needs 5.
  [PASS] corrosion: No salt air is stated.
  [PASS] drip_loop: The cable has a drip loop.
  [WARN] uv_exposure: Direct sun makes jackets and enclosures without a UV rating brittle.
  [PASS] temperature: -15 to 45 C is within the usual range.
  [PASS] underground_wire: The wire is rated for direct burial.

== Issues ==
  [WARN] weatherproofing.uv_exposure: Direct sun makes jackets and enclosures without a UV rating brittle.

== Recommendations ==
  - Use cable with a UV-rated (sunlight-resistant) jacket and an enclosure that is UV-rated, or run the cable in conduit.
  - At full power the sound drops to 55 dBA only about 109.42 m away, by estimate. If a neighbour is closer, limit the level, aim the speakers away from the property line, and measure there.

== Safety ==
  Read-only: nothing was changed. This judges stated values and is no measurement. A 70 V or 100 V line can give a shock: switch the amplifier off and unplug it before you touch the wiring, and follow the local electrical code. Use a mains outlet with a ground-fault breaker outdoors, secure a speaker overhead with a safety cable, and check the local noise rules before you play.

Overall: WARN (structure PASS, coverage PASS, distributed_line PASS, weatherproofing WARN)
0
```

It is a `WARN` only because of the sun. The numbers in the messages are cut to two decimals and never rounded to the better side, so 7.634 dB
reads as 7.64 dB there.

### A patio under the eave

Two 8 ohm speakers on a short run:

```sh
python3 examples/outdoor-zone/plan_patio_zone.py --preset covered-eave-patio
echo $?
```

```text
Outdoor zone plan. Read-only: nothing is played, written or applied.
Preset: covered-eave-patio - Two low-impedance 8 ohm speakers under the eave of a small patio, no 70 V line
...
== Coverage (free field): PASS ==
...
  Front-to-back drop                          7.830 dB  (dropoff_db)
  Highest average level at the far edge      81.238 dB  (max_avg_spl_db)
  Headroom at the far edge                    6.238 dB  (headroom_db)
...
  Neighbor limit reached at (full power)     122.911 m  (d_quiet_m)
...
== Distributed line (70.7 V / 100 V): SKIPPED ==
  [SKIPPED] distributed_line: Low-impedance 8 ohm run: there is no distributed line, so taps, line loss and transformer high-pass are not checked. The speaker cable and the load on the amplifier are NOT checked here; see garage_audio.cabling_advisor.
...
== Weatherproofing: PASS ==
...
  Smallest IP rating for this place               IP44  (required_ip)
...
== Issues ==
  none
...
== Recommendations ==
...
Overall: PASS (structure PASS, coverage PASS, distributed_line SKIPPED, weatherproofing PASS)
0
```

**`SKIPPED` is not a pass.** The line section does not apply, so nobody has checked the speaker cable and the load on the amplifier.
With `--skip-distributed-line` you get the same for the other presets; add `--speaker-max-watts` then, or the power stays that of the tap.

### A deck by the sea

Four 20 W taps on a 100 V line, with IP66 speakers:

```sh
python3 examples/outdoor-zone/plan_patio_zone.py --preset coastal-exposed-deck
echo $?
```

```text
Outdoor zone plan. Read-only: nothing is played, written or applied.
Preset: coastal-exposed-deck - Four speakers with 20 W taps on a deck near the sea, on a 100 V line
...
== Coverage (free field): PASS ==
...
  Front-to-back drop                          6.568 dB  (dropoff_db)
  Highest average level at the far edge      77.168 dB  (max_avg_spl_db)
  Headroom at the far edge                    5.168 dB  (headroom_db)
...
  Neighbor limit reached at (full power)     112.602 m  (d_quiet_m)
...
== Distributed line (70.7 V / 100 V): PASS ==
...
  Amplifier utilization                       66.667 %  (amp_utilization_pct)
...
  Line impedance                           125.000 ohm  (line_impedance_ohm)
  Cable loop resistance                      0.417 ohm  (loop_resistance_ohm)
  Power loss in the cable                     0.014 dB  (loss_db)
  Level drop at the speakers                  0.029 dB  (level_drop_db)
...
== Weatherproofing: WARN ==
...
  Smallest IP rating for this place               IP66  (required_ip)
...
  [WARN] corrosion: Salt air corrodes brackets, screws and terminals, whatever the IP rating is.
...
  [WARN] uv_exposure: Direct sun makes jackets and enclosures without a UV rating brittle.
...
== Issues ==
  [WARN] weatherproofing.corrosion: Salt air corrodes brackets, screws and terminals, whatever the IP rating is.
  [WARN] weatherproofing.uv_exposure: Direct sun makes jackets and enclosures without a UV rating brittle.
...
== Recommendations ==
  - Use marine-grade (316) stainless steel hardware and sealed or gel-filled connectors, rinse the salt off, and inspect the mounts every year.
  - Use cable with a UV-rated (sunlight-resistant) jacket and an enclosure that is UV-rated, or run the cable in conduit.
...
Overall: WARN (structure PASS, coverage PASS, distributed_line PASS, weatherproofing WARN)
0
```

The salt warning stays, whatever you enter. It is a task for your calendar.

### No high-pass: fails

```sh
python3 examples/outdoor-zone/plan_patio_zone.py --preset driveway-70v-4speaker --no-hpf
echo $?
```

```text
Outdoor zone plan. Read-only: nothing is played, written or applied.
Preset: driveway-70v-4speaker - Four speakers with 15 W taps along a driveway, on a long 70.7 V line
Changed by options: no_hpf
...
== Distributed line (70.7 V / 100 V): FAIL ==
...
  [PASS] amp_load: The taps add up to 60 W, 75.00 % of the 80 W amplifier.
  [PASS] cable_loss: The cable loses 0.07 dB.
  [FAIL] high_pass: No high-pass is stated. Bass saturates the step-down transformers of the speakers, which can trip the amplifier.
...
== Issues ==
  [FAIL] distributed_line.high_pass: No high-pass is stated. Bass saturates the step-down transformers of the speakers, which can trip the amplifier.
  [WARN] weatherproofing.uv_exposure: Direct sun makes jackets and enclosures without a UV rating brittle.
...
== Recommendations ==
  - Set a high-pass of 50 to 70 Hz in the amplifier or the DSP before this line, so that bass does not saturate the transformers.
...
Overall: FAIL (structure PASS, coverage PASS, distributed_line FAIL, weatherproofing WARN)
1
```

### Too many watts for the amplifier: fails

The same 80 W amplifier with 30 W taps. The speakers would be 3 dB louder, but the load is 150 %:

```sh
python3 examples/outdoor-zone/plan_patio_zone.py --preset driveway-70v-4speaker --tap-watts 30,30,30,30
echo $?
```

```text
Outdoor zone plan. Read-only: nothing is played, written or applied.
Preset: driveway-70v-4speaker - Four speakers with 15 W taps along a driveway, on a long 70.7 V line
Changed by options: tap_watts
...
== Distributed line (70.7 V / 100 V): FAIL ==
...
  Sum of the taps                            120.000 W  (total_tap_watts)
  Amplifier utilization                      150.000 %  (amp_utilization_pct)
  Smallest amplifier with 20 % reserve       150.000 W  (recommended_amp_watts)
...
  [FAIL] amp_load: The taps add up to 120 W, 150.00 % of the 80 W amplifier: the amplifier is overloaded.
  [PASS] cable_loss: The cable loses 0.14 dB.
  [PASS] high_pass: The high-pass at 60.00 Hz keeps bass out of the transformers.
...
== Issues ==
  [FAIL] distributed_line.amp_load: The taps add up to 120 W, 150.00 % of the 80 W amplifier: the amplifier is overloaded.
  [WARN] weatherproofing.uv_exposure: Direct sun makes jackets and enclosures without a UV rating brittle.
...
== Recommendations ==
  - Use an amplifier of at least 150.00 W on this line, or lower the taps. Read the tap of every speaker for the voltage of this line: a 70 V tap takes twice the power on 100 V.
...
Overall: FAIL (structure PASS, coverage PASS, distributed_line FAIL, weatherproofing WARN)
1
```

### An option that cannot be used

```sh
python3 examples/outdoor-zone/plan_patio_zone.py --preset driveway-70v-4speaker --hpf-hz 0
echo $?
```

```text
error: argument --hpf-hz: must be from 1 to 1000 Hz
2
```

Options that contradict each other are refused as well:

```sh
python3 examples/outdoor-zone/plan_patio_zone.py --preset driveway-70v-4speaker --speaker-count 4 --tap-watts 15,15
echo $?
```

```text
error: --speaker-count: is 4, but --tap-watts has 2 taps; give one tap per speaker
2
```

### JSON for scripts

`--format json` prints the inputs, the notes and the full audit, with more decimals. The exit status is the same.

```sh
python3 examples/outdoor-zone/plan_patio_zone.py --preset driveway-70v-4speaker --format json
echo $?
```

```text
{
  "preset": "driveway-70v-4speaker",
  "description": "Four speakers with 15 W taps along a driveway, on a long 70.7 V line",
  "applied": false,
  "overrides": {},
...
  },
  "notes": [],
  "audit": {
    "schema_version": 1,
    "kind": "outdoor_zone_audit",
    "applied": false,
    "live_sound_changed": false,
    "ok": true,
    "status": "warn",
    "verdict": "warn",
    "sections": {
...
      "distributed_line": {
        "schema_version": 1,
        "kind": "distributed_line",
        "applied": false,
        "live_sound_changed": false,
        "ok": true,
        "status": "pass",
        "verdict": "pass",
        "speaker_count": 4,
        "total_tap_watts": 60.0,
        "amp_utilization_pct": 75.0,
        "recommended_amp_watts": 75.0,
        "line_impedance_ohm": 83.308167,
        "loop_resistance_ohm": 1.32576,
        "loss_db": 0.068569,
        "loss_pct": 1.566464,
        "level_drop_db": 0.137138,
...
  "status": "warn",
  "exit_code": 0
}
0
```

`exit_code` in the report is the exit status too. `ok` is `false` only for a fail, so read `status` to find a warning.

### Options

Exactly one of `--preset` and `--list-presets` is required. Names cannot be shortened. Every option in the last three groups replaces a
value of the preset:

| Option | Value |
|---|---|
| `-h`, `--help` | Show the help |
| `--preset` | `covered-eave-patio`, `driveway-70v-4speaker` or `coastal-exposed-deck` |
| `--list-presets` | Show the presets |
| `--format` | `table` (default) or `json` |
| **Coverage** | |
| `--area-depth-m`, `--area-width-m` | Depth away from the speakers, 1 to 100 m; width, 1 to 200 m |
| `--speaker-count` | 1 to 100. On a line this repeats the tap of the preset |
| `--mount-height-m`, `--ear-height-m` | 0.1 to 15 m; 0.1 to 10 m |
| `--speaker-sensitivity-db-1w-1m` | 60 to 120 dB |
| `--speaker-max-watts` | 0.1 to 5000 W. Only without a line; on a line the tap decides |
| `--target-spl-db`, `--crest-factor-db` | Average level at the far edge, 40 to 120 dB; peaks above it, 0 to 30 dB |
| `--ambient-noise-dba`, `--neighbor-limit-dba` | 20 to 110 dBA; 20 to 100 dBA |
| **Distributed line** | |
| `--tap-watts` | 0.1 to 1000 W for every speaker: a list with commas, or repeat the option |
| `--line-voltage` | 70.7 or 100 |
| `--amp-rated-watts` | 1 to 20000 W, at the line voltage |
| `--cable-length-m`, `--wire-awg` | One way, 0.1 to 2000 m; AWG 10 to 22, smaller is thicker |
| `--hpf-hz` or `--no-hpf` | 1 to 1000 Hz, or no high-pass, which fails |
| `--skip-distributed-line` | Plan an 8 ohm run without a line |
| **Weatherproofing** | |
| `--ip-rating` | `IP` and two digits. Write 0 for an X, so IPX5 is `IP05` |
| `--exposure-tier` | `covered_eave`, `open_patio`, `full_rain_sun` or `coastal_salt` |
| `--no-drip-loop` | The cable has no drip loop |
| `--uv-direct-sun` or `--no-uv-direct-sun` | The sun reaches the speaker or the cable, or both are in the shade |
| `--min-ambient-c`, `--max-ambient-c` | -60 to 60 °C; -60 to 80 °C |

**There is no option for direct-burial wire.** That value comes from the preset: yes for the driveway, no for the other two.
**With unequal taps, the coverage is that of the smallest one**, and a note at the end gives `d_quiet_m` for all taps together.

## Checklist

Plan:

- [ ] Measure the depth and width of the area, the way of the cable and the distance to the nearest property line.
- [ ] Choose 8 ohm for a short run, or 70 V / 100 V for a long one with many speakers.
- [ ] Run the planner with your own values. No `FAIL`, and every warning is read.
- [ ] Compare `d_quiet_m` with the distance to the neighbor, and look up the local noise rules.

Install, with the amplifier **off and unplugged**:

- [ ] The outlet has a GFCI and a weatherproof cover.
- [ ] Every tap is read for the voltage of your line, and the sum is at most 80 % of the amplifier.
- [ ] No speaker on the line is switched to 8 ohm.
- [ ] The [weather checklist](#weather-checklist) is done, drip loops included.
- [ ] Every speaker overhead has a safety cable.
- [ ] All terminals are covered, and no strand touches its neighbor.

First sound:

- [ ] The high-pass of 50 to 70 Hz is on, before the line. Check it before the first music.
- [ ] Start with the volume down, and raise it slowly. Every speaker plays, and nothing distorts, trips or gets hot.
- [ ] Listen at the far edge and close to a speaker.
- [ ] Measure at the property line, in dBA and in dBC, with the music you really play. Then set the highest volume.

## Limitations

- **The script judges stated values.** It does not see the real tap, the filter, the cable or the drip loop.
- **The cable loss is for solid copper at 20 °C with all speakers at the far end.** That is the worst place for them. But hot cable and
  copper-clad aluminum (CCA) lose more, and the loss inside the transformers, often about 1 dB, is left out.
- **The coverage is on the axis of a speaker.** Listeners off to the side get less treble, and corners are further away than `d_far_m`.
- Lightning, ice, insects and the strength of a mount are not judged. More in the
  [limitations of the advisor](../outdoor-zone-advisor.md#limitations).

## Run the tests

```sh
python3 -m unittest examples/outdoor-zone/test_patio_zone.py
```

## Where next

- [Outdoor zone advisor](../outdoor-zone-advisor.md): the formulas, every field and the use from Python
- [Neighbor noise and the open garage door](neighbor-noise-and-open-door.md): limits, quiet hours and measuring at the line
- [Power, grounding, climate and rack safety](power-and-rack-safety.md): the circuit and the rack that feed the amplifier
- [Cabling advisor](../cabling-advisor.md): 8 ohm speaker cable
- [Sound through a doorway](../zone-sync.md#sound-through-a-doorway): the delay between the garage and the patio
