# Build budget and seasonal maintenance planning guide

A garage sound system costs money twice: once when you buy it, and then a little time every month to keep the sawdust, the damp and the
loose terminals from taking it apart. This guide plans both. One small script asks four questions: does the hardware fit together, does it
fit the budget, is its care up to date, and has the sound drifted far enough to look inside?

> **Status:** every price, rating, date and reading in the presets and examples is a **made-up, illustrative value**, neither an offer nor a
> measurement. The verdicts are **calculated** from them. The script buys nothing, looks up nothing, measures nothing and changes no setting.

> **The one rule: `PASS` means that your numbers agree with each other.** It does not mean that the numbers are right, that the wiring is
> right, or that the system is safe to switch on.

| You want to | Go to |
|---|---|
| Get a first answer | [Quick start](#quick-start) |
| Find the example that is closest to your garage | [Which preset is yours](#which-preset-is-yours) |
| Budget a rig, from 2.1 to active bi-amp with two subs | [From 2.1 to bi-amp](#from-21-to-bi-amp) |
| Find the costs that most lists forget | [The hidden costs](#the-hidden-costs) |
| Know whether the parts work together | [Does the hardware fit together](#does-the-hardware-fit-together) |
| Set up a maintenance calendar | [A seasonal calendar](#a-seasonal-calendar) |
| Decide whether to inspect now | [Drift checkups](#drift-checkups) |
| See worked examples | [The four presets](#the-four-presets) |
| Put in your own values | [Use your own values](#use-your-own-values) |
| Look up an option | [All options](#all-options) |
| Know what the script cannot tell you | [Limitations](#limitations) |

| Section of the report | Module | Reference |
|---|---|---|
| Signal chain, BOM budget | [`garage_audio/bom_advisor.py`](../../garage_audio/bom_advisor.py) | [BOM advisor](../bom-advisor.md) |
| Maintenance schedule, Acoustic drift | [`garage_audio/maintenance_advisor.py`](../../garage_audio/maintenance_advisor.py) | [Maintenance advisor](../maintenance-advisor.md) |

A BOM is a bill of materials: the list of everything you have to buy. The script is
[`plan_garage_build.py`](../../examples/maintenance-bom/plan_garage_build.py), standard library only.

## Safety first

- **Fit a capacitor in series with every directly driven tweeter before the first power-up.** The planner only *warns* if it is missing, and
  still exits with 0.
- **Work on mains wiring is for a licensed electrician.** Never bypass a GFCI and never lift the safety earth.
- **Power off, unplug and wait a few minutes** before you clean an amplifier or touch a terminal. Never open an amplifier.
- **Never make up for a drift with EQ or gain.** Find the cause.
- Before the first power-up, go through the [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist).

## Quick start

You need Python 3.13 or newer and a checkout, but no audio hardware and no network. Run every command from the root of the checkout.
`... (trimmed)` marks lines left out.

```sh
python3 examples/maintenance-bom/plan_garage_build.py --list-presets; echo "exit status: $?"
```

```text
Made-up example values, neither measurements nor offers:
starter-2p1-garage: A modest 2.1 garage rig, within its budget and with its maintenance up to date.
biamp-dual-sub-workshop: An active bi-amp woodshop rig with two subwoofers. It fits and is paid for, but the dust needs attention soon.
overdue-dusty-shop-fail: A dusty, humid shop whose safety tasks are overdue and whose sound drifted badly. Shown because it fails.
tight-budget-warn: A 2.1 build that is over its budget until optional items are dropped. Shown because it warns.
exit status: 0
```

Without `--preset` you get `starter-2p1-garage`, the only one that fills all four sections. Say you own that rig, the last GFCI test was
45 days ago, and you ask what to do today:

```sh
python3 examples/maintenance-bom/plan_garage_build.py --days-since-gfci-test 45; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  days_since_gfci_test = 45

OVERALL STATUS: FAIL
... (trimmed)
Maintenance schedule: FAIL
  Task                         Days since  Interval  State
  gfci_test                            45        30  due_now (safety)
  config_backup                        30        90  up_to_date (safety)
  terminal_check                       60       135  up_to_date
  amp_dust_clean                       60       135  up_to_date
  baseline_sweep                       90    273.75  up_to_date
  Environment                unconditioned_mild
  Verdict                    safety_task_due (severity action_required)
  Audit                      ok (audit status warn)
... (trimmed)
Findings:
  - FAIL  Maintenance schedule: The GFCI test is due now: 45 days ago, with an interval of 30 days.

Recommendations:
  - Maintenance schedule: Test the GFCI outlet with its TEST and RESET buttons, after a clean
    shutdown of the system because the test cuts the power. If it does not trip, stop using the
    outlet and call an electrician.
  - Acoustic drift: Keep the baseline, and repeat the checkup when the maintenance schedule asks for
    it.
... (trimmed)
exit status: 1
```

One forgotten test turns the whole report into `FAIL`. That is on purpose: the test takes a minute, and the GFCI protects people.

How to read a report:

- Each section is `PASS`, `WARN`, `FAIL` or `SKIPPED`. **The overall status is the worst section**, and a skipped one does not count.
- **Every value that you do not give still comes from the preset.** Above, the budget, the hardware and the drift are still made up.
- `Not checked` lists checks without a usable input. They do not count against the status, but they are not a pass either.
- `Audit ok` means that a result agrees with its own inputs. Its `audit status` can be `warn` because it repeats the findings.

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN`. **Read the findings**: a missing tweeter capacitor is also only a `WARN` |
| 1 | `FAIL`: parts that do not work together, a budget that cannot be met, an incomplete list, a safety task due today, or a drift that needs action |
| 2 | Invalid input. One line starting with `error:` on stderr and no report |

With `--json` you get the same report as JSON, with the full inputs, results and audits: see [use it in a script](#use-it-in-a-script).

## Which preset is yours

| Your situation | Start with | Then change |
|---|---|---|
| You plan or own a first 2.1 rig | [`starter-2p1-garage`](#starter-21-pass) | The items, the budget, the dates |
| You want loud, efficient speakers with two subs in a woodshop | [`biamp-dual-sub-workshop`](#bi-amp-workshop-warn) | The chain, the capacitor, the cable |
| The rig has been collecting dust and sounds wrong | [`overdue-dusty-shop-fail`](#overdue-dusty-shop-fail) | The dates and the two checkups |
| The parts list is a bit more than you wanted to spend | [`tight-budget-warn`](#tight-budget-warn) | The budget, and which items are optional |

What to buy is a question for the [hardware buying guide](hardware-buying-guide.md). For whole rooms with power, wiring and room modes, start
from a [garage build blueprint](garage-build-blueprints.md). This guide answers "what does all of it cost, and what comes after?"

## From 2.1 to bi-amp

The two larger presets are the two ends of a common upgrade path. The numbers are from their reports below, so they are examples and not
typical prices:

| | Starter 2.1 | Active bi-amp, two subs |
|---|---|---|
| Preset | `starter-2p1-garage` | `biamp-dual-sub-workshop` |
| DAC channels needed, and there | 3 of 4 | 5 of 8. **Really 6**, if each sub gets its own output |
| Amplifier channels | 3 | 6 |
| Drivers on an amplifier channel of their own | 3 | 6 |
| Tweeter capacitors | Not needed: the crossover is in the speaker | One for each tweeter |
| Total cost | 1180 USD | 3654 USD |
| Largest category | Speakers, 38.1 % | Speakers, 45.4 % |

Plan the upgrade before you buy the first part:

1. **Buy the DAC for the last stage, not for the first.** Four outputs are enough for 2.1. Bi-amp with subs needs more.
2. **Buy speakers whose woofer and tweeter can be wired directly to an amplifier**, or accept that you replace them later. Separate terminals
   alone are not enough: there is often still a passive crossover behind them, and an active bi-amp has to bypass it.
3. **Add the capacitors to the list on the day you decide on bi-amp**, not on the day of the first power-up.
4. **Count the work too.** The Docker stack has at most four outputs, so bi-amp *and* subs need a CamillaDSP configuration of your own: see
   the [three tiers](hardware-buying-guide.md#three-tiers) and the [active bi-amp guide](active-biamp-guide.md#six-outputs-or-more-your-own-camilladsp).

`--topology` alone does not upgrade anything. It asks what is missing from the hardware that is listed:

```sh
python3 examples/maintenance-bom/plan_garage_build.py --topology biamp_sub; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  topology = biamp_sub

OVERALL STATUS: FAIL
... (trimmed)
Findings:
  - FAIL  Signal chain: The DAC has 4 channels, but biamp_sub needs 5.
  - FAIL  Signal chain: The amplifiers have 3 channels, but biamp_sub needs 5.
  - FAIL  Signal chain: biamp_sub needs a speaker with the role woofer.
  - FAIL  Signal chain: biamp_sub needs a speaker with the role tweeter.
  - WARN  Signal chain: biamp_sub has no output for the role of: Left main, Right main.
  - WARN  Signal chain: A series tweeter protection capacitor must be installed before the first
    power-up; none is stated.
  - WARN  BOM budget: No tweeter protection capacitors are planned; biamp_sub needs them before the
    first power-up.

Recommendations:
  - Signal chain: Use a DAC with at least 5 output channels.
  - Signal chain: Use amplifiers with at least 5 channels together.
  - Signal chain: Add the woofer speakers.
  - Signal chain: Add the tweeter speakers.
  - Signal chain: Choose the topology that matches the speakers.
  - Signal chain: Before the first power-up, install a non-polarised capacitor in series with every
    tweeter.
  - BOM budget: Add series tweeter protection capacitors to cables_wiring.
  - Maintenance schedule: Nothing is due. Keep the GFCI test monthly, and the backups outside the
    audio host.
  - Acoustic drift: Keep the baseline, and repeat the checkup when the maintenance schedule asks for
    it.
... (trimmed)
exit status: 1
```

That is a shopping list for the hardware. The budget only complains about the capacitors, because it does not know that the DAC is too small.

## The hidden costs

DAC, amplifiers, speakers: these are on every list. The rest is what turns a budget into a surprise.

| Often forgotten | Category | Why you need it |
|---|---|---|
| Measurement microphone with its own calibration file | `measurement_calibration` | Without it there is no room correction and no baseline to compare with |
| Microphone stand | `measurement_calibration` | A baseline is worth something only if the microphone returns to the same place |
| Speaker cable, there and to every sub | `cables_wiring` | Long runs need thicker wire |
| Interconnects, one for each channel | `cables_wiring` | Six channels are six cables |
| Tweeter protection capacitors | `cables_wiring` | Bi-amp only. **Write "capacitor" in the name**, see [limitations](#limitations) |
| Absorbers and bass traps | `acoustic_treatment` | Often the best use of the last 100 USD |
| Tax and shipping | The category of the parts | Subwoofers are heavy |

Here is the list of the starter preset again, with the forgotten items added. The hardware is the same:

```sh
cat > /tmp/garage-items.json <<'JSON'
[
  {"category": "host_dac", "name": "Small audio host", "qty": 1, "unit_price_usd": 90},
  {"category": "host_dac", "name": "4-channel USB DAC", "qty": 1, "unit_price_usd": 130},
  {"category": "amplification", "name": "Stereo amplifier", "qty": 1, "unit_price_usd": 150},
  {"category": "amplification", "name": "Subwoofer amplifier", "qty": 1, "unit_price_usd": 130},
  {"category": "speakers", "name": "Main speaker", "qty": 2, "unit_price_usd": 130},
  {"category": "speakers", "name": "Subwoofer", "qty": 1, "unit_price_usd": 190},
  {"category": "speakers", "name": "Shipping, speakers and subwoofer", "qty": 1, "unit_price_usd": 60},
  {"category": "speakers", "name": "Sales tax, whole order", "qty": 1, "unit_price_usd": 100.88},
  {"category": "cables_wiring", "name": "Speaker cable", "qty": 1, "unit_price_usd": 70},
  {"category": "cables_wiring", "name": "Balanced interconnect", "qty": 3, "unit_price_usd": 12},
  {"category": "cables_wiring", "name": "Connectors and cable ties", "qty": 1, "unit_price_usd": 20},
  {"category": "measurement_calibration", "name": "USB measurement microphone", "qty": 1, "unit_price_usd": 80},
  {"category": "measurement_calibration", "name": "Microphone stand", "qty": 1, "unit_price_usd": 25},
  {"category": "acoustic_treatment", "name": "Absorber panel", "qty": 2, "unit_price_usd": 40, "required": false}
]
JSON
python3 examples/maintenance-bom/plan_garage_build.py --items-file /tmp/garage-items.json; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  items_file = (given)

OVERALL STATUS: FAIL
... (trimmed)
BOM budget: FAIL
  Category                    Items      Cost USD    Share
  host_dac                        2        220.00   15.5 %
  amplification                   2        280.00   19.7 %
  speakers                        4        610.88   43.0 %
  cables_wiring                   3        126.00    8.9 %
  measurement_calibration         2        105.00    7.4 %
  acoustic_treatment              1         80.00    5.6 %
  Verdict                    over_budget
  Total cost                 1421.88 USD (1341.88 required, 80.00 optional)
  Budget                     1250.00 USD, cost against budget +171.88 USD (+13.8 %)
  Could be dropped           Absorber panel; leaves 1341.88 USD
  Not checked                tweeter_protection: 2.1 does not drive tweeters directly.
  Audit                      ok (audit status warn)
... (trimmed)
Findings:
  - FAIL  BOM budget: The cost of 1421.88 USD is 171.88 USD over the budget; even without the
    optional items it is 1341.88 USD.
... (trimmed)
exit status: 1
```

The list that was 70 USD under the budget is now 171.88 USD over it, and dropping the panels does not save it. Better to know that before you
order than after the third parcel.

- **There is no category for tax and shipping.** Put them where they arise, or raise the price of each item. They count in the share of that
  category, as in the 43 % for speakers above.
- **Something you already own goes on the list with a price of 0.** Then the category is not missing.
- **`"required": false`** marks what may wait. An item without it is required.
- **Do not mark protection or safety as optional.** For a bi-amp the planner never proposes to drop the capacitors, but it does not know
  which other items are there for safety.
- **Fuses, wall mounts, power strips and hearing protection** have no check at all. Add them yourself.

## Does the hardware fit together

| Check | `FAIL` | `WARN` |
|---|---|---|
| **DAC channels** | Fewer than the topology needs | |
| **Amplifier channels** | Fewer than needed, or a speaker without a channel of its own | |
| **Speaker roles** | A role is missing | One speaker of a pair is missing, or a role has no output |
| **Load** | A speaker below the minimum load of its amplifier | |
| **Power** | | More than 2 times, or less than half, the RMS rating of the speaker |
| **Line level** | The DAC gives less than half of what the amplifier needs for full power | Less than 0.8 times |
| **Sample rate** | | Below 44100 Hz |
| **Connection** | | Balanced meets unbalanced, or more than 3 m of unbalanced cable |
| **Speaker cable** | | A loss of 0.5 dB or more |
| **Tweeter capacitor** | | Missing, or not within 0.5 to 2 times the recommended value |
| **Level** | | Less than 10 dB above 85 dB at the listener |
| **Microphone, GFCI** | | No microphone stated, or the GFCI stated as missing |

List every speaker as an entry of its own, and the amplifiers **in the same order as the roles of the speakers**: woofers first means the
woofer amplifier first. The planner fills the channels in that order.

A bi-amp with two mistakes, a capacitor that is too large and a long, thin cable:

```sh
python3 examples/maintenance-bom/plan_garage_build.py --preset biamp-dual-sub-workshop --tweeter-cap-uf 47 --speaker-run-m 20 --speaker-awg 16; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  speaker_run_m = 20
  speaker_awg = 16
  tweeter_cap_uf = 47

OVERALL STATUS: WARN
... (trimmed)
Findings:
  - WARN  Signal chain: 20 m of AWG 16 lose 1.07 dB at 4 ohm; the target is below 0.5 dB.
  - WARN  Signal chain: Left tweeter: a capacitor of 47 uF is too large and lets too much bass
    through; about 19.9 uF are recommended.
  - WARN  Signal chain: Right tweeter: a capacitor of 47 uF is too large and lets too much bass
    through; about 19.9 uF are recommended.
  - WARN  Maintenance schedule: The cleaning of the amplifier is due soon: 80 days ago, with an
    interval of 90 days.

Recommendations:
  - Signal chain: Use AWG 12 or thicker speaker cable.
  - Signal chain: Fit a tweeter protection capacitor close to the recommended value.
  - Maintenance schedule: Switch the system off, unplug it and wait a few minutes before cleaning
    the amplifier or checking the terminals.
  - Maintenance schedule: Clear the dust from the vents of the amplifier from outside, dry and
    without opening it.
... (trimmed)
exit status: 0
```

**The exit status is still 0**, although the capacitor lets too much bass into the tweeters. The range of 0.5 to 2 times is also wide: with
19.9 uF recommended, anything from about 10 to 39 uF passes. Take the value from the data sheet of the tweeter, state its corner with
`--f-protect-hz`, and keep the high-pass in the DSP: the capacitor is the seat belt and not the brake. See
[size the capacitor](hardware-wiring-and-safety.md#size-the-capacitor) and [choose the wire gauge](passive-crossover-and-cabling-guide.md#choose-the-wire-gauge).

What it does not look at is the load on the breaker. Use the [power and rack guide](power-and-rack-safety.md#circuit-dedicated-or-shared) for that.

## A seasonal calendar

The planner knows five tasks. The climate of the garage shortens three of them:

| Task | `conditioned` | `unconditioned_mild` | `unconditioned_dusty_humid` | If it is due |
|---|---|---|---|---|
| `gfci_test` (safety) | 30 | 30 | 30 | `FAIL` |
| `config_backup` (safety) | 90 | 90 | 90 | `FAIL` |
| `terminal_check` | 180 | 135 | 90 | `WARN` |
| `amp_dust_clean` | 180 | 135 | 90 | `WARN` |
| `baseline_sweep` | 365 | 273.75 | 182.5 | `WARN` |

The intervals are in days. A task is *due soon* from 80 % of its interval, *due now* at 100 %, and **due now without a date**. "Once a month"
is a trap for the GFCI: on day 30 it is already due, and most months are longer. **Test it every four weeks.**

A calendar that keeps a dusty, humid shop within these intervals:

| When | What to do | Option to reset afterwards |
|---|---|---|
| **Every four weeks** | Shut the system down, press TEST and RESET on the GFCI | `--days-since-gfci-test 0` |
| **Every 12 weeks**, about once a season | Vacuum the vents from outside. Check terminals for corrosion and loose strands. Back up the configuration and check that it can be read | `--days-since-amp-dust-clean 0`, `--days-since-terminal-check 0`, `--days-since-config-backup 0` |
| **Every 24 weeks**, best in mild weather | Repeat the baseline sweep at a low level, same microphone position, and compare | `--days-since-baseline-sweep 0` |
| **After every change of the DSP** | One more backup | `--days-since-config-backup 0` |

Every third GFCI test is then a full visit, and every sixth one includes the sweep. Do not plan by quarters: they are 90 to 92 days long, so
the backup would be due and the report would fail. In a heated room without dust, the vents and terminals can wait for every second visit, but
the backup cannot.

- **Sawdust needs more than this.** The interval for the amplifier is for ordinary dust. For a woodshop with unsealed equipment, the environment
  advisor asks for an inspection every 14 days: see [dust shortens the cleaning interval](seasonal-maintenance-and-care.md#dust-shortens-the-cleaning-interval).
  **Take the shorter one.**
- **Filters are not a task here.** If your rack or amplifier has one, clean it together with the vents. The rack guide has more about
  [dust filters](power-and-rack-safety.md#dust-filters-for-a-woodworking-shop).
- **A sweep recertifies the baseline only if it agrees with the old one.** If it drifted, find the cause first. Do not save the drifted sweep
  as the new baseline.
- **The planner reminds you of nothing** and remembers no date. Write each date down, and put the next one in your own calendar.

For the whole year at once, with cold mornings, heat waves and a walkthrough of each visit, use the
[seasonal maintenance guide](seasonal-maintenance-and-care.md) and its [`garage_care_schedule.py`](../../examples/maintenance/garage_care_schedule.py).
That script spreads the work over a year. This one judges the dates of today.

The starter rig after a busy autumn of sanding, with new dates and the dusty climate:

```sh
python3 examples/maintenance-bom/plan_garage_build.py --environment-class unconditioned_dusty_humid --days-since-gfci-test 25 --days-since-amp-dust-clean 100; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  days_since_gfci_test = 25
  days_since_amp_dust_clean = 100
  environment_class = unconditioned_dusty_humid

OVERALL STATUS: WARN
... (trimmed)
Maintenance schedule: WARN
  Task                         Days since  Interval  State
  amp_dust_clean                      100        90  due_now
  gfci_test                            25        30  due_soon (safety)
  config_backup                        30        90  up_to_date (safety)
  terminal_check                       60        90  up_to_date
  baseline_sweep                       90     182.5  up_to_date
  Environment                unconditioned_dusty_humid
  Verdict                    maintenance_due (severity warn)
  Audit                      ok (audit status warn)
... (trimmed)
Findings:
  - WARN  Maintenance schedule: The cleaning of the amplifier is due now: 100 days ago, with an
    interval of 90 days.
  - WARN  Maintenance schedule: The GFCI test is due soon: 25 days ago, with an interval of 30 days.
... (trimmed)
exit status: 0
```

With the preset's own `unconditioned_mild`, 100 days without cleaning would still be up to date. Choose the climate
that you really have, not the one that you would like.

## Drift checkups

Something sounds different. Is it your ears, the weather or a failing driver? Compare two checkups made in the same way:

| Metric | Watch it (`WARN`) | Inspect now (`FAIL`) |
|---|---|---|
| `spl_db`, level of the reference tone | 1.5 dB lower, or 3 dB higher | 3 dB lower |
| `thd_pct`, distortion | 0.5 points more, or more than doubled | 2 points more |
| `noise_floor_dbfs` | 3 dB higher | 6 dB higher |
| `channel_balance_db`, left minus right | 1 dB either way | 2.5 dB either way |
| `crossover_phase_shift_deg` | 10 degrees either way | 30 degrees either way |
| `usb_xruns_per_hour` | 1 more, or any if there were none | 10 more |

A doubled distortion counts only if it rose by at least 0.05 points. The planner measures none of this: the
[measurement microphone guide](measurement-mic-and-sweep-qa.md#repeat-it-and-compare) shows how to get two sweeps that can be compared.

A level that fell by 1.8 dB, with only two metrics measured:

```sh
python3 examples/maintenance-bom/plan_garage_build.py --baseline-json '{"spl_db": 85, "thd_pct": 0.4}' --current-json '{"spl_db": 83.2, "thd_pct": 0.5}'; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  baseline_json = (given)
  current_json = (given)

OVERALL STATUS: WARN
... (trimmed)
Acoustic drift: WARN
  Metric                         Baseline     Current      Change  Severity
  spl_db                               85        83.2        -1.8  warn
  thd_pct                             0.4         0.5        +0.1  ok
  noise_floor_dbfs                      -           -           -  not compared
  channel_balance_db                    -           -           -  not compared
  crossover_phase_shift_deg             -           -           -  not compared
  usb_xruns_per_hour                    -           -           -  not compared
  Verdict                    monitor (severity warn)
  Likely cause               Loose connections, a changed amplifier gain or a driver that degrades:
                             the level fell without more distortion.
  Inspection step 1          Turn the whole system off, unplug it from the outlet and wait a few
                             minutes before any wiring is touched.
  Inspection step 2          Check every speaker cable and binding post for looseness, corrosion and
                             stray strands, at the amplifier and at the speaker.
  Inspection step 3          Look at every cone, dust cap and surround for tears, debris and loose
                             glue, and press the woofer cone in evenly and gently: it must not
                             scrape.
  Inspection step 4          Before any sound, compare the amplifier gain, the crossover, the
                             tweeter high-pass and the DSP profile with the saved configuration.
  Inspection step 5          Repeat the checkup at a low level with the microphone in the baseline
                             position, and stop at any scraping or burnt smell.
  Not checked                noise_floor_dbfs: The noise floor is not given in both checkups.
  Not checked                channel_balance_db: The channel balance is not given in both checkups.
  Not checked                crossover_phase_shift_deg: The phase at the crossover is not given in
                             both checkups.
  Not checked                usb_xruns_per_hour: The number of USB xruns is not given in both
                             checkups.
  Audit                      ok (audit status warn)

Findings:
  - WARN  Acoustic drift: The level of the reference tone went from 85 to 83.2 dB, a change of -1.8,
    which is worth watching.
... (trimmed)
exit status: 0
```

What the verdict means for your weekend:

- **`healthy`:** carry on. Keep the old baseline.
- **`monitor`:** first repeat the checkup, because a moved microphone or an open garage door looks just like a drift. If it stays, work
  through the inspection steps.
- **`inspect_now`:** do not play at normal volume. Power off, unplug, and start at step 1.

**Always give both checkups.** With `--current-json` alone, the planner compares your reading with the made-up baseline of the preset.

## The four presets

Complete and unchanged reports.

### Starter 2.1: PASS

A modest 2.1 rig, 70 USD under its budget, with nothing due.

```sh
python3 examples/maintenance-bom/plan_garage_build.py --preset starter-2p1-garage; echo "exit status: $?"
```

```text
Garage build, budget and maintenance plan

Preset: starter-2p1-garage
  A modest 2.1 garage rig, within its budget and with its maintenance up to date.
  MADE-UP EXAMPLE VALUES: The preset values are made-up examples, neither measurements nor offers.
  Replace them with your own.

OVERALL STATUS: PASS

Signal chain: PASS
  Topology                   2.1, needs 3 channels; the DAC has 4, the amplifiers 3
  Compatible                 yes
  Amplifier                  Stereo amplifier: input level 2.86 times its sensitivity, adapter none
  Amplifier                  Subwoofer amplifier: input level 2.86 times its sensitivity, adapter
                             none
  Speaker                    Left main (main): 8 ohm on Stereo amplifier, 100 W, 1.25 times its
                             rating
  Speaker                    Right main (main): 8 ohm on Stereo amplifier, 100 W, 1.25 times its
                             rating
  Speaker                    Subwoofer (sub): 4 ohm on Subwoofer amplifier, 300 W, 1.20 times its
                             rating
  Speaker cable              5 m of AWG 14, worst loss -0.18 dB, recommended AWG 14
  Highest level              101.5 dB at 3 m, limited by the role main
  Not checked                tweeter_protection: No tweeter is driven directly by an amplifier
                             channel.
  Audit                      ok (audit status pass)

BOM budget: PASS
  Category                    Items      Cost USD    Share
  host_dac                        2        220.00   18.6 %
  amplification                   2        280.00   23.7 %
  speakers                        2        450.00   38.1 %
  cables_wiring                   1         70.00    5.9 %
  measurement_calibration         1         80.00    6.8 %
  acoustic_treatment              1         80.00    6.8 %
  Verdict                    within_budget
  Total cost                 1180.00 USD (1100.00 required, 80.00 optional)
  Budget                     1250.00 USD, cost against budget -70.00 USD (-5.6 %)
  Not checked                tweeter_protection: 2.1 does not drive tweeters directly.
  Audit                      ok (audit status pass)

Maintenance schedule: PASS
  Task                         Days since  Interval  State
  gfci_test                            12        30  up_to_date (safety)
  config_backup                        30        90  up_to_date (safety)
  terminal_check                       60       135  up_to_date
  amp_dust_clean                       60       135  up_to_date
  baseline_sweep                       90    273.75  up_to_date
  Environment                unconditioned_mild
  Verdict                    up_to_date (severity ok)
  Audit                      ok (audit status pass)

Acoustic drift: PASS
  Metric                         Baseline     Current      Change  Severity
  spl_db                               85        84.7        -0.3  ok
  thd_pct                             0.4        0.45       +0.05  ok
  noise_floor_dbfs                    -78       -77.5        +0.5  ok
  channel_balance_db                  0.2         0.4        +0.2  ok
  crossover_phase_shift_deg             5           8          +3  ok
  usb_xruns_per_hour                    0           0          +0  ok
  Verdict                    healthy (severity ok)
  Audit                      ok (audit status pass)

Findings:
  - none

Recommendations:
  - Maintenance schedule: Nothing is due. Keep the GFCI test monthly, and the backups outside the
    audio host.
  - Acoustic drift: Keep the baseline, and repeat the checkup when the maintenance schedule asks for
    it.

Notes:
  - The preset values are made-up examples, neither measurements nor offers. Replace them with your
    own.
  - Read-only: nothing was bought, connected or changed, and no sound was played. Check the data
    sheets before wiring, and make the first power-up at the lowest level. The achievable SPL is a
    limit of the hardware and not a level to listen at.
  - Read-only: nothing was changed and no sound was played. This judges stated values only; a person
    has to inspect the system, with the power off and the plug pulled before any wiring is touched.
exit status: 0
```

- **The main speakers set the limit**, not the sub: 101.5 dB is what the hardware can do at 3 m, not a level to listen at.
- The amplifiers get 2.86 times the voltage that they need. That is no fault, but turn the gain down: see
  [gain staging](gain-staging-and-limiter-guide.md).
- The absorbers are the only optional item.

### Bi-amp workshop: WARN

Six drivers on six amplifier channels, and an amplifier that wants cleaning soon.

```sh
python3 examples/maintenance-bom/plan_garage_build.py --preset biamp-dual-sub-workshop; echo "exit status: $?"
```

```text
Garage build, budget and maintenance plan

Preset: biamp-dual-sub-workshop
  An active bi-amp woodshop rig with two subwoofers. It fits and is paid for, but the dust needs
  attention soon.
  MADE-UP EXAMPLE VALUES: The preset values are made-up examples, neither measurements nor offers.
  Replace them with your own.

OVERALL STATUS: WARN

Signal chain: PASS
  Topology                   biamp_sub, needs 5 channels; the DAC has 8, the amplifiers 6
  Compatible                 yes
  Amplifier                  Woofer amplifier: input level 2.86 times its sensitivity, adapter none
  Amplifier                  Tweeter amplifier: input level 2.86 times its sensitivity, adapter none
  Amplifier                  Subwoofer amplifier: input level 2.86 times its sensitivity, adapter
                             none
  Speaker                    Left woofer (woofer): 8 ohm on Woofer amplifier, 200 W, 1.00 times its
                             rating
  Speaker                    Right woofer (woofer): 8 ohm on Woofer amplifier, 200 W, 1.00 times its
                             rating
  Speaker                    Left tweeter (tweeter): 8 ohm on Tweeter amplifier, 50 W, 1.25 times
                             its rating
  Speaker                    Right tweeter (tweeter): 8 ohm on Tweeter amplifier, 50 W, 1.25 times
                             its rating
  Speaker                    Front subwoofer (sub): 4 ohm on Subwoofer amplifier, 400 W, 1.00 times
                             its rating
  Speaker                    Rear subwoofer (sub): 4 ohm on Subwoofer amplifier, 400 W, 1.00 times
                             its rating
  Speaker cable              8 m of AWG 12, worst loss -0.18 dB, recommended AWG 12
  Highest level              108.0 dB at 4 m, limited by the role woofer
  Tweeter protection         20 uF stated; recommended 19.9 uF for Left tweeter, 19.9 uF for Right
                             tweeter
  Audit                      ok (audit status pass)

BOM budget: PASS
  Category                    Items      Cost USD    Share
  host_dac                        2        500.00   13.7 %
  amplification                   1        900.00   24.6 %
  speakers                        2       1660.00   45.4 %
  cables_wiring                   2        204.00    5.6 %
  measurement_calibration         1        150.00    4.1 %
  acoustic_treatment              1        240.00    6.6 %
  Verdict                    within_budget
  Total cost                 3654.00 USD (3414.00 required, 240.00 optional)
  Budget                     4000.00 USD, cost against budget -346.00 USD (-8.7 %)
  Audit                      ok (audit status pass)

Maintenance schedule: WARN
  Task                         Days since  Interval  State
  amp_dust_clean                       80        90  due_soon
  gfci_test                            10        30  up_to_date (safety)
  config_backup                        40        90  up_to_date (safety)
  terminal_check                       45        90  up_to_date
  baseline_sweep                      100     182.5  up_to_date
  Environment                unconditioned_dusty_humid
  Verdict                    maintenance_due_soon (severity warn)
  Audit                      ok (audit status warn)

Acoustic drift: SKIPPED
  The preset has no input for this; add it with --baseline-json and --current-json.

Findings:
  - WARN  Maintenance schedule: The cleaning of the amplifier is due soon: 80 days ago, with an
    interval of 90 days.

Recommendations:
  - Maintenance schedule: Switch the system off, unplug it and wait a few minutes before cleaning
    the amplifier or checking the terminals.
  - Maintenance schedule: Clear the dust from the vents of the amplifier from outside, dry and
    without opening it.

Notes:
  - The preset values are made-up examples, neither measurements nor offers. Replace them with your
    own.
  - Two subwoofers are only partly covered. The topology biamp_sub has one subwoofer output, so the
    DAC needs 5 channels here and not 6. Both subwoofers are listed: each needs an amplifier channel
    and adds to the level. The delay and the level between the two are not judged.
  - Read-only: nothing was bought, connected or changed, and no sound was played. Check the data
    sheets before wiring, and make the first power-up at the lowest level. The achievable SPL is a
    limit of the hardware and not a level to listen at.
  - Read-only: nothing was changed and no sound was played. This judges stated values only; a person
    has to inspect the system, with the power off and the plug pulled before any wiring is touched.
exit status: 0
```

- **The hardware and the budget pass. Only the dust warns**, 10 days before the cleaning is due. In a real woodshop with unsealed equipment,
  80 days would be far too long.
- **Two subs, one output.** Read the second note. If each sub is to have its own delay, you need 6 DAC channels. Aligning them is a job for
  the [multi-sub walkthrough](multi-sub-walkthrough.md).
- **There is no checkup**, so the drift is `SKIPPED`. A new rig has nothing to compare with until the first baseline sweep.

### Overdue dusty shop: FAIL

Nobody has looked at this rig for months. It is the one report that you never want to see for your own.

```sh
python3 examples/maintenance-bom/plan_garage_build.py --preset overdue-dusty-shop-fail; echo "exit status: $?"
```

```text
Garage build, budget and maintenance plan

Preset: overdue-dusty-shop-fail
  A dusty, humid shop whose safety tasks are overdue and whose sound drifted badly. Shown because it
  fails.
  MADE-UP EXAMPLE VALUES: The preset values are made-up examples, neither measurements nor offers.
  Replace them with your own.

OVERALL STATUS: FAIL

Signal chain: PASS
  Topology                   2.1, needs 3 channels; the DAC has 4, the amplifiers 3
  Compatible                 yes
  Amplifier                  Stereo amplifier: input level 2.86 times its sensitivity, adapter none
  Amplifier                  Subwoofer amplifier: input level 2.86 times its sensitivity, adapter
                             none
  Speaker                    Left main (main): 8 ohm on Stereo amplifier, 100 W, 1.25 times its
                             rating
  Speaker                    Right main (main): 8 ohm on Stereo amplifier, 100 W, 1.25 times its
                             rating
  Speaker                    Subwoofer (sub): 4 ohm on Subwoofer amplifier, 300 W, 1.20 times its
                             rating
  Speaker cable              5 m of AWG 14, worst loss -0.18 dB, recommended AWG 14
  Highest level              101.5 dB at 3 m, limited by the role main
  Not checked                tweeter_protection: No tweeter is driven directly by an amplifier
                             channel.
  Audit                      ok (audit status pass)

BOM budget: SKIPPED
  The preset has no input for this; add it with --items-json or --items-file.

Maintenance schedule: FAIL
  Task                         Days since  Interval  State
  gfci_test                           150        30  due_now (safety)
  config_backup                       400        90  due_now (safety)
  terminal_check                      210        90  due_now
  amp_dust_clean                      300        90  due_now
  baseline_sweep                      420     182.5  due_now
  Environment                unconditioned_dusty_humid
  Verdict                    safety_task_due (severity action_required)
  Audit                      ok (audit status warn)

Acoustic drift: FAIL
  Metric                         Baseline     Current      Change  Severity
  spl_db                               85          81          -4  action_required
  thd_pct                             0.5         3.4        +2.9  action_required
  noise_floor_dbfs                    -78         -73          +5  warn
  channel_balance_db                  0.2        -1.6        -1.8  warn
  crossover_phase_shift_deg             5          12          +7  ok
  usb_xruns_per_hour                    0           2          +2  warn
  Verdict                    inspect_now (severity action_required)
  Likely cause               Voice-coil rub, a damaged surround or spider, a loose cone or debris in
                             the magnet gap: distortion rose while the level fell.
  Likely cause               Oxidized binding posts or corroded connectors, a loose speaker cable or
                             a failed driver on one side: the left channel lost level against the
                             other one.
  Likely cause               A ground loop, noise from HVAC, a compressor or other equipment nearby,
                             or a failing power supply of the DAC or amplifier: the noise floor
                             rose.
  Likely cause               An unstable USB DAC buffer or clock, a bad USB cable or hub, or too
                             much load on the audio host: there are more xruns.
  Inspection step 1          Turn the whole system off, unplug it from the outlet and wait a few
                             minutes before any wiring is touched.
  Inspection step 2          Check every speaker cable and binding post for looseness, corrosion and
                             stray strands, at the amplifier and at the speaker.
  Inspection step 3          Look at every cone, dust cap and surround for tears, debris and loose
                             glue, and press the woofer cone in evenly and gently: it must not
                             scrape.
  Inspection step 4          Check that all audio devices share one outlet circuit and that signal
                             cables keep away from power cables; never lift a safety ground.
  Inspection step 5          Reseat or replace the USB cable of the DAC, and connect it directly
                             instead of through a hub.
  Inspection step 6          Before any sound, compare the amplifier gain, the crossover, the
                             tweeter high-pass and the DSP profile with the saved configuration.
  Inspection step 7          Switch HVAC, the compressor, chargers and dimmers off one at a time and
                             see which one takes the noise away.
  Inspection step 8          Look at the load, the buffer size and the USB errors in the log of the
                             host.
  Inspection step 9          Repeat the checkup at a low level with the microphone in the baseline
                             position, and stop at any scraping or burnt smell.
  Audit                      ok (audit status warn)

Findings:
  - FAIL  Maintenance schedule: The GFCI test is due now: 150 days ago, with an interval of 30 days.
  - FAIL  Maintenance schedule: The backup of the configuration is due now: 400 days ago, with an
    interval of 90 days.
  - WARN  Maintenance schedule: The check of the terminals is due now: 210 days ago, with an
    interval of 90 days.
  - WARN  Maintenance schedule: The cleaning of the amplifier is due now: 300 days ago, with an
    interval of 90 days.
  - WARN  Maintenance schedule: The baseline sweep is due now: 420 days ago, with an interval of
    182.5 days.
  - FAIL  Acoustic drift: The level of the reference tone went from 85 to 81 dB, a change of -4,
    which needs action.
  - FAIL  Acoustic drift: The harmonic distortion went from 0.5 to 3.4 %, a change of +2.9, which
    needs action.
  - WARN  Acoustic drift: The noise floor went from -78 to -73 dBFS, a change of +5, which is worth
    watching.
  - WARN  Acoustic drift: The channel balance went from 0.2 to -1.6 dB, a change of -1.8, which is
    worth watching.
  - WARN  Acoustic drift: The number of USB xruns went from 0 to 2 per hour, a change of +2, which
    is worth watching.

Recommendations:
  - Maintenance schedule: Switch the system off, unplug it and wait a few minutes before cleaning
    the amplifier or checking the terminals.
  - Maintenance schedule: Test the GFCI outlet with its TEST and RESET buttons, after a clean
    shutdown of the system because the test cuts the power. If it does not trip, stop using the
    outlet and call an electrician.
  - Maintenance schedule: Back up the configuration, keep the copy outside the audio host and check
    that it can be read: it holds the crossover and limiter settings that protect the speakers.
  - Maintenance schedule: Check the speaker terminals and cables for looseness, corrosion and stray
    strands.
  - Maintenance schedule: Clear the dust from the vents of the amplifier from outside, dry and
    without opening it.
  - Maintenance schedule: Repeat the baseline sweep at a low level with the microphone in the same
    position.
  - Acoustic drift: Do not play the system at a normal volume until the inspection is done.
  - Acoustic drift: Work through the inspection checklist in its order, with the power off first.
  - Acoustic drift: Repeat the checkup with the same microphone position and level, to rule out the
    measurement itself.
  - Acoustic drift: Do not take the drifted values as a new baseline, and do not make up for them
    with EQ or gain.

Notes:
  - The preset values are made-up examples, neither measurements nor offers. Replace them with your
    own.
  - The rig is already there, so this preset has no bill of materials.
  - Read-only: nothing was bought, connected or changed, and no sound was played. Check the data
    sheets before wiring, and make the first power-up at the lowest level. The achievable SPL is a
    limit of the hardware and not a level to listen at.
  - Read-only: nothing was changed and no sound was played. This judges stated values only; a person
    has to inspect the system, with the power off and the plug pulled before any wiring is touched.
exit status: 1
```

- **The signal chain passes.** Good hardware on paper says nothing about its condition.
- **Two sections fail for different reasons**: the overdue GFCI test and backup in one, the lost level and the distortion in the other.
- **Follow the inspection steps in their order.** The power goes off first, and the first sound comes last.
- **The causes are hints.** Less level and more distortion fit a rubbing voice coil, and a corroded terminal on the left fits the balance.
  Only an inspection can tell.

### Tight budget: WARN

A 2.1 build that is 140 USD over its budget, until the optional items wait.

```sh
python3 examples/maintenance-bom/plan_garage_build.py --preset tight-budget-warn; echo "exit status: $?"
```

```text
Garage build, budget and maintenance plan

Preset: tight-budget-warn
  A 2.1 build that is over its budget until optional items are dropped. Shown because it warns.
  MADE-UP EXAMPLE VALUES: The preset values are made-up examples, neither measurements nor offers.
  Replace them with your own.

OVERALL STATUS: WARN

Signal chain: PASS
  Topology                   2.1, needs 3 channels; the DAC has 4, the amplifiers 3
  Compatible                 yes
  Amplifier                  Stereo amplifier: input level 2.86 times its sensitivity, adapter none
  Amplifier                  Subwoofer amplifier: input level 2.86 times its sensitivity, adapter
                             none
  Speaker                    Left main (main): 8 ohm on Stereo amplifier, 100 W, 1.25 times its
                             rating
  Speaker                    Right main (main): 8 ohm on Stereo amplifier, 100 W, 1.25 times its
                             rating
  Speaker                    Subwoofer (sub): 4 ohm on Subwoofer amplifier, 300 W, 1.20 times its
                             rating
  Speaker cable              5 m of AWG 14, worst loss -0.18 dB, recommended AWG 14
  Highest level              101.5 dB at 3 m, limited by the role main
  Not checked                tweeter_protection: No tweeter is driven directly by an amplifier
                             channel.
  Audit                      ok (audit status pass)

BOM budget: WARN
  Category                    Items      Cost USD    Share
  host_dac                        2        200.00   17.5 %
  amplification                   2        260.00   22.8 %
  speakers                        2        400.00   35.1 %
  cables_wiring                   2         90.00    7.9 %
  measurement_calibration         1         70.00    6.1 %
  acoustic_treatment              1        120.00   10.5 %
  Verdict                    over_budget_optional
  Total cost                 1140.00 USD (990.00 required, 150.00 optional)
  Budget                     1000.00 USD, cost against budget +140.00 USD (+14.0 %)
  Could be dropped           Absorber panel, Cable channel for the wall; leaves 990.00 USD
  Not checked                tweeter_protection: 2.1 does not drive tweeters directly.
  Audit                      ok (audit status warn)

Maintenance schedule: SKIPPED
  The preset has no input for this; add it with a --days-since-... option.

Acoustic drift: SKIPPED
  The preset has no input for this; add it with --baseline-json and --current-json.

Findings:
  - WARN  BOM budget: The cost of 1140.00 USD is 140.00 USD over the budget.

Recommendations:
  - BOM budget: Drop or postpone: Absorber panel, Cable channel for the wall. That leaves 990.00
    USD.

Notes:
  - The preset values are made-up examples, neither measurements nor offers. Replace them with your
    own.
  - Nothing is built yet, so this preset has neither a maintenance schedule nor a checkup.
  - Read-only: nothing was bought, connected or changed, and no sound was played. Check the data
    sheets before wiring, and make the first power-up at the lowest level. The achievable SPL is a
    limit of the hardware and not a level to listen at.
exit status: 0
```

- **`over_budget_optional` is a warning and not a failure**: 990 USD without the panels and the cable channel fits.
- The planner looks for few and small items to drop. It does not know which one you would miss most, so the choice is yours.
- The microphone is required here, and that is right. Panels can wait for the second month. A measurement cannot wait for the
  first EQ.

## Use your own values

Four habits that save time:

- Change one thing at a time, and compare the section and not only the overall status.
- An option replaces one value of the preset. `--chain-json`, `--items-json` and their `-file` versions replace **the whole** chain or list.
- Give the signal chain and the list the same topology. If they differ, the planner refuses until you state `--topology`.
- Ask for `--json` to see exactly which inputs were used.

### A smaller budget: FAIL

```sh
python3 examples/maintenance-bom/plan_garage_build.py --budget-usd 900; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  budget_usd = 900

OVERALL STATUS: FAIL
... (trimmed)
BOM budget: FAIL
  Category                    Items      Cost USD    Share
  host_dac                        2        220.00   18.6 %
  amplification                   2        280.00   23.7 %
  speakers                        2        450.00   38.1 %
  cables_wiring                   1         70.00    5.9 %
  measurement_calibration         1         80.00    6.8 %
  acoustic_treatment              1         80.00    6.8 %
  Verdict                    over_budget
  Total cost                 1180.00 USD (1100.00 required, 80.00 optional)
  Budget                     900.00 USD, cost against budget +280.00 USD (+31.1 %)
  Could be dropped           Absorber panel; leaves 1100.00 USD
  Not checked                tweeter_protection: 2.1 does not drive tweeters directly.
  Audit                      ok (audit status warn)
... (trimmed)
Findings:
  - FAIL  BOM budget: The cost of 1180.00 USD is 280.00 USD over the budget; even without the
    optional items it is 1100.00 USD.
... (trimmed)
exit status: 1
```

The required items alone cost 1100 USD, so dropping the panels does not help and the verdict is `over_budget`.

### An incomplete list: FAIL

```sh
python3 examples/maintenance-bom/plan_garage_build.py --items-json '[{"category": "host_dac", "name": "4-channel USB DAC", "qty": 1, "unit_price_usd": 130}, {"category": "speakers", "name": "Main speaker", "qty": 2, "unit_price_usd": 130}]'; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  items_json = (given)

OVERALL STATUS: FAIL
... (trimmed)
BOM budget: FAIL
  Category                    Items      Cost USD    Share
  host_dac                        1        130.00   33.3 %
  amplification                   0          0.00    0.0 %
  speakers                        1        260.00   66.7 %
  cables_wiring                   0          0.00    0.0 %
  measurement_calibration         0          0.00    0.0 %
  acoustic_treatment              0          0.00    0.0 %
  Verdict                    incomplete
  Total cost                 390.00 USD (390.00 required, 0.00 optional)
  Budget                     1250.00 USD, cost against budget -860.00 USD (-68.8 %)
  Not checked                tweeter_protection: 2.1 does not drive tweeters directly.
  Not checked                allocation: The shares say little while an essential category costs
                             nothing.
  Audit                      ok (audit status warn)
... (trimmed)
Findings:
  - FAIL  BOM budget: Nothing is listed for: amplification, cables_wiring.
  - WARN  BOM budget: No measurement microphone is planned; DSP room calibration needs one.

Recommendations:
  - BOM budget: Add the missing categories, at a price of 0 if they are already there.
  - BOM budget: Add a measurement microphone to measurement_calibration.
  - Maintenance schedule: Nothing is due. Keep the GFCI test monthly, and the backups outside the
    audio host.
  - Acoustic drift: Keep the baseline, and repeat the checkup when the maintenance schedule asks for
    it.
... (trimmed)
exit status: 1
```

390 USD of 1250 looks wonderful until you ask what is missing.

### Another signal chain: FAIL

A stereo DAC from the drawer, and a used 2 ohm car subwoofer:

```sh
python3 examples/maintenance-bom/plan_garage_build.py --chain-json '{
  "topology": "2.1",
  "dac": {"channels": 2, "output_type": "unbalanced", "max_output_vrms": 2.0, "sample_rate_hz": 48000},
  "amps": [
    {"name": "Stereo amplifier", "channels": 2, "rated_watts_8ohm": 100, "rated_watts_4ohm": 160, "min_load_ohm": 4,
     "input_sensitivity_vrms": 1.4, "input_type": "unbalanced"},
    {"name": "Subwoofer amplifier", "channels": 1, "rated_watts_8ohm": 180, "rated_watts_4ohm": 300, "min_load_ohm": 4,
     "input_sensitivity_vrms": 1.4, "input_type": "unbalanced"}],
  "speakers": [
    {"name": "Left main", "role": "main", "nominal_ohm": 8, "rms_watts": 80, "sensitivity_db_1w1m": 89},
    {"name": "Right main", "role": "main", "nominal_ohm": 8, "rms_watts": 80, "sensitivity_db_1w1m": 89},
    {"name": "Car subwoofer", "role": "sub", "nominal_ohm": 2, "rms_watts": 300, "sensitivity_db_1w1m": 86}],
  "cables": {"interconnect_length_m": 5, "speaker_run_m": 5, "speaker_awg": 16},
  "bringup_accessories": {"measurement_mic": true}
}'; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  chain_json = (given)

OVERALL STATUS: FAIL

Signal chain: FAIL
  Topology                   2.1, needs 3 channels; the DAC has 2, the amplifiers 3
  Compatible                 NO
  Amplifier                  Stereo amplifier: input level 1.43 times its sensitivity, adapter none
  Amplifier                  Subwoofer amplifier: input level 1.43 times its sensitivity, adapter
                             none
  Speaker                    Left main (main): 8 ohm on Stereo amplifier, 100 W, 1.25 times its
                             rating
  Speaker                    Right main (main): 8 ohm on Stereo amplifier, 100 W, 1.25 times its
                             rating
  Speaker                    Car subwoofer (sub): 2 ohm on Subwoofer amplifier, 300 W, 1.00 times
                             its rating
  Speaker cable              5 m of AWG 16, worst loss -0.55 dB, recommended AWG 14
  Highest level              101.2 dB at 3 m, limited by the role sub
  Not checked                tweeter_protection: No tweeter is driven directly by an amplifier
                             channel.
  Not checked                electrical_safety: It is not stated whether the circuit has
                             ground-fault protection.
  Audit                      ok (audit status warn)

BOM budget: PASS
  Category                    Items      Cost USD    Share
  host_dac                        2        220.00   18.6 %
  amplification                   2        280.00   23.7 %
  speakers                        2        450.00   38.1 %
  cables_wiring                   1         70.00    5.9 %
  measurement_calibration         1         80.00    6.8 %
  acoustic_treatment              1         80.00    6.8 %
  Verdict                    within_budget
  Total cost                 1180.00 USD (1100.00 required, 80.00 optional)
  Budget                     1250.00 USD, cost against budget -70.00 USD (-5.6 %)
  Not checked                tweeter_protection: 2.1 does not drive tweeters directly.
  Audit                      ok (audit status pass)
... (trimmed)
Findings:
  - FAIL  Signal chain: The DAC has 2 channels, but 2.1 needs 3.
  - FAIL  Signal chain: Car subwoofer: 2 ohm is below the minimum load of 4 ohm of Subwoofer
    amplifier.
  - WARN  Signal chain: 5 m of unbalanced interconnect pick up interference from tools and motors in
    a garage.
  - WARN  Signal chain: 5 m of AWG 16 lose 0.55 dB at 2 ohm; the target is below 0.5 dB.

Recommendations:
  - Signal chain: Use a DAC with at least 3 output channels.
  - Signal chain: Do not connect a speaker below the minimum load of its amplifier: use an amplifier
    rated for it or a speaker of a higher impedance.
  - Signal chain: Keep unbalanced interconnects to 3 m or less, or use balanced gear and cables from
    end to end.
  - Signal chain: Use AWG 14 or thicker speaker cable.
  - Signal chain: Check that the garage circuit has ground-fault protection (GFCI).
  - Maintenance schedule: Nothing is due. Keep the GFCI test monthly, and the backups outside the
    audio host.
  - Acoustic drift: Keep the baseline, and repeat the checkup when the maintenance schedule asks for
    it.
... (trimmed)
exit status: 1
```

- **Two failures**: a DAC without an output for the sub, and a load that can damage the amplifier.
- **`Not checked` for the GFCI**, because this chain does not state it. The planner still asks you to look.
- **The budget passes, with a 4-channel DAC on its list.** The list is not compared with the chain, so keep both up to date.

### No GFCI and no microphone: WARN

```sh
python3 examples/maintenance-bom/plan_garage_build.py --no-gfci-circuit --no-measurement-mic; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  measurement_mic = False
  gfci_circuit = False

OVERALL STATUS: WARN
... (trimmed)
Findings:
  - WARN  Signal chain: No measurement microphone is stated; DSP calibration needs one.
  - WARN  Signal chain: The circuit has no ground-fault protection, which a garage needs.
... (trimmed)
exit status: 0
```

The budget still passes, because the microphone is on its list. **A garage without ground-fault protection is only a `WARN` here. Treat it as a
stop**, and call an electrician before you switch anything on.

### A single date for a new schedule: FAIL

`tight-budget-warn` has no schedule. One date adds one, and the four other tasks then have no record:

```sh
python3 examples/maintenance-bom/plan_garage_build.py --preset tight-budget-warn --days-since-gfci-test 5; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  days_since_gfci_test = 5

OVERALL STATUS: FAIL
... (trimmed)
Maintenance schedule: FAIL
  Task                         Days since  Interval  State
  config_backup                 no record        90  due_now (safety)
  terminal_check                no record       180  due_now
  amp_dust_clean                no record       180  due_now
  baseline_sweep                no record       365  due_now
  gfci_test                             5        30  up_to_date (safety)
  Environment                conditioned
  Verdict                    safety_task_due (severity action_required)
  Audit                      ok (audit status warn)
... (trimmed)
Findings:
  - WARN  BOM budget: The cost of 1140.00 USD is 140.00 USD over the budget.
  - FAIL  Maintenance schedule: The backup of the configuration has no record, so it counts as due
    now.
  - WARN  Maintenance schedule: The check of the terminals has no record, so it counts as due now.
  - WARN  Maintenance schedule: The cleaning of the amplifier has no record, so it counts as due
    now.
  - WARN  Maintenance schedule: The baseline sweep has no record, so it counts as due now.
... (trimmed)
exit status: 1
```

It is the missing backup that fails, not the GFCI test. Give all five `--days-since-...` options, and `--environment-class` too: without it,
the garage counts as `conditioned`, which has the longest intervals.

### Invalid input: exit status 2

One line on stderr, and no report:

```sh
python3 examples/maintenance-bom/plan_garage_build.py --budget-usd nan; echo "exit status: $?"
python3 examples/maintenance-bom/plan_garage_build.py --chain-json '{"topology": "2.1"'; echo "exit status: $?"
python3 examples/maintenance-bom/plan_garage_build.py --items-json '[{"category": "shipping", "name": "Parcel", "qty": 1, "unit_price_usd": 60}]'; echo "exit status: $?"
python3 examples/maintenance-bom/plan_garage_build.py --preset overdue-dusty-shop-fail --budget-usd 500; echo "exit status: $?"
```

```text
error: argument --budget-usd: 'nan' is not a finite number
exit status: 2
error: --chain-json: not valid JSON
exit status: 2
error: bom budget: items[0].category: must be one of host_dac, amplification, speakers, cables_wiring, measurement_calibration, acoustic_treatment
exit status: 2
error: --budget-usd: the preset overdue-dusty-shop-fail has no bom budget; add one with --items-json or --items-file
exit status: 2
```

The last one is refused because that preset has no parts list to compare with a budget.

## All options

```sh
COLUMNS=80 python3 examples/maintenance-bom/plan_garage_build.py --help
```

```text
usage: plan_garage_build.py [-h]
                            [--preset {starter-2p1-garage,biamp-dual-sub-workshop,overdue-dusty-shop-fail,tight-budget-warn}]
                            [--list-presets] [--json]
                            [--topology {2.0,2.1,biamp,biamp_sub}]
                            [--measurement-mic | --no-measurement-mic]
                            [--tweeter-protection-cap | --no-tweeter-protection-cap]
                            [--chain-json JSON | --chain-file PATH]
                            [--items-json JSON | --items-file PATH]
                            [--distance-m M] [--f-protect-hz HZ]
                            [--interconnect-m M] [--speaker-run-m M]
                            [--speaker-awg AWG] [--tweeter-cap-uf UF]
                            [--budget-usd USD] [--days-since-gfci-test DAYS]
                            [--days-since-config-backup DAYS]
                            [--days-since-terminal-check DAYS]
                            [--days-since-amp-dust-clean DAYS]
                            [--days-since-baseline-sweep DAYS]
                            [--gfci-circuit | --no-gfci-circuit]
                            [--environment-class {conditioned,unconditioned_mild,unconditioned_dusty_humid}]
                            [--baseline-json JSON] [--current-json JSON]

Plan a garage audio build: signal chain, budget, maintenance schedule and acoustic drift.
Read-only: plays no sound, writes no file, buys nothing and applies nothing.

options:
  -h, --help            show this help message and exit
  --preset {starter-2p1-garage,biamp-dual-sub-workshop,overdue-dusty-shop-fail,tight-budget-warn}
                        the starting values (default: starter-2p1-garage)
  --list-presets        list the presets and exit
  --json                print JSON with all advisor inputs, results and audits

signal chain and budget together:
  --topology {2.0,2.1,biamp,biamp_sub}
                        of the signal chain and of the budget
  --measurement-mic, --no-measurement-mic
                        whether a measurement microphone is there. In the
                        budget, one in the list still counts
  --tweeter-protection-cap, --no-tweeter-protection-cap
                        whether tweeter protection capacitors are there
                        without being in the list; the signal chain needs
                        their value by --tweeter-cap-uf. With --no- none
                        counts anywhere

signal chain:
  --chain-json JSON     another signal chain: an object with the fields of
                        validate_signal_chain in garage_audio/bom_advisor.py
  --chain-file PATH     the same from a file
  --distance-m M        speakers to the listener, 0.5 to 30
  --f-protect-hz HZ     corner that the tweeter protection capacitor should
                        have, 100 to 20000
  --interconnect-m M    DAC to the amplifiers, 0 to 100
  --speaker-run-m M     amplifier to the speaker, one way, 0 to 100
  --speaker-awg AWG     gauge of the speaker cable, a whole number, 4 to 24
  --tweeter-cap-uf UF   capacitor in series with every tweeter, 0.1 to 1000
  --gfci-circuit, --no-gfci-circuit
                        whether the circuit has ground-fault protection

BOM budget:
  --items-json JSON     another bill of materials: a list of objects with
                        category, name, qty, unit_price_usd and optionally
                        required. Categories: host_dac, amplification,
                        speakers, cables_wiring, measurement_calibration,
                        acoustic_treatment
  --items-file PATH     the same from a file
  --budget-usd USD      the budget, 1 to 10000000

maintenance schedule:
  a task without a date counts as due now

  --days-since-gfci-test DAYS
                        GFCI outlet test, 0 to 36500
  --days-since-config-backup DAYS
                        backup of the configuration, 0 to 36500
  --days-since-terminal-check DAYS
                        check of the speaker terminals, 0 to 36500
  --days-since-amp-dust-clean DAYS
                        cleaning of the amplifier, 0 to 36500
  --days-since-baseline-sweep DAYS
                        baseline sweep, 0 to 36500
  --environment-class {conditioned,unconditioned_mild,unconditioned_dusty_humid}
                        climate of the garage, which shortens the intervals

acoustic drift:
  --baseline-json JSON  the checkup to compare with: an object with some of
                        spl_db, thd_pct, noise_floor_dbfs, channel_balance_db,
                        crossover_phase_shift_deg and usb_xruns_per_hour
  --current-json JSON   the checkup of today, with the same fields

presets (made-up example values, neither measurements nor offers):
  starter-2p1-garage: A modest 2.1 garage rig, within its budget and with its maintenance up to
      date.
  biamp-dual-sub-workshop: An active bi-amp woodshop rig with two subwoofers. It fits and is paid
      for, but the dust needs attention soon.
  overdue-dusty-shop-fail: A dusty, humid shop whose safety tasks are overdue and whose sound
      drifted badly. Shown because it fails.
  tight-budget-warn: A 2.1 build that is over its budget until optional items are dropped. Shown
      because it warns.

exit status:
  0  PASS or WARN
  1  FAIL
  2  invalid input
```

## Use it in a script

The exit status hides a warning. Read the fields:

```sh
PYTHONPATH=. python3 -B - <<'PY'
import json
import subprocess

run = subprocess.run(['python3', 'examples/maintenance-bom/plan_garage_build.py', '--json', '--preset', 'tight-budget-warn'],
                     capture_output=True, text=True)
report = json.loads(run.stdout)
print(run.returncode, report['status'], report['section_status'])
budget = report['bom_budget']['result']
print(budget['verdict'], budget['total_cost_usd'], budget['cost_after_drops_usd'])
for item in budget['drop_candidates']:
    print('could wait:', item['name'], item['cost_usd'])
for finding in report['findings']:
    print(finding['section'], finding['status'], finding['message'])
print('audits ok:', report['audits_ok'], '- applied:', report['applied'])
PY
```

```text
0 WARN {'signal_chain': 'PASS', 'bom_budget': 'WARN', 'maintenance_schedule': 'SKIPPED', 'acoustic_drift': 'SKIPPED'}
over_budget_optional 1140.0 990.0
could wait: Absorber panel 120.0
could wait: Cable channel for the wall 30.0
bom_budget WARN The cost of 1140.00 USD is 140.00 USD over the budget.
audits ok: True - applied: False
```

An exit status of 2 has no JSON, so check it before you parse. **The JSON contains your whole parts list and all prices.** Look at it before
you share it.

### Use it from Python

The advisors work without the planner. This one asks what is due, from dates in a log of your own:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from datetime import date

from garage_audio.maintenance_advisor import audit_maintenance_plan, plan_maintenance_schedule

today = date(2026, 10, 1)       # date.today() in real use
done = {'gfci_test': date(2026, 9, 8), 'config_backup': date(2026, 7, 20), 'terminal_check': date(2026, 6, 20),
        'amp_dust_clean': date(2026, 9, 1), 'baseline_sweep': date(2026, 4, 12)}
payload = {f'days_since_{task}': (today - day).days for task, day in done.items()}
payload['environment_class'] = 'unconditioned_dusty_humid'

plan = plan_maintenance_schedule(payload)
print(plan['verdict'], plan['severity'])
for state in ('due_now', 'due_soon'):
    for row in plan[state]:
        print(state, row['task'], row['days_since'], 'of', row['interval_days'])
print('audit ok:', audit_maintenance_plan({'inputs': payload, 'result': plan})['ok'])
PY
```

```text
maintenance_due warn
due_now terminal_check 103.0 of 90.0
due_soon config_backup 73.0 of 90.0
due_soon baseline_sweep 172.0 of 182.5
audit ok: True
```

`validate_signal_chain`, `evaluate_bom_budget` and `audit_bom_plan` work in the same way: see the
[BOM advisor](../bom-advisor.md#from-python), which also has a [command line](../bom-advisor.md#command-line). The maintenance advisor has none.

## Checklist

**Before you order**

- [ ] Write down the last stage of the system first, and buy the DAC for it.
- [ ] Put in the ratings from the data sheets: RMS power, minimum load, input sensitivity.
- [ ] List everything: microphone, stand, cable, interconnects, capacitors, connectors, tax and shipping.
- [ ] Mark only what may really wait as `"required": false`.
- [ ] Compare the parts list with the signal chain by hand, line by line.
- [ ] No finding is left that you cannot explain, even at exit status 0.

**Before the first power-up**

- [ ] The GFCI trips and resets.
- [ ] A capacitor is in series with every directly driven tweeter, and the high-pass is in the DSP.
- [ ] The [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist) is done.
- [ ] After setup: a baseline sweep, a photo of the microphone position, and a backup outside the audio host.

**All year**

- [ ] The GFCI test every four weeks.
- [ ] Vents, filters, terminals and the backup every 12 weeks, and the vents more often with sawdust.
- [ ] A new sweep before its interval ends, compared with the old baseline.
- [ ] Every date written down.

## Limitations

**All four sections**

- **Only stated values are judged.** Nothing is bought, looked up, measured or changed. Peak watts sold as RMS, an old price or a wrong date
  gives a wrong answer with a clean audit.
- **All preset prices, ratings, dates and readings are made up.** What you do not replace stays in the report and can pass or fail for you.
- **A `PASS` replaces neither the data sheet nor an electrician.** Mains load, fuses, heat, mounting and fire safety are not checked.

**Budget**

- **Tax and shipping count only if you list them.** There is no category for them, no price lookup and no currency conversion.
- **The list is not checked against the hardware of the signal chain.** Only their topology has to agree. A list without the second amplifier
  can pass.
- **Tweeter capacitors are recognised by their name**, and only in `cables_wiring`: `capacitor`, `cap`, `caps` or `tweeter protection`. Their
  value and number are not read from the list. One capacitor for two tweeters passes there, and so might another kind of cap.
- Anything in `measurement_calibration` counts as measuring gear, even if it is only the stand.
- The usual shares of the categories are rules of thumb. A list outside them can be right for you.

**Signal chain**

- **Two subwoofers are only partly covered.** `biamp_sub` has one subwoofer output. The planner checks an amplifier channel for each listed
  sub and adds up their level, but it counts only one DAC channel for them, and judges neither delay nor level between the two.
- One cable length and gauge counts for all speakers, one interconnect length for all amplifiers, and one capacitor value for all tweeters.
- Impedance is treated as a plain resistance. Speakers in parallel or in series on one channel cannot be described: use
  [amplifier matching](amp-matching-and-speaker-load.md).
- The highest level counts only the distance: no room, cable loss or compression.

**Maintenance and drift**

- **A missing date counts as due now.** So one `--days-since-...` option on a preset without a schedule fails, unless the GFCI
  test and the backup both have a recent date.
- **The intervals are rules of thumb**, and only three climates are known. The manual of a device comes first, and sawdust needs shorter
  intervals. Filters, surrounds and fasteners have no task.
- **The causes of a drift are hints and not a diagnosis.** They come from fixed combinations of the metrics.
- **Only two checkups are compared.** Weather, a moved microphone or another volume looks like a drift. A metric that is missing on one side
  is not compared, which does not mean that it is fine.
- Nothing reminds you, and nothing remembers the dates.

## Run the tests

```sh
python3 -m unittest examples/maintenance-bom/test_garage_build.py
```

## Where next

- [Hardware buying guide](hardware-buying-guide.md): what to look for in every part on the list
- [Garage build blueprints](garage-build-blueprints.md): five whole systems to copy, with power and room checks
- [Hardware wiring and safety](hardware-wiring-and-safety.md): from the parcel to the first sound
- [Active bi-amp guide](active-biamp-guide.md): crossover, capacitor and channel map
- [Power, grounding and rack safety](power-and-rack-safety.md): the breaker, heat and dust filters
- [Measurement microphone and sweep QA](measurement-mic-and-sweep-qa.md): a baseline that is worth comparing
- [Seasonal maintenance and care](seasonal-maintenance-and-care.md): the whole year, with a walkthrough of each visit
- [Backup and restore](../operations/backup-restore.md): make a backup and check it
- [Zone sync, open door and climate](zone-sync-and-garage-climate-guide.md): may the equipment be switched on this morning?
- [BOM advisor](../bom-advisor.md) and [maintenance advisor](../maintenance-advisor.md): every field and limit
