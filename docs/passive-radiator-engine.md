# Passive-radiator subwoofer engine

A passive radiator (PR) is a cone without a motor. It does the work of a port: the mass of the cone resonates with the air in the box. It has no
chuffing and no pipe resonance, and a low tuning fits a small box. In return it has a suspension with an end, so it can bottom out. This engine
calculates the tuning, the mass to bolt on, whether the PRs are large enough, and the DSP protection that such a box must have.
The code is `garage_audio/passive_radiator_engine.py` (standard library only).

It is read-only: it plays nothing, writes nothing and applies nothing. **It calculates from the values you type in and measures nothing.**

```mermaid
flowchart LR
  A["Active driver<br/>Vd = Sd x Xmax"] --> R{"Vd_pr / Vd_active<br/>at least 2x?"}
  B["Box<br/>net volume Vb"] --> F["Tuning fb"]
  P["PR<br/>Sd, Vas, Mmp + M_add"] --> F
  P --> R
  R -- "2.0 or more: no trim for it" --> S
  R -- "1.0 to 2.0: cut-only Gain" --> S
  R -- "below 1.0" --> X["Refused, exit 2"]
  F --> S["Mandatory subsonic HPF<br/>at least max(18 Hz, 0.75 fb)"]
  S --> L["Limiter, always last"]
```

## Quickstart

Run these from the root of the checkout:

```sh
python3 -m garage_audio.passive_radiator_engine --list-presets
python3 -m garage_audio.passive_radiator_engine --all-presets
python3 -m garage_audio.passive_radiator_engine --preset compact_12in_dual_12in_pr_26hz_clean
python3 -m garage_audio.passive_radiator_engine --preset marginal_single_10in_pr_trimmed --emit-yaml
```

Your own box, with the values from the data sheets:

```sh
python3 -m garage_audio.passive_radiator_engine --vb 45 --pr-count 2 --pr-sd 480 --pr-vas 100 --pr-mmp 320 --pr-xmax 18 \
  --active-sd 480 --active-xmax 14 --amp-rms 500 --active-xmax-watts 500 --target-fb 26
```

| Option | Meaning |
|---|---|
| `--vb` | net volume in liters, without the driver, the braces and the PRs |
| `--pr-count` | 1 or 2 identical PRs |
| `--pr-sd`, `--pr-vas`, `--pr-xmax` | area in cm2, compliance volume in liters and one-way excursion in mm of **one** PR |
| `--pr-mmp`, `--pr-added-mass` | moving mass of one PR with its air load, and the mass bolted on (default 0), in grams |
| `--active-sd`, `--active-xmax` | area in cm2 and one-way excursion in mm of the active driver |
| `--amp-rms` | amplifier power in watts |
| `--active-xmax-watts` | power that takes the active driver to its Xmax near the tuning (default 300). Set it for your driver: the excursion depends on it |
| `--target-fb` | wanted tuning in Hz; the report then states the mass for it |
| `--subsonic-hpf` | subsonic high-pass in Hz (default max(18, 0.78 x fb)) |
| `--limiter` | limiter ceiling, -12.0 to -0.1 dBFS (default -1.0) |
| `--eq-boost` | extra gain, 0 dB or less. It is added to the trim |
| `--ambient-temp` | air temperature in C (default 20) |
| `--json`, `--emit-yaml` | print JSON, or only the CamillaDSP snippet |

With `--preset`, the other options replace values of the preset. If one of them moves the tuning, the high-pass of the preset is dropped for the
default, unless you give one too.

The exit status is 0 on success, also with a trim or warnings, and 2 if something is refused or an argument is wrong. A refusal prints one line on
stderr. `--all-presets` returns 0 if exactly the three `unsafe_` presets are refused.

## Presets

