# Seasonal maintenance and care

How to keep a garage sound system reliable through sawdust, concrete dust, winter condensation and summer heat waves: what to
check, how often, and when to leave the power off. A small script turns the advice of two advisors into a 12-month calendar.

> **Status:** the climates in the script are **typical, illustrative assumptions** for the northern hemisphere, not measurements. The
> intervals and trims are rules of thumb, not manufacturer data. The index in [docs/README.md](../README.md) does not list this page yet.

| File | What it is |
|---|---|
| [`garage_care_schedule.py`](../../examples/maintenance/garage_care_schedule.py) | The script. Standard library only |
| [`test_care_schedule.py`](../../examples/maintenance/test_care_schedule.py) | Its tests |
| [Maintenance advisor](../maintenance-advisor.md) | `garage_audio.maintenance_advisor`: which task is due, and what drifted |
| [Environment advisor](../environment-advisor.md) | `garage_audio.environment_advisor`: dew point, cold, heat, dust and humidity |

## Safety first

- **Power off and unplug** before you clean anything or touch any wiring. Then wait a few minutes.
- **Never open an amplifier.** It can hold a dangerous charge, even unplugged. Clean it from outside only.
- **The data sheet and the manual come first** wherever they are stricter than this page.
- **Condensation is a lockout.** If the advisor says `power_on_allowed: false`, the system stays off and unplugged.
- **Trims are cuts only.** Never boost to make up for cold surrounds or dull treble. Keep every limiter and thermal protection active.
- **The script is read-only.** It plays nothing, writes no file and changes no setting. It also does not remind you: put the dates in
  your own calendar.

## Try it

Run every command from the root of the checkout. Without options you get the whole year for `general-shop`:

```sh
python3 examples/maintenance/garage_care_schedule.py
```

An excerpt of the output, where `...` marks lines left out:

```text
# Garage care schedule: General-purpose shop

An insulated garage without steady heating, a moderate climate and little dust.
...
- Everything done at the start of the year: verdict `up_to_date`, severity `ok`
- End of the year, after the December visit: verdict `up_to_date`, severity `ok`

Next year, count from the dates on which you really did each task.
```

| Option | Values |
|---|---|
| `--profile` | `woodworking-cold-garage`, `general-shop` (default) or `humid-coastal` |
| `--month` | 1 to 12. Without it, the whole year |
| `--format` | `markdown` (default) or `json` |

## How often

The intervals in days. Your `environment_class` decides the column: `conditioned` is a heated and cooled room, `unconditioned_mild` a garage
without steady heating but with little dust, and `unconditioned_dusty_humid` a dusty or damp one.

| Task | `conditioned` | `unconditioned_mild` | `unconditioned_dusty_humid` | From |
|---|---|---|---|---|
| GFCI outlet test | 30 | 30 | 30 | `gfci_test` |
| DSP and configuration backup | 90 | 90 | 90 | `config_backup` |
| Binding posts and cables | 180 | 135 | 90 | `terminal_check` |
| Amplifier dust cleaning | 180 | 135 | 90 | `amp_dust_clean` |
| Baseline sweep | 365 | 273.75 | 182.5 | `baseline_sweep` |
| Speaker surrounds, cones and fasteners | 180 | 180 | 180 | **Choice of the script** |
| Contact cleaning | 180 | 180 | 180 | **Choice of the script** |

No advisor has an interval for the last two. The script takes the `terminal_check` interval of a `conditioned` room for both.

A task is due soon from 80 % of its interval, and **a task without a record is due now**. The GFCI test and the backup are safety tasks.

### Dust shortens the cleaning interval

The environment advisor has its own `inspection_interval_days` for filters, fans and heatsinks. The script uses **the shorter** of this and
`amp_dust_clean`:

| `dust_class` | Not sealed, or IP rating unknown | Sealed: IP5X or better |
|---|---|---|
| `clean` | 90 | 90 |
| `woodshop` | 14 | 30 |
| `auto_bay` | 14 | 30 |
| `metalshop` | 7, and `power_on_allowed` is `false` | 30 |

- **Sawdust** clogs heatsinks, fans and filters. Cover the equipment while it is off and cold, and **take the cover off before power-on**.
- **Concrete dust** has no class of its own. The closest is `woodshop`, which cleans every 14 days, but that is a judgement of this guide.
  Cover or move the equipment before you cut, grind or drill concrete, and clean straight afterwards.
- **Metal dust conducts** and can short out electronics. Unsealed equipment does not belong in it, however often you clean.

## Cold mornings: the condensation checklist

The risky moment is not the cold night but the warm-up. A heater warms the air quickly, while the amplifier is still as cold as
the night left it. If its surface is not above the dew point of the air, water forms on it, and possibly inside it.