| Preset | fb | Vd ratio | Verdict | Trim | Subsonic |
|---|---|---|---|---|---|
| `compact_12in_dual_12in_pr_26hz_clean` | 26.01 Hz | 2.57 | `SAFE` | none | 20.50 Hz |
| `under_bench_10in_single_12in_pr_30hz_clean` | 30.00 Hz | 2.42 | `SAFE` | none | 23.40 Hz |
| `marginal_single_10in_pr_trimmed` | 27.99 Hz | 1.65 | `MARGINAL_DUAL_PR_RECOMMENDED` | -1.7 dB | 21.83 Hz |
| `deep_15in_dual_15in_pr_22hz_garage_monster` | 22.00 Hz | 2.86 | `SAFE` | none | 18.00 Hz |
| `unsafe_subsonic_below_pr_floor` | 26.01 Hz | 2.57 | refused: high-pass at 15 Hz | | |
| `unsafe_undersized_pr_bottoming` | | 0.52 | refused: ratio below 1.0 | | |
| `unsafe_positive_pr_eq_boost` | | | refused: +4 dB of EQ | | |

The numbers are made up to be typical. They are not those of a product.

## Tuning

All in SI units, for n identical PRs:

```text
c       = 331.3 * sqrt(1 + T / 273.15)            speed of sound, T in C
rho     = 101325 / (287.05 * (T + 273.15))        dry air at sea level
C_ab    = Vb / (rho * c^2)                        air spring of the box
C_ap    = n * Vas_pr / (rho * c^2)                suspensions of all PRs, in parallel
C       = C_ab * C_ap / (C_ab + C_ap)             both push the PRs back: stiffnesses add
M       = Mmp + M_add                             per PR
M_ap    = M / (n * Sd_pr^2)                       acoustic mass of all PRs
fb      = 1 / (2 * pi * sqrt(M_ap * C))           tuning of the box
C_mp    = Vas_pr / (rho * c^2 * Sd_pr^2)          mechanical compliance of one PR
f_pr    = 1 / (2 * pi * sqrt(M * C_mp))           free-air resonance of one PR, with its mass
```

- **The count does not cancel in fb.** Written out, fb^2 = rho c^2 Sd_pr^2 (n / Vb + 1 / Vas_pr) / (4 pi^2 M). Only the suspension term is
  free of n, so n cancels in f_pr but not in fb. A second PR on the same box *raises* the tuning, and each PR then needs more mass. Take away one PR of the
  compact 12 inch preset and 26.0 Hz become 20.0 Hz. Two PRs in a volume Vb tune like one PR in Vb / 2.
- **fb is always above f_pr**, because the box adds stiffness to the suspension. At f_pr the PR cancels the active driver: this is the notch in the
  response below the tuning.
- **The temperature does not move the tuning** in this model: rho c^2 is the same for all of it. The suspension of a real PR gets stiffer in a cold garage.

### The mass for a target

```text
M_ap    = 1 / ((2 * pi * target)^2 * C)
M_add   = M_ap * n * Sd_pr^2 - Mmp                per PR
```

`recommended_added_mass_g` counts from the bare PR, so it replaces the mass that is on it now and does not come on top. If M_add is below 0, the PR is too
heavy for the target. The engine then recommends no mass. It reports `REMOVE_MASS_OR_USE_ANOTHER_PR` with the excess in `excess_mass_g`, and
the tuning of the bare PR.

### Walkthrough: 26 Hz from 45 liters

The preset `compact_12in_dual_12in_pr_26hz_clean` has two PRs of 480 cm2, Vas 100 l and Mmp 320 g:

1. At 20 C, c = 343.2 m/s and rho = 1.204 kg/m3, so rho c^2 = 141 840 Pa.
2. C_ab = 0.045 / 141 840 = 3.173e-7 m^5/N and C_ap = 2 x 0.100 / 141 840 = 1.410e-6 m^5/N. Together C = 2.590e-7 m^5/N.
3. Without added mass the box tunes to 37.5 Hz: far too high.
4. For 26 Hz, M_ap = 1 / ((2 pi 26)^2 x 2.590e-7) = 144.7 kg/m^4.
5. Per PR that is 144.7 x 2 x 0.048^2 = 0.6667 kg. Less the 320 g of the PR, **346.7 g go on each PR**.
6. The preset has 346 g of washers and tunes to 26.01 Hz. f_pr is 11.1 Hz.

In the garage:

- Weigh the washers with the bolt and the nut, and put the **same mass on each PR**, centered, with thread locker. An off-center mass makes the cone rock.
- Mount two PRs on opposite walls, so that their forces cancel. Check the mass limit in the data sheet of the PR.
- A cone that faces up or down sags by about 9810 / (2 pi f_pr)^2 mm: 2 mm at 11 Hz. That is lost excursion, so mount heavy PRs on a vertical wall.
- Start with less mass and sweep the impedance. fb is the minimum between the two peaks. Add mass to go down.
- **Run the engine again after every change of the mass.** The high-pass belongs to the tuning.

## Displacement and excursion

```text
Vd_active = Sd * Xmax / 10                        cm3, from cm2 and mm
Vd_pr     = n * Sd_pr * Xmax_pr / 10
vd_ratio  = Vd_pr / Vd_active
```

| vd_ratio | Verdict | What happens |
|---|---|---|
| 2.0 or more | `SAFE` | no trim for the ratio |
| 1.5 to below 2.0 | `MARGINAL_DUAL_PR_RECOMMENDED` | trim; use a second or a larger PR |
| 1.0 to below 1.5 | `UNDERSIZED_PR_BOTTOMING_RISK` | trim as a stopgap; rebuild |
| below 1.0 | | refused |

At the tuning the PRs make nearly all of the sound, and the active cone hardly moves. The estimate is that they move the volume that the active driver
could, scaled by the drive:

```text
drive     = sqrt(amp_rms_watts / active_xmax_watts)
x_pr      = Vd_active / (n * Sd_pr) * 10 * drive  mm, one-way peak
trim      = min(0, 20 log10(vd_ratio / 2), 20 log10(Xmax_pr / x_pr))      rounded down to 0.1 dB
```

The trim lowers the drive until the displacement is again half of what the PRs can do, and until x_pr is within Xmax_pr. The larger of the two
cuts counts. This is a rule for sizing and not a simulation of the driver: at resonance a real PR can move further, which is what the factor of 2 is for.

## Below the tuning

Below fb the PRs move with the active cone instead of against it. The output falls by 24 dB per octave, with the notch at f_pr, and nothing holds the
active cone. So a Butterworth high-pass of 4th order is always in the snippet, also for a clean box:

- It must be at least max(18 Hz, 0.75 x fb). Anything lower is refused.
- The default is max(18 Hz, 0.78 x fb).
- Above 0.95 x fb there is a warning, as it takes away the bass that the PRs are for. That is safe.

The snippet has a Gain if there is a cut, then the high-pass, and the limiter last. It has passed the DSP linter of this project as a ported subwoofer, with
no violation and no warning. Set `channels` to the outputs of your subwoofer before you use it.

## Safety invariants

These are refused with exit status 2 and never clamped:

| What | Bound |
|---|---|
| Subsonic high-pass | at least max(18 Hz, 0.75 x fb) |
| vd_ratio | at least 1.0 |
| EQ | 0 dB or less |
| Limiter | -12.0 to -0.1 dBFS, always present and always last |
| Volumes, areas, excursions and masses | finite and above 0; only the added mass may be 0 |
| PR count | 1 or 2 |
| Tuning | 10 to 100 Hz |

`--allow-subsonic-bypass`, `--allow-positive-eq` and `--bypass-limiter` exist only to be refused.

## From Python

```python
from garage_audio import passive_radiator_engine as pr

values = {**pr.preset_values('compact_12in_dual_12in_pr_26hz_clean'), 'target_fb_hz': 24}
report = pr.analyze(values)
print(report['mass']['recommended_added_mass_g'], report['displacement']['verdict'])
print(pr.render_yaml(pr.dsp_config(values)))
```

Invalid and unsafe values raise `PassiveRadiatorError`, a `ValueError` with a stable `code`.

## What it does not know

- Losses, box leaks, stuffing and the Thiele-Small parameters of the active driver. There is no frequency response here.
- The data sheet can be off by 10 % or more for Vas and Mmp. The impedance sweep decides.
- The limiter holds peaks. It is no protection against too much average power, and it is not counted as less excursion.

## See also

- [Port velocity advisor](port-velocity-advisor.md), for a box with a port instead
- [Enclosure advisor](enclosure-advisor.md), to choose volume and tuning
- [Subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md)