`evaluate_environment` compares the **coldest** of air and equipment surface with the dew point. When the dew point is below 0 degrees C, it
uses the frost point if that is higher.

| Margin above the dew or frost point | Result |
|---|---|
| 0 degrees C or less | `fail`, and `power_on_allowed` is `false` |
| Above 0 but below 3 degrees C (`DEW_MARGIN_C`) | `warn`: let the equipment warm up first |
| 3 degrees C or more | No condensation warning |

Before you switch anything on:

- [ ] Leave the system **off and unplugged**.
- [ ] Warm the garage **slowly**. A fast or unvented heater brings moisture to cold surfaces.
- [ ] Read the air temperature and the humidity near the equipment.
- [ ] Measure the surface of the coldest device. Shiny metal misleads an infrared thermometer, so measure on matt tape or use a contact probe.
- [ ] Put the readings into the check below. **Always state the surface temperature**: without it, the equipment counts as being as warm as the air.
- [ ] If `power_on_allowed` is `false`, wait until the surface is at least 3 degrees C above the dew or frost point **and** the equipment is dry
      inside and outside. Then measure again.
- [ ] Look for droplets, fog or frost on cases, plugs and cones. If you see any, wait, whatever the numbers say.
- [ ] After power-on, keep the level at least `cold_trim_db` below the usual ceiling, without heavy bass, for `warm_up_minutes`. Count from when
      the garage is above 10 degrees C.

Check your own readings. Change the first four values, and the lowest operating temperature if your data sheet states another one:

```sh
python3 -B - <<'PY'
from garage_audio.environment_advisor import evaluate_environment

report = evaluate_environment({
    'ambient_temp_c': 12, 'relative_humidity_pct': 45, 'equipment_surface_temp_c': -8,
    'surround_material': 'rubber', 'amp_min_operating_c': -10,
})
for name in ('power_on_allowed', 'dew_point_c', 'frost_point_c', 'dew_point_margin_c', 'cold_trim_db', 'warm_up_minutes'):
    print(name, report[name])
for text in report['violations'] + report['warnings']:
    print('*', text)
PY
```

```text
power_on_allowed False
dew_point_c 0.418504
frost_point_c None
dew_point_margin_c -8.418504
cold_trim_db -9.0
warm_up_minutes 46.0
* Condensation: the coldest surface, at -8.0 degrees C, is not above the dew point of 0.4 degrees C. Do not switch the equipment on.
* At -8 degrees C the surrounds are stiff.
```

- **`warm_up_minutes` is not a waiting time for condensation.** It is for stiff surrounds, and it applies only once power-on is allowed.
  In a damp garage it can be 0 while the equipment must still stay off.
- The cold trim starts below 10 degrees C. Foam and cloth surrounds get a smaller cut than rubber.
- Below `amp_min_operating_c` the check fails too, even without condensation.

A cabinet or amplifier brought in from a cold car has the same problem. Give it the same time.

## Inspection walkthrough

For the full visit, twice a year. Shut the system down cleanly, switch it off, **unplug it** and wait a few minutes. Take photos of the
wiring before you loosen anything.

### 1. Speakers

Do this in a garage above 10 degrees C, because cold surrounds are stiff.

- [ ] **Surrounds:** look all the way round for cracks, tears, sticky or crumbling foam, and glue that lets go.
- [ ] **Cones and dust caps:** look for dents, holes, damp spots and loose edges. Remove dust with a soft, dry brush. Do not touch tweeter domes.
- [ ] **Fasteners:** snug loose driver screws by hand, crosswise. Too much force strips the wood or bends the frame. Check stands and wall
      mounts too.
- [ ] **Ports:** remove sawdust, insects and nests.

Do not play a speaker with a torn surround or a cone that rubs. Repair it first.

### 2. Binding posts and cables

- [ ] Pull gently on every speaker cable, at the amplifier and at the speaker. Nothing may move.
- [ ] Look for green or dull metal, stray strands and insulation that was pinched, melted or gnawed.
- [ ] Clean oxidized plugs and posts with a residue-free contact cleaner **on a cloth**, as its label says. Do not spray it into a device.
- [ ] Ventilate, keep flames and heaters away, and let everything **dry fully** before you plug in again.
- [ ] Reconnect one cable at a time and compare with your photos: same channel, same polarity.

If wiring was changed, do the [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist) before you play anything.

### 3. Amplifier and rack

- [ ] Vacuum the vents, fan grilles and outside heatsink fins with a soft brush. Hold fan blades still while you clean them.
- [ ] Wash or replace the filters, as their maker says. Put them back **dry**.
- [ ] Look for scorch marks, a burnt smell or bulging parts. If you find any, leave the device unplugged and have it repaired.
- [ ] Remove dust covers, boxes and rags from the vents before power-on.

### 4. GFCI outlet

This is the one step that needs power at the outlet. Do it with the audio system shut down, because the test cuts the power.

- [ ] Press **TEST**. The outlet must go dead. Check it with a lamp.
- [ ] Press **RESET**. The lamp must come on again.
- [ ] If it does not trip or does not reset, **stop using the outlet and call an electrician**. Never bypass a GFCI.

### 5. Configuration backup

A backup holds the crossover and limiter settings that protect the speakers. One that nobody has checked is only a hope.

- [ ] Make a backup and check it with `garage-audio backup verify`: see [backup and restore](../operations/backup-restore.md).
- [ ] Confirm that the crossover and limiter settings are in it. Read the list of skipped files, because unreadable policies are left out.
- [ ] Keep a copy **outside the audio host**, in a private place. The archive is not encrypted.

### 6. Listen and compare

- [ ] Power up with the amplifiers last and turned down. Check each channel with a quiet signal.
- [ ] When the baseline sweep is due, repeat it at a low level, with the microphone in the same position and the garage and speakers warm.
- [ ] Compare it with the baseline. [Acoustic drift](../maintenance-advisor.md#acoustic-drift) says which change matters and what the likely
      cause is.
- [ ] Write down the date of every task.

## Summer heat and rack airflow

Heat takes away the reserve of the amplifier. The advisor starts to hold it back above 30 degrees C. For the default limit of
40 degrees C (`amp_max_ambient_c`; take yours from the data sheet):

| Air in degrees C | `thermal_derating_factor` | `thermal_trim_db` | Result |
|---|---|---|---|
| 30 | 1.0 | 0 | `pass` |
| 32 | 0.8 | -0.969 | `warn` |
| 34 | 0.6 | -2.218 | `warn` |
| 36 | 0.4 | -3.979 | `warn` |
| 38 | 0.2 | -6.99 | `warn` |
| 40 | 0.0 | -20 | `warn` |
| Above 40 | 0.0 | -20 | `fail`: keep the amplifier off until the garage has cooled down |

Use the temperature **where the amplifier takes in its air**. Inside a closed rack that is hotter than the garage.

The space around heatsinks and vents (`ventilation_clearance_cm`) counts as well. In a garage above 30 degrees C:

| Clearance | Result |
|---|---|
| 10 cm or more | No clearance warning |
| 5 cm to below 10 cm | `warn` |
| Below 5 cm | `fail`, and `power_on_allowed` is `false` |

In a cooler garage, less than 10 cm gives only advice, not a warning. Fix it then, before the first heat wave.

During a heat wave:

- [ ] Check that the vents are free, the fans turn and the rack lets the warm air out.
- [ ] Clean the filters first. A dirty filter lets less air through.
- [ ] Lower the output by at least `thermal_trim_db` and let the amplifier rest between loud passages.
- [ ] Plan breaks if you play more than 8 hours a day.
- [ ] Keep the rack out of direct sun and away from the exhaust of a compressor or freezer.

To size fans and filters, use the [rack thermal advisor](../rack-thermal-advisor.md#dust-filters).

## Humid and coastal garages

A relative humidity **above 80 %** gives a warning: it corrodes contacts and circuit boards. Exactly 80 % does not. Salt in the air makes it worse,
but the advisor does not calculate that.

- [ ] Read a hygrometer next to the equipment, not at the door.
- [ ] Use a dehumidifier, or store the equipment dry.
- [ ] Do not open the door to a warm, damp day while the equipment is still cold.
- [ ] Look at binding posts and plugs every 90 days, and clean them **before** they turn green.
- [ ] If one side gets weaker, suspect an oxidized contact first. See [likely causes](../maintenance-advisor.md#likely-causes).

The other end matters too: below 20 % the advisor warns of static discharge. Touch a grounded surface before you handle cables.

## The three profiles

Every profile has the GFCI test each month, the backup in March, June, September and December, and the speaker inspection and the contact care in
June and December. The rest differs:

| | `woodworking-cold-garage` | `general-shop` | `humid-coastal` |
|---|---|---|---|
| `environment_class` | `unconditioned_dusty_humid` | `unconditioned_mild` | `unconditioned_dusty_humid` |
| `dust_class` | `woodshop` | `clean` | `clean` |
| Warm-up check | January to April, October to December | January to March, November, December | January to March, November, December |
| **Power-on not allowed** in the assumed climate | January to March, November, December | Never | January, December |
| Rack airflow check | July, August | June to August | June to September |
| Humidity control | Never | Never | January to May, October to December |
| Dust, filters and heatsinks | Every 14 days | March, June, September, December | March, June, September, December |
| Binding posts and cables | March, June, September, December | April, August, December | March, June, September, December |
| Baseline sweep | June, December | September | June, December |
| Deepest trim | -9 dB in January | -3.5 dB in January | -1.549 dB in July and August |

- **Woodworking in a cold garage:** sawdust and condensation set the pace. Dust never stops, so the cleaning runs all year.
- **General shop:** the calmest one, but its hottest month still leaves only 60 % of the thermal headroom.
- **Humid and coastal:** hardly any trims, but damp air. In December the trim and the warm-up time are 0, and the equipment must
  still stay off because of condensation.

**How the calendar counts:** everything was done at the start of the year, there is one visit at the end of each month, and a month has 30 days.
A task comes at the last visit that is still within its interval, so 135 days become every 4 months. An interval below 30 days repeats within
the month. Next year, count from the dates on which you really did each task.

If your garage is different, copy the closest profile in a copy of the script outside the repository, or check single days with your own readings as
[above](#cold-mornings-the-condensation-checklist). In the southern hemisphere, move the months by six.

## More examples

### A cold workshop, all year

```sh
python3 examples/maintenance/garage_care_schedule.py --profile woodworking-cold-garage
```

An excerpt, the first four months of the calendar:

```text
| Month | Air C / RH % | Surface C | Dew point C | Margin C | Status | Power-on | Trim dB | Warm-up min | Tasks |
|---|---|---|---|---|---|---|---|---|---|
| January | 12 / 45 | -8 | 0.4 | -8.4 | fail | no | -9 | 46 | warm_up_check, gfci_test, dust_clean |
| February | 12 / 45 | -6 | 0.4 | -6.4 | fail | no | -8 | 42 | warm_up_check, gfci_test, dust_clean |
| March | 13 / 50 | 1 | 2.8 | -1.8 | fail | no | -4.5 | 28 | warm_up_check, gfci_test, config_backup, dust_clean, terminal_check |
| April | 14 / 55 | 6 | 5.1 | +0.9 | warn | yes | -2 | 18 | warm_up_check, gfci_test, dust_clean |
```

### January at the coast

```sh
python3 examples/maintenance/garage_care_schedule.py --profile humid-coastal --month 1
```

An excerpt:

```text
- Dew point 10.4 C, margin -1.4 C; status `fail`; power-on allowed: no
- Trim -0.5 dB (cold -0.5, heat 0); warm-up 12 min; thermal headroom 100 %
- Maintenance before this visit: verdict `safety_task_due`, severity `action_required` (due now: gfci_test)
...
- Keep the equipment off and unplugged until it has warmed up to at least 3 degrees C above the dew point and is dry inside and outside.
- Hold the level at least 0.5 dB below the usual ceiling and keep heavy bass out for 12 minutes of warm-up, counted from when the garage is above 10 degrees C.
- Use a dehumidifier, or store the equipment dry.
```

`safety_task_due` is **expected** at every visit: the GFCI test has an interval of 30 days, and the last one was 30 days ago.

### July as JSON

For a script or an agent. `--month` shortens only `months`; the intervals and the comparison of the seasons stay.

```sh
python3 examples/maintenance/garage_care_schedule.py --profile general-shop --format json --month 7
```

An excerpt:

```text
      "environment": {
        "status": "warn",
        "power_on_allowed": true,
...
        "thermal_derating_factor": 0.6,
        "thermal_trim_db": -2.218,
        "recommended_trim_db": -2.218,
        "inspection_interval_days": 90,
        "warnings": [
          "At 34 degrees C the heatsink has 60 % of its thermal headroom."
        ],
```

### Wrong options

The exit status is 0 on success and 2 for a wrong option, with the error on standard error:

```text
$ python3 examples/maintenance/garage_care_schedule.py --month 13
usage: garage_care_schedule.py [-h]
                               [--profile {woodworking-cold-garage,general-shop,humid-coastal}]
                               [--format {markdown,json}] [--month N]
garage_care_schedule.py: error: argument --month: '13' is not a month from 1 to 12
```

**Exit status 0 does not mean that you may switch on.** It is 0 for a month with `power-on allowed: no` too. A script must read
`power_on_allowed`.

## Run the tests

```sh
python3 -m unittest examples/maintenance/test_care_schedule.py
```

The end of the output, where the dots and the time are left out:

```text
Ran 56 tests
OK
```

With the name of every test:

```sh
python3 -m unittest examples/maintenance/test_care_schedule.py -v
```

## Where next

- [Maintenance advisor](../maintenance-advisor.md): what is due from your own dates, and what drifted since the baseline
- [Environment advisor](../environment-advisor.md): every formula, threshold and limitation
- [Rack thermal advisor](../rack-thermal-advisor.md): heat load, fans and filters
- [Power and grounding advisor](../power-grounding-advisor.md): circuits, GFCI and the order of switching on
- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md)
- [Everyday operations](everyday-operations.md): after a power cut, a full disk or a DAC that was switched off
