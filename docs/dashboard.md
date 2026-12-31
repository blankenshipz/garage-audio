# Private dashboard: use and deployment

## Using the dashboard

Open the address of your installation, for example `http://192.0.2.10:8098` on the same trusted
LAN. Without the access token you can look and stop the speakers; press **Unlock for changes** and
enter the token to do more ([view-only and operator sessions](#view-only-and-operator-sessions)).

- [Tour of the pages](#page-layout): what each page is for
- [Now playing](#now-playing): track, transport, source volume, mute and Up next
- [Sound](#sound-listening-presets-and-ab-compare): listening presets, saved profiles and A/B compare
- [Speaker layout and crossover](#speaker-layout-and-crossover): stereo, one or two subs, bi-amp
- [Measurement report viewer](#measurement-report-viewer): response and target, decay, distortion
- [Acoustic history and drift](#acoustic-history-and-drift): saved measurements, before/after and room drift
- [Target curves and audit report](#target-curves-cut-only-auto-peq-and-share-safe-audit-report): reference curves, cut-only filter preview and a report you can share
- [Room placement and crossover workbench](#room-modes-sbir-placement-and-bi-amp-crossover-workbench): room modes, boundary nulls, bi-amp crossover and subwoofer delay
- [Room decay and subwoofer alignment](#rt60-room-decay-treatment-and-multi-subwoofer-alignment): RT60 against a target, what to treat, and 2 to 4 subwoofers for 1 to 6 seats
- [Loudness, headroom and quiet hours](#cut-only-loudness-safe-spl-headroom-quiet-hours-and-sleep-timer): cut-only loudness for low volumes, a safe SPL budget, quiet hours and a sleep timer
- [Zone sync and gain staging](#multi-zone-sync-alignment-hardware-gain-staging-and-dac-channel-matrix): line up 2 to 16 zones, match a DAC to an amplifier, and lay out the DAC channels
- [Chat](#chat): ask the on-platform agent, once a provider is configured

The rest of this page is for the person who runs the server: [releases](#release-preparation),
[access and state](#access-and-state) and [rollback](#rollback-and-proof).

## About this deployment

This dashboard is a separate service, not a replacement for Music Assistant (MA).
No paid inference or public publishing is required. Existing MA Compose and its
staging workflow remain unchanged. Do not use `scripts/stage` for dashboard-only
updates: it intentionally stops MA for a backup.

## Release preparation

Entrypoints are `garage_audio.webserver` and `garage_audio.mcp_server`;
`GARAGE_APP_STATE`, `GARAGE_APP_TOKEN_FILE` and `GARAGE_APP_URL` match current code.
`GARAGE_APP_BIND=0.0.0.0` enables the explicitly supported container bind option;
published access is restricted to loopback and the explicitly authorized private
LAN IPv4 address `192.0.2.10`, both port 8098. Accepted Host/Origin authorities
are an exact list, here `127.0.0.1:8098`, `localhost:8098` and `192.0.2.10:8098`
(see [Tailscale, hostnames and HTTPS](#tailscale-hostnames-and-https)). The
MA adapter honors `MA_URL` for service-network access. Do not pass
`--contract-confirmed` until final app tests/review, exact LAN authority support,
and MCP dependency lock complete. Never substitute wildcard CORS/hosts or bind the
published port to `0.0.0.0`/IPv6. No firewall/router/SSH changes are needed or authorized.
Verified linux/amd64 base image selection: `python:3.13-slim-bookworm@sha256:f040863673aea2570c3ff6a5c3fb4c673a016cbc5375005ad145915922b6b78a`
(manifest version 3.13.16). Python >=3.13 is required by preserved MA client 1.6.0;
do not use the earlier preparatory Python 3.12 selection.

1. Pause all package-input writers and reconcile required docs/tests.
2. Run `python3 scripts/dashboard-stage --freeze --writers-frozen`. This includes uncommitted app
   files, required documentation/tests and `research/` without committing them;
   returns a private receipt directory and archive
   digest. The archive and inventory are immutable candidate inputs. Changes to
   working files afterward do not change that archive and require a new freeze.
3. Retain full test/build stdout, stderr and exit status outside the release against
   that digest. Do not write gate narration into frozen package inputs.
4. Only after contract confirmation and writer freeze, run:

   ```sh
   python3 scripts/dashboard-stage --deploy RECEIPT_DIRECTORY \
     --expected-digest SHA256 --base-image python@sha256:VERIFIED_DIGEST \
     --writers-frozen --contract-confirmed
   ```

The script builds before activating; changes only the dedicated dashboard service;
never restarts MA/scanner or installs native audio. Build/activation receipts stay
in the private receipt directory. Base image must be digest-pinned; built image ID
and candidate digest are recorded. Release paths are content-addressed under
`<install-root>/dashboard-releases/`.

## Access and state

```sh
ssh -N -L 8098:127.0.0.1:8098 <user>@<audio-host>
sh scripts/dashboard-status
```

For a phone on the same trusted home Wi-Fi, open **`http://192.0.2.10:8098`**;
no phone SSH tunnel is required. Local tunneled access remains
`http://127.0.0.1:8098`, and MCP still uses its loopback HTTP route inside the container.
LAN HTTP is **not encrypted**: tokens/cookies can be observed by a malicious LAN
participant. Use only the trusted home LAN; prefer the SSH tunnel where practical.
Do not forward this port publicly or use untrusted/guest Wi-Fi.

### View-only and operator sessions

| | View only (`viewer`) | Operator (`automation`) |
|---|---|---|
| How it starts | Opening the trusted-LAN address | Entering the access token |
| `can_mutate` | `false` | `true` |
| Can do | Read every page, Stop, Pause, log out, connect Music Assistant | Everything except connecting Music Assistant |
| Cannot do | Change configuration, run measurements, save profiles or rooms (`403 operator_session_required`) | Approve sound, or write an approval record for a hardware change |

`GARAGE_TRUSTED_LAN_AUTHORITY=192.0.2.10:8098` selects trusted-LAN mode. Only that
one literal RFC1918 `host:port` opens a view-only session without a token, on GET
`/api/session`. Anyone on that network can read ordinary room, photo and status
data and can stop the speakers. The API also answers `playback.status` (Music Assistant
player names and availability), `playback.queue` (item names in the garage player's queue) and
`setup.config.get` for such a session. The two playback reads work only where the dashboard has
`MA_TOKEN_FILE`, which `compose.dashboard-enrollment.yaml` sets; the queue also needs
`GARAGE_MA_PLAYER_ID`. The full list is `VIEWER_READ_OPERATIONS` in `garage_audio/application.py`.

To change something from the LAN page, press **Unlock for changes** and enter the
token. **Lock changes** returns to view only. Connecting Music Assistant is accepted
only from the view-only LAN session, so do that before unlocking. Operator access
is enough to change the hardware configuration with [**Apply now**](#apply-a-change), unless the owner's
tuning policy forbids it. It cannot write the optional approval record; a person does that on the audio host.

Every POST needs the session's CSRF token and an exact Origin and Host. Requests
marked cross-site are refused.

### Host checks and their limit on Docker

A trusted-LAN session needs the exact LAN `Host`. Where the server can see the
address a connection arrived on, that must match too, so a local process on
loopback cannot claim the LAN Host.

**Docker hides this.** With the usual `0.0.0.0` bind inside a container, the loopback
and LAN ports both arrive on the bridge address and look the same. A process on the
Docker host can therefore still claim the LAN Host. It gets a view-only session and
nothing more, which is why LAN sessions cannot change settings.

### Login throttling and session limits

- Four wrong tokens from one address are free. After that each failure adds a delay
  that doubles from 2 seconds up to 60.
- 60 failures in a minute from all addresses together pause every login, including a
  correct one. Existing sessions keep working.
- A paused login returns `429 login_throttled` with `Retry-After`. The token is not
  checked, and the page shows how long to wait.
- Behind a reverse proxy or Docker NAT, clients can share one address and so share
  one delay.
- Sessions last one hour, and at most 128 exist. A new token login at the limit
  removes the session closest to expiry. A new LAN visitor never removes anyone: it
  gets `429 session_limit`, as it does above 60 new LAN sessions a minute.
- Restarting the dashboard ends all sessions.

### Health check

`GET` or `HEAD /healthz` returns `200 {"ok":true}` without a session. It only says the
web server answers; it reports nothing about audio. It still needs an accepted
`Host`, so a probe must use one, such as `http://127.0.0.1:8098/healthz`.

### Tailscale, hostnames and HTTPS

`GARAGE_APP_AUTHORITIES` is a comma-separated list of the exact `host:port` values
browsers may use. Each is one of: `localhost` or `127.0.0.1`, an RFC1918 address, a
Tailscale address in `100.64.0.0/10`, or a lowercase DNS name. There are no wildcards.
Tailscale addresses and names always need the token; they never open a view-only
session by themselves.

`GARAGE_APP_HTTPS_AUTHORITIES` lists the entries that browsers reach over HTTPS. For
those the server expects an `https://` Origin and marks cookies `Secure`. Rules:

- Every entry must also be in `GARAGE_APP_AUTHORITIES`, spelled the same way.
- Leave the port off when it is 443, because browsers do.
- The trusted-LAN authority cannot be an HTTPS entry.
- `X-Forwarded-*` headers are ignored. The proxy must pass the original `Host`.

The server itself speaks plain HTTP, so a proxy must provide TLS. The Compose file
must pass `GARAGE_APP_HTTPS_AUTHORITIES` into the dashboard container. At the time of
writing `compose.dashboard.yaml` does not list it; without that line, setting it in
`.env` has no effect: the server refuses to start on a name without a port, and
rejects HTTPS logins (`origin_rejected`) on a name with one.

Example environment for one HTTPS name:

```sh
GARAGE_APP_AUTHORITIES=127.0.0.1:8098,localhost:8098,garage.example.net
GARAGE_APP_HTTPS_AUTHORITIES=garage.example.net
```

**Caddy**, on the audio host. Caddy keeps the original `Host` by default:

```caddyfile
garage.example.net {
    reverse_proxy 127.0.0.1:8098
}
```

**Tailscale Serve**, reachable only inside your tailnet. Use the machine's full
`<machine>.<tailnet>.ts.net` name in both variables:

```sh
tailscale serve --bg 8098
tailscale serve status
```

Do not use Tailscale Funnel or a public port forward: the dashboard is not meant for
the internet.

### Token login

Authentication must use the app's confirmed login
workflow, not a token in a URL. The server generates a private 0600 token file at
`<install-root>/state/dashboard/auth/dashboard-token`; this is a credential
reference, never a value to paste into journals, logs, source or agent prompts.
Human browser credential entry requires a secure user-owned handoff; an automation
agent must not print the token to obtain it. Authorized Playwright verification can
read the credential entirely inside its subprocess and submit login without logging
the credential or request body. The app accepts POST `/api/login` JSON
`{token}` and issues an HttpOnly SameSite=Strict cookie. Subsequent POST operations
require exact same-origin Origin and `X-CSRF-Token`; GET `/api/session` returns CSRF.
The configured host/port must match the exact LAN or tunnel browser URL. Use secure browser
credential injection if supported, otherwise the user enters their private token.

On your own Mac terminal, copy the existing private token directly to clipboard
without printing it to terminal/chat/logs (not an agent command to expose a value):

```sh
ssh -T -o BatchMode=yes <user>@<audio-host> \
  'head -n 1 <install-root>/state/dashboard/auth/dashboard-token' | pbcopy
```

Paste into the dashboard password field using your secure user-owned device handoff.
Do not put it in a URL or send it in chat. Clear clipboard after use with
`pbcopy < /dev/null`; avoid clipboard-history tools. Login Origin, session cookie,
CSRF token, audio policy and agent consent restrictions are unchanged by LAN access.

Dashboard persistent files live in `state/dashboard/data`; auth is mounted read-only.
The non-root container has no devices, Docker socket, raw DSP access or capabilities;
its root filesystem is read-only. MA connectivity uses external existing
`garage-audio_default` network and `http://music-assistant:8095`. Onboarding/MA token
remain user-owned; no credentials are discovered automatically.

## Rollback and proof

`dashboard-current` and `dashboard-previous` refer to releases; each successful
release records `image-id`. After checking any app-state migration compatibility,
run Compose from the previous directory with `DASHBOARD_IMAGE` set to its recorded
image ID and `up -d --no-deps dashboard`. Never use `down --volumes` or host prune.
Releases share persistent app state; a source rollback is not a database restore.
No automatic state restore is implemented.

The stage helper replaces each pointer symlink atomically rather than copying
through a symlink-to-directory, and preserves the prior pointer on a same-release
retry. This is not one atomic transaction across container activation and both
pointers: verify the running image and explicit release path before rollback.
Older releases may have a stale `dashboard-previous`; never infer the rollback
target from that pointer without checking it and its `image-id`.

## Page layout

**Stop speaker output** stays at the top of every page. It works in view-only and
operator sessions and does not wait for any other action.

| Page | What it is for |
|---|---|
| **Listen** (default) | State, source, speaker layout and outputs, Stop, what to do next, [Now playing](#now-playing), [Sound](#sound-listening-presets-and-ab-compare) and [scenes and routing](#listening-scenes-and-source-routing) |
| **Setup** | Connect Music Assistant, set up Spotify Connect, room name |
| **Tune** · Configuration | [Speaker layout and crossover](#speaker-layout-and-crossover), proposals, trial countdown and protection |
| **Tune** · Profiles | Offline profiles, analysis and recommendations |
| **Measure** · Rooms | Listening positions and the listening goal |
| **Measure** · Measurements | Measurement plans, REW imports, jobs, [acoustic history and drift](#acoustic-history-and-drift), [target curves and the audit report](#target-curves-cut-only-auto-peq-and-share-safe-audit-report), the [room placement and crossover workbench](#room-modes-sbir-placement-and-bi-amp-crossover-workbench), [room decay and subwoofer alignment](#rt60-room-decay-treatment-and-multi-subwoofer-alignment), [loudness, headroom and quiet hours](#cut-only-loudness-safe-spl-headroom-quiet-hours-and-sleep-timer), [zone sync and gain staging](#multi-zone-sync-alignment-hardware-gain-staging-and-dac-channel-matrix), the [microphone and sweep check](#microphone-calibration-check-sweep-quality-and-session-repeatability), [speaker protection and limiter calibration](#speaker-protection-and-limiter-calibration), [amplifier matching and cable loss](#amplifier-matching-and-cable-loss), the [room treatment planner](#room-treatment-planner), the [speaker and seat placement optimizer](#speaker--seat-placement-optimizer), the [speaker enclosure and port tuning advisor](#speaker-enclosure--port-tuning), the [phase, polarity and group delay panel](#phase-polarity--crossover-group-delay), the [stereo imaging, early reflections and comb filtering panel](#stereo-imaging-early-reflections--comb-filtering), the [hardware BOM, budget and signal-chain compatibility panel](#hardware-bom-budget--signal-chain-compatibility), the [AC power circuit budget and ground-loop isolation panel](#ac-power-circuit-budget--ground-loop-isolation), the [speaker wire gauge, cable run and interconnect loss panel](#speaker-wire-gauge-cable-run--interconnect-loss) and the [report viewer](#measurement-report-viewer) |
| **Measure** · Evidence | Before/after comparison |
| **Advanced** | Connecting your own agent, players, diagnostics |
| [**Chat**](#chat) | The [on-platform agent](agent-sdk.md). In the menu only when the server reports an agent; until a provider is set, it says what to configure |

Listen reads the layout (2.0, 2.1, 2.2, bi-amp or discovery-only standby), output numbers,
crossover and headroom from `audio.status` and `audio.config.get`. A bi-amp system without an
applied configuration is shown as not set up, and Play is refused
([why](audio-configuration.md#role-based-topologies)). These are
configured values; they do not prove which speaker is plugged in where. It also shows
the Spotify volume, the output peak level and, while playing or paused, the time left before output
stops by itself. If there is no sound, follow **What to do**: it turns the worker's readiness
and reason codes into one instruction.

### Now playing

This card on Listen shows the Music Assistant track, artist and state. It says that the speakers
play only when the audio worker reports it. **The card needs an unlocked session**: a
view-only page shows neither the track nor the controls. That hides them, but does not keep the
queue private: [the API still lets a view-only session read it](#view-only-and-operator-sessions).
The card has:

- **Previous, Play, Pause and Next.** They act on the configured Music Assistant player. After a
  press the card shows the play time left, when the server reports it. If Music Assistant does not
  take Pause, the server pauses the speaker output directly and the card says so.
- **Source volume (Music Assistant)** and **Mute.** The number is always the value read back from
  the server. You can lower the volume in one move, but one action raises it by at most 5 points;
  press again to go higher. A whole drag is one action. Before a raise, a reading older than 5 s is
  read again. The amplifier gain is separate.
- **Source**, the input that Music Assistant reports. It does not mean that the speakers play.
- **Up next**, up to five items. The list is hidden when the queue is empty or cannot be read.

The buttons are disabled while a command runs and while Music Assistant or the audio worker reports
a problem. **Stop does not depend on this card**, on Music Assistant or on the agent. The card
changes no DSP setting, limit or play time.

### Sound: listening presets and A/B compare

The **Sound** card on Listen changes the tone with one click. It needs an unlocked session and the
Docker stack; a view-only session sees only how many correction filters are active.

| Preset | What it does |
|---|---|
| **Reference / Flat** | No correction EQ |
| **Warm Garage** | A gentle upper-midrange cut for a warmer, more relaxed sound |
| **Late Night (Reduced Bass)** | Less deep bass, for listening at lower volume |
| **Vocal Clarity** | Less low-mid warmth, so voices and acoustic instruments stand out |

Built-in presets only cut, never boost. They replace the correction EQ; layout, levels, delays,
crossover and headroom stay. **Filters in this preset** lists what one does. They are a matter of
taste, not a measured correction.

Below them are your **saved profiles**, if there are any. A saved profile also changes levels, delays
and crossover.

**A/B compare.** The card shows the previous sound as A and the active one as B. **Switch to A** goes
back to the previous sound; press it again to return.

- Every change stops playback. Press Play in Spotify again to hear it.
- Levels are not loudness-matched, so the louder sound can seem better.
- Only one previous step is kept. Switch is off when there is none, or when the previous setup
  differs in more than its correction; use Tune to go back then.

**Your own correction.** Before a preset replaces a measured or custom correction, the card asks.
Switch brings it back one step after a built-in preset; after a saved profile, use Tune. The card
asks again before a second change that would drop your correction from that one step. To keep it for
longer, ask an agent to save a [snapshot](agent-tools.md#speaker-alignment-and-snapshots).

Presets are disabled, with the reason, while a configuration trial is pending and when the owner has
switched direct changes off.

### Speaker layout and crossover

The form on **Tune** · Configuration sets which output drives which speaker, the crossover and the
headroom. It needs an unlocked session. The audio worker checks every value again.

| Layout | Outputs to enter | Crossover |
|---|---|---|
| **Stereo fullrange** (2.0) | Left, right | None. The form shows a value, but nothing uses it |
| **Stereo + powered sub** (2.1) | Left, right, sub | 40–160 Hz |
| **Stereo + two powered subs** (2.2) | Left, right, two subs | 40–160 Hz. **Sub feed**: mono (default) or stereo |
| **Bi-amp** | Left and right tweeter, left and right woofer | **Tweeter high-pass, required.** Optional woofer low-pass (400–8000 Hz; empty means the same as the tweeter) and type (LR4 by default) |

**The tweeter high-pass has no default.** Enter the corner your tweeter is rated for: at least
800 Hz, or more if the owner's tuning policy sets a higher `protection.tweeter_highpass_hz`, and at
most 8000 Hz. Until it is valid, the form sends nothing. **Check the wiring first: a wrong tweeter
output can destroy a tweeter.** The form cannot detect one.

**The device policy decides the layout.** When the policy on the audio host declares one, the other
layouts are greyed out, and the worker refuses outputs that differ from the policy. To change either,
see [changing the speaker layout](hardware-profiles.md#changing-the-speaker-layout).

If you change the layout or an output in a 2.2 or bi-amp configuration, its correction and alignment
are dropped, because they belong to one speaker on one output. The form says so before you apply, and
the message after **Apply now** names what was removed.

#### Apply a change

**Apply now** creates the proposal, validates it and applies it in one step, without an approval.
**Playback stops; press Play again.** If the configuration changed after you opened the form, nothing
is applied: press **Read configuration** and enter your change again.

**Create exact proposal** only shows the difference, so that you can check it first. Applying it with
an approval record is the other path: a person approves that exact proposal as root on the audio host,
and the change is a trial that reverts unless you confirm it. The **Tuning** panel shows the command
(only when the policy allows this path) and the countdown. This page has no approve button.

The owner's tuning policy decides which path works ([details](audio-configuration.md#hardware-apply)):

| Tuning policy | Apply now | With an approval record |
|---|---|---|
| No file | Yes | No |
| `hardware_apply: true` | Yes | Yes |
| `hardware_apply: false`, or an unusable file | No | No |

**Apply now** is also hidden while a trial is pending, and on a virtual FILE output, where
**Accept for next Play** takes its place.

#### First start with bi-amp

1. A new bi-amp system starts with a stereo placeholder on the two **woofer** outputs. Tune shows
   "Play is refused until a configuration for this layout is applied."
2. Tune selects **Bi-amp**. When the worker reports the outputs of the device policy
   (`policy_outputs`), all four are filled in. Otherwise only the woofers are: enter the tweeter
   outputs yourself. Compare all four with your cables.
3. Enter the tweeter high-pass. It is never filled in for you.
4. Turn the amplifier down and press **Apply now**. The banner goes away, and Play is allowed.

Bi-amp and 2.2 have been tested with fakes only, not on real hardware.

### Measurement report viewer

**View a measurement report** on **Measure** · Measurements draws a result that you already have. It
measures nothing. Choose a `.json` file of up to 256 KiB, or paste the JSON. **It stays in the
browser page:** nothing is uploaded or stored, and it is gone when you clear it, lock the session or
reload.

| What you load | Response | Target | Decay and distortion |
|---|---|---|---|
| `measure_get` result with `include_points` | Yes | No | Yes, for built-in sweeps |
| `room_compare_to_target` result | Yes | Yes, drawn over the measured curve | No |
| `measurement.json` file from the audio host | No | No | Yes |

Both tools are in the [ops MCP server](ops-mcp.md). The viewer shows:

- **Frequency response**, measured (solid) and target (dashed), with the smoothing, grid, units and
  level reference as far as the report states them.
- **Decay times** EDT, T20 and T30 per octave band, from the Schroeder decay curve. They are for one
  microphone position, not a standard reverberation time. A hollow mark is an upper bound, limited by
  the octave filter.
- **Harmonic distortion** H2 and H3 in percent, with their noise floors and a line at 5 %. It covers
  the whole chain at that sweep level: amplifier, speaker, room and microphone.

Each chart has a table. A gap means "not measurable", not zero. REW sweeps, imports, averages and
older records have no decay or distortion data. What the numbers mean:
[measurement](ops-mcp-measurement.md#decay-times-decay).

### Acoustic history and drift

**Acoustic history & room drift** on **Measure** · Measurements shows the room measurements saved in the
[acoustic history](acoustic-history.md). It reads, compares and pins them; it never plays sound or changes the
DSP. Snapshots are recorded by an agent with `acoustic.record`, not by this panel.

- **Drift badge.** *Nominal*: every check is within its threshold. *Drift detected*: at least one is not, and
  each finding is listed with its severity, change, threshold and explanation. *No baseline yet*: there are
  not two different snapshots to compare. If nothing is pinned, the earliest snapshot stands in as the reference.
- **Ask agent to diagnose** and **Start guided tuning** open Chat and send a ready-made message at once, in the
  open conversation. The message holds snapshot IDs and numbers, never labels or notes. Both need a configured
  AI provider. The tuning message tells the agent to ask you before it plays a sound or applies a change.
- **Before and after** compares any two snapshots. It starts with the pinned reference against the newest one;
  when the newest is the reference, with the one before it. You see the verdict, smoothness, largest shift,
  RMS and mean delta, and a chart: levels on top, the difference around a 0 dB line below. Point at the chart
  to read one band, or open the table.
- **Snapshots** are listed newest first. **Pin as Reference** makes one the *Golden Reference* and rereads the
  drift and the comparison.

Reading the history needs an operator session, so a view-only session sees a note instead of data. Press
**Refresh history** after an agent has recorded something new. A server without the `acoustic.*` operations
shows "Not available"; the rest of the page works as before.

### Target curves, cut-only auto-PEQ and share-safe audit report

**Target curves, cut-only EQ & audit report** on **Measure** · Measurements (`#tuning-audit`) shows how the speakers
should sound, previews filters that only cut, and checks what is stored against the speaker-safety limits. It never
plays sound and has no control that applies a filter.

**Target curves.** The five built-in [reference curves](target-curves.md) are always there, also in a view-only
session. Choose one to see its chart from 20 Hz to 20 kHz, its description and its breakpoints; a second curve can be
drawn beside it. A level above 0 dB in a curve is a target, not a boost. Where the server supports it, **Custom
curves** saves and deletes your own; replacing and deleting need a second press.

**Preview cut-only PEQ** makes a plan from a saved measurement of the
[acoustic history](#acoustic-history-and-drift). The page checks every plan again, whatever the server says of it:

| Check | Limit |
|---|---|
| Gain of every band | -12 to 0 dB; a boost is a safety violation |
| Q of every band | 0.5 to 10 |
| Tweeter high-pass, when the plan names one | 800 Hz or higher |
| Number of bands | At most 16 |

The badges say which limits hold, and the table marks each band. A plan with a violation is shown with a warning and
must not be used. The predicted errors are calculated, not measured.

**Share-safe audit report.** **Generate audit report** reads the stored state and shows the
[audit report](audit-report.md): status and score, cards for the limiter, cut-only EQ, the 4-hour play cap (240 min)
and the tweeter high-pass floor (800 Hz), the findings, and each section. *Nothing stored to check* and
*Not verified* on a card do not mean that a limit holds.

**Copy Markdown** and **Download .md** work only while the report is *Verified share-safe*: the server must say
`share_safe`, and this page must find no secret in the report or its Markdown. It looks for bearer tokens, API keys,
private keys, `Authorization` headers, passwords, private addresses, local host names, home directories and e-mail
addresses. Otherwise both are off, the reasons are listed, and what was recognized is masked on the page. The check
knows common patterns only, so read a report before you publish it. Over plain HTTP the browser may refuse the
clipboard; then select the Markdown on the page or download it.

**Ask agent to synthesize target PEQ** and **Ask agent for a share-safe audit report** open Chat and send a ready-made
message at once. It holds the curve ID and the limits, never names or descriptions. Both need a configured AI provider.

The panel uses `target.list`, `target.synthesize`, `target.upsert`, `target.delete`, `audit.generate` and
`audit.export`, each only if the server lists it. The current dashboard server has all of them. With an older server the
panel says so and offers the built-in curves and the agent; the `garage-audio target` command and the Python API of the
audit report do the same work. Plans, custom curves and reports need an operator session.

### Room modes, SBIR placement and bi-amp crossover workbench

**Room placement & crossover workbench** on **Measure** · Measurements (`#room-crossover`) shows where the room and the
walls disturb the bass, and checks crossover settings against the speaker-safety limits. The results are predictions,
not measurements. It never plays sound and has no control that applies a filter.

**Room modes & boundary nulls.** Enter the length, width and height of the room in metres or feet; the front wall is the
one behind the speakers. The distances from the driver to the walls, floor and ceiling, the listener and the RT60 are
optional. Without an RT60 the page assumes 0.5 s and says so. You see:

- **Chart**, 20 to 300 Hz: a line for every axial mode, a triangle for every boundary null (SBIR) and a dashed line at
  the Schroeder frequency. Point at it to read the nearest mark. Tangential and oblique modes are optional.
- **Tables** of the modes and of the nulls. A null is at a quarter wavelength, `c / (4 × distance)` with c = 343 m/s,
  and at its odd multiples (3rd, 5th and so on).
- **What to move**: the listening position, unequal wall distances and speaker spacing, with found problems first.

| What you see | What to do |
|---|---|
| Boundary null, or any dip | *Reposition only — do not boost*. Move the speaker, sub or listener |
| Peak of a room mode | *Cut-only EQ candidate*: 0 dB or less, after placement, and only if it measures as a peak |

[Room modes, boundary nulls and placement](room-acoustics.md) explains the formulas.

**Crossover & subwoofer alignment.** Choose the topology and slope, and enter the tweeter resonance (fs) from its data
sheet, the crossover frequencies, the trim and the distances from the listener to the main speaker and the sub. The
page checks every change at once:

| Check | Rule |
|---|---|
| Tweeter high-pass | Always present, at or above the higher of 800 Hz and 2 × fs. An unknown fs leaves 800 Hz |
| Polarity to start with | LR2 and BW2: inverted. LR4, LR8 and BW4: normal |
| Trim | Cut-only, 0 dB or less |
| Subwoofer delay | The closer source, sub or main, waits for the other. Never below 0 ms |

A missing or low tweeter high-pass, a positive trim, a negative delay or an unknown slope or topology is a **Safety
violation**: a red box names each one, and the settings must not be used. Polarity and delay are starting points for
ideal drivers; check them with a measurement at the listening position. More in the
[crossover advisor](crossover-advisor.md).

**Ask agent to optimize speaker placement** and **Ask agent to design bi-amp crossover** open Chat and send a ready-made
message at once. It holds the numbers from the form and the limits, and tells the agent not to apply or play anything.
Both need a configured AI provider; the first also needs a valid room size.

The panel uses `room.modes`, `room.sbir`, `room.classify`, `crossover.topologies`, `crossover.design` and
`crossover.audit`, each only if the server lists it. The current dashboard server has all of them: an operator session can
calculate on the server, explain the peaks and dips of a saved measurement, and design and audit a crossover. In a
view-only session, or with an older server, the page calculates the modes, nulls and crossover checks in the browser
with the same rules; only the explanation of a measurement needs the server. The page checks a server design again and labels every null itself, whatever the server says of it. If a
request fails, the results of the page stay. Locking the session removes the server's answers and keeps what you typed.

### RT60 room decay, treatment and multi-subwoofer alignment

**Room decay & subwoofer alignment** on **Measure** · Measurements (`#decay-multisub`) shows how long the room rings and
what to treat, and makes the bass of several subwoofers alike at every seat. The results are calculated, not measured. It
never plays sound and has no control that applies a filter.

**RT60 room decay & acoustic treatment.** Choose where the RT60 comes from: the size of the room and a surface preset
(bare concrete garage; drywall with a hard floor; furnished; treated studio), or your own values per octave band. 63 Hz and
8 kHz are optional. Then choose the target:

| Target | Broadband RT60 | Lowest C50 | Lowest C80 | Room type of `garage-audio decay` |
|---|---|---|---|---|
| Garage | 0.30 to 0.70 s | 2 dB | 5 dB | `garage` |
| Music listening | 0.30 to 0.60 s | 3 dB | 6 dB | `living_room` |
| Voice & film dialogue | 0.20 to 0.40 s | 6 dB | 10 dB | `home_theater` |

- **Chart.** The RT60 of every octave band over the shaded target range. An estimate uses Eyring; the dashed line is
  Sabine. Point at it to read a band; the table below holds the same values.
- **Facts.** Broadband RT60 (mean of 500 Hz and 1 kHz), C50, C80 and D50 for a perfectly even decay, bass and treble
  ratio, and the target score.
- **Echo risk.** Two facing surfaces that both absorb less than 20% at 1 kHz can flutter; from 25 ms there and back they
  can also give a slap echo. This is a prediction from the room size: clap once and listen.
- **Treatment plan.** Bass traps, broadband panels, ceiling cloud and diffusion, the most serious problem first. With the
  room size, each has an area and an estimated effect on the RT60.
- **Remember as "before"** keeps the current values until you reload the page and compares what you enter next with them.

*With DSP* is a list of its own, because EQ does not shorten a decay: the highest suggested EQ gain is always 0 dB, and only
a narrow bass peak that a measurement shows may be cut. [Room decay](room-decay.md) explains the formulas.

**Multi-subwoofer bass alignment.** Start from a placement preset or enter the room, 2 to 4 subwoofers and 1 to 6 seats.
**Use the room above** copies the room and its RT60, and moves the subs and seats in proportion. The chart shows the level
from 30 (or 20) to 120 Hz at every seat, *Before* with nothing set and *After* with your settings. The shaded range runs
from the quietest to the loudest seat. **Optimize alignment** searches delay, polarity and trim in the browser and fills
them in; the same input always gives the same result. The page checks every change at once:

| Check | Rule |
|---|---|
| Delay | 0 to 25 ms, never negative |
| Trim and EQ | Cut-only, -12 to 0 dB |
| Polarity | Normal or inverted |
| Ported subwoofer | Always a subsonic high-pass, at 15 Hz or higher and at 0.7 times the port tuning (5% tolerance) |

The high-pass is filled in from the port tuning. A broken rule is a **Safety violation**: a red box names it, and *After* is
not drawn. *Not stated* as the enclosure gives a warning, because a ported subwoofer needs that protection. The room is
an empty rectangle, so measure every subwoofer at every seat before you use the values; see the
[multi-subwoofer optimizer](multisub-optimizer.md).

**Ask agent for a room treatment plan** and **Ask agent to optimize my subwoofers** open Chat and send a ready-made message
at once. It holds the numbers from the form and the limits, never the names you typed, and tells the agent not to apply or
play anything. Both need a configured AI provider.

The panel can use `decay.estimate`, `decay.analyze`, `decay.recommend`, `decay.compare`, `multisub.simulate`,
`multisub.optimize` and `multisub.audit`, each only if the server lists it. The dashboard server lists all of these except
`decay.estimate` and `decay.recommend`. Its treatment advice has the name `decay.treatment`, which the panel does not look for.
What the server does not list is calculated in the browser with the same rules, and so is everything in a view-only session.
For the others, an operator session gets buttons to calculate on the server. The page checks a server plan again, and does not
show treatment advice that contains a boost. If a request fails, the results of the page stay. Locking the session removes
the server's answers and keeps what you typed.

| Operations | On the current dashboard server |
|---|---|
| `routing.*`, `target.*`, `audit.*`, `crossover.*`, `room.*` | Yes |
| `decay.analyze`, `decay.compare`, `multisub.*` | Yes |
| `decay.estimate`, `decay.recommend` | No: calculated in the browser |

### Cut-only loudness, safe SPL headroom, quiet hours and sleep timer

**Loudness, headroom & quiet hours** on **Measure** · Measurements (`#loudness-schedules`) keeps the tonal balance at a low
volume, shows how much headroom is left, and plans quiet hours and a sleep timer. The levels are calculated, not measured. It
never plays sound, and has no control that applies a filter or raises a volume.

**Cut-only loudness & safe headroom.** At a low level the ear loses bass and treble. The page compares the ISO 226:2003
contours of the listening level and the reference level, and gives the balance back by lowering everything else. Choose a
listening situation or move the sliders, which changes it to *My own*:

| Listening situation | Listening level | Reference level | Strength | Crest factor |
|---|---|---|---|---|
| Late night | 55 dB SPL | 80 dB SPL | 0.75 | 14 dB |
| Garage background (default) | 65 dB SPL | 80 dB SPL | 0.60 | 12 dB |
| Focused listening | 75 dB SPL | 83 dB SPL | 0.75 | 15 dB |
| Workshop moderate | 78 dB SPL | 83 dB SPL | 0.50 | 10 dB |

- **Speakers and amplifier.** Enter the sensitivity, amplifier power and thermal rating per speaker, distance, one or two
  speakers, boundary gain and crest factor. A preset sets only the crest factor of these. Without a thermal rating, the
  thermal load is not checked, and a badge says so.
- **Chart.** The curve from 20 Hz to 12.5 kHz, and dashed the response of the filters that follow it. The top of the axis is
  0 dB. Point at it to read a frequency; **Filters and values** holds the numbers.
- **Headroom at the seat.** Maximum continuous and peak level, average and peak power needed per speaker, headroom margin,
  and the highest limiter threshold and digital volume. The average level of the budget is the listening level.
- **Alerts.** *Clipping* means that the peaks need more than the system has; *Thermal overload* means that the average power
  is above the thermal rating. A red box says how far to lower the level. Another warning appears when the cuts at 1 kHz are
  larger than the headroom, because turning the volume up to make up for them would clip.

These limits always hold:

| Value | Limit |
|---|---|
| Loudness curve and filters | -24 to 0 dB; the highest point of the curve is exactly 0 dB. A positive *Largest cut* counts as 0 |
| Limiter threshold | -12 to -1 dBFS, lower with less headroom |
| Digital volume | At most 0 dBFS |
| Volume limit of a rule | -90 to 0 dB, or 1 to 100 % of the player volume |
| Sleep timer | 1 to 240 whole minutes, the 4-hour play cap |

The [loudness planner](loudness-planner.md) explains the formulas; `garage-audio loudness` gives the same numbers.

**Quiet hours.** A rule has a name, the days on which its window starts, a start and an end, and optionally a volume limit
in dB, a player volume limit in percent and a [scene](listening-scenes.md). It can also stop playback. An end before the
start is the next morning, which belongs to the day before. The start is included and the end is not. There can be 32 rules.
**Delete** needs a second press. **Check what applies** shows the rules, limit, scene and playback action now or at a time
you choose: the lowest limit counts, a stop wins, and the scene of the first rule is used. It is always a dry run.

**Sleep timer.** Enter the minutes or press 15m, 30m, 60m, 120m or 240m, which only fill in the number. Choose *Pause* or
*Stop* and press **Set sleep timer**. 0, negative values, fractions and more than 240 minutes are refused, not rounded, and
nothing is sent.

**Ask agent to tune low-volume loudness** and **Ask agent to set up quiet hours** open Chat and send a ready-made message at
once. It holds the checked numbers and the limits, never the rule name you typed or the ID of a custom scene. The agent is
told to show its plan first, not to play anything, and to wait for your yes before it saves a rule. Both need a configured AI
provider.

The panel can use the operations below, each only if the server lists it under exactly this name. The rules need
`schedule.list`; the timer needs `sleep_timer.set` or `sleep_timer.status`. A server can have only one of the two parts.

| Operation | Used for |
|---|---|
| `schedule.list` | Reading the rules |
| `schedule.upsert`, `schedule.delete` | Saving and deleting a rule. Without them the rules are read-only |
| `schedule.evaluate` | **Check what applies**, always with `apply: false` |
| `sleep_timer.set`, `sleep_timer.status`, `sleep_timer.clear` | Setting, reading and clearing the timer |

**The dashboard server does not list these names yet, so the panel is in preview mode.** It has the
[same functions for agents](playback-schedules.md#tools) as `schedule_list`, `schedule_save`, `sleep_timer_cancel` and so on,
which this panel does not call. In the preview, rules and countdown exist only in this page, are gone after a reload, and
change no sound: **a preview rule does not limit the volume, and a preview timer does not stop the music.**

With a server that lists the operations, a stored rule or timer still acts only when something evaluates and applies it; this
page never does. A limit in dB is never converted to percent: if the server stores only percent, the page asks for that value
and sends nothing. Rules of the server that are not valid, for example with a limit above 0 dB, are counted and not shown.

Changing rules, the timer and the agent buttons need an operator session. In a locked or view-only session they are off, and
the loudness and headroom calculation works. Locking removes what came from the server and keeps the loudness settings and
the preview. The panel is hidden in native mode.

### Multi-zone sync alignment, hardware gain staging and DAC channel matrix

**Zone sync & gain staging** on **Measure** · Measurements (`#sync-gain`) lines up several zones in time, matches a DAC to its
amplifier, and gives every speaker driver its own DAC channel. It is an advisory preview: everything is calculated in the
browser from what you type, and nothing is measured, saved, applied or sent to a device. It never plays sound.

**Multi-zone sync alignment.** Enter 2 to 16 zones, or press **Load demo** for three example zones. Each zone has a name, a
transport and a listening distance, and optionally FIR taps, its own latency values and one zone next door. An empty latency
uses the value of the transport. Every zone is delayed to match the slowest one, which is the *anchor*. The page shows a bar
per zone, the added delay in milliseconds and whole samples, what is left over by rounding, and where the latency comes from.

| Sync mode | Warns above a group latency of | For |
|---|---|---|
| Music (`music`) | 500 ms | Music in several rooms |
| Video, lip sync (`video_lipsync`) | 150 ms | Sound for a picture. A note says by how much to delay the picture |
| Open doorways (`open_doorway`) | 500 ms | Rooms with open doors. Doorway warnings say more, and one appears if no doorway is given |

The mode changes only warnings and notes, never the delays. For a zone that is open to another one, enter the doorway
distance: 1 to 30 ms apart is marked as *Comb filtering*, more than 30 ms as *Separate echo (Haas)*. No delay removes this
for both rooms.

**Hardware gain staging.** Choose a DAC class or enter its output at 0 dBFS, then the amplifier, speaker and distance. The
page shows whether the DAC overdrives the amplifier input or stays more than 6 dB below full power, and how loud the DAC
noise is at the seat: inaudible, low, moderate or audible. It recommends a digital trim and limiter ceiling, or an analog
pad. Only the pad also lowers the hiss. **Use the recommended cuts in this form** changes the form and nothing else.

**DAC channel matrix.** Choose a topology and a DAC with 2 to 18 channels. Roles take the first channels in order unless you
choose the channel of every role. You can count from 0, as CamillaDSP does, or from 1, as most devices do.

| Topology | Roles |
|---|---|
| Stereo (`stereo`) | Left, right |
| 2.1 (`2.1`), 2.2 (`2.2`) | Left, right and one or two subwoofers |
| Bi-amped 2-way (`biamp_2way`) | Two woofers, two tweeters |
| Bi-amped 2-way with subwoofer (`biamp_2way_sub`) | The same and a subwoofer |
| Several stereo zones (`multi_zone`) | Left and right for each of 2 to 9 zones, all from the same two inputs |

**The mixer preview does not contain the tweeter high-pass.** The page only checks the frequency you state. Set the filter
yourself before you play anything.

These limits always hold:

| Value | Limit |
|---|---|
| Delay of a zone | 0 to 1000 ms, with the slowest zone at 0. A plan that needs more is refused |
| Trim, pad, limiter ceiling and mixer gain | Cuts only, never above 0 dB |
| Tweeter high-pass | At least 800 Hz. Without a stated frequency, the page warns |
| Mono sum for a subwoofer | Each of the two inputs is lowered by 6.02 dB, and by the trim on top |
| DAC channels | One role per channel; a channel used twice or a DAC with too few channels is refused |

Every result has a safety audit with one badge per check. **Audit an edited plan** does the same for JSON that you paste, or
copy from above and change: a red box lists what is unsafe, and what a plan says about its own safety is ignored. A passed
audit means that the plan is within the limits, not that the zones are in sync or the wiring is right.

The calculations follow the [zone sync planner](zone-sync.md) and the [gain staging planner](gain-staging.md), which explain
the formulas. Their commands also do what this panel does not: calibrate zones from measured offsets. The latencies and
levels come from settings and data sheets, a fixed delay does not correct clock drift, and the noise is that of one DAC
channel without the amplifier's own.

**Ask agent to align the zones**, **Ask agent about gain staging** and **Ask agent about the channel matrix** open Chat and
send a ready-made message at once. It holds the inputs, the result and the limits. The message about zones also holds the zone
names you typed, marked as labels and not instructions, with recognized secrets masked. The agent is told to show its plan
first and not to apply or play anything.

All calculations and the audit work in a locked or view-only session. The three agent buttons need an operator session and a
chat that is ready, which includes a configured AI provider; locking turns them off and keeps what you typed. The panel calls
no operation of the server. If the server lists related ones, it only names them. It is hidden in native mode
(`data-docker` in the page).

### Microphone calibration check, sweep quality and session repeatability

**Mic calibration & sweep QA** on **Measure** · Measurements (`#mic-check`) checks a microphone calibration file, the levels
of a sweep and the agreement of repeated sweeps before you build a correction on them. It is advisory: everything is
calculated in the browser from what you paste or type, and nothing is measured, saved, applied or sent to a device. It never
plays or records sound.

**Microphone calibration file.** Paste the text of a REW or UMIK-1 file, or press **Load demo calibration** for a synthetic
one. The page checks the Sens Factor, damaged rows, the number of points, the range from 20 Hz to 20 kHz, the order of the
frequencies, and the size and steps of the offsets. Choose the *Expected orientation* to compare it with the file: 0deg for a
microphone that points at the speaker, 90deg for one that points at the ceiling. The other orientation fails. A file that
states none or both gives a warning.

**Quality of one sweep.** Playback level and peak input are required. Noise floor, loopback drift, timing jitter, distortion,
a label and values per band are optional. The page checks clipping, a level that is too quiet, the signal-to-noise ratio,
timing and distortion. If a band has both a ratio and signal with noise, the worse one counts.

**Repeatability of a session.** Paste 2 to 16 sweeps of the same setup as JSON, or press **Add this sweep to the session** in
part 2 for each one. The page shows the standard deviation and median per band, and every sweep that is too far from the
median. It compares the input peaks if no band can be compared, or if a sweep lacks a compared band. The calibration of part 1
or another calibration text can count as well.

These limits always hold:

| Value | Warning | Failure |
|---|---|---|
| Playback level | | Above -12 dBFS. Exactly -12 dBFS passes |
| Input peak | -3 dBFS or above, or below -35 dBFS | -0.5 dBFS or above, or below -45 dBFS |
| Signal-to-noise ratio, broadband and per band | Below 25 dB | Below 15 dB |
| Standard deviation, and distance of a sweep from the median | More than 1.5 dB | More than 3 dB |

**A sweep played above -12 dBFS always fails**, however good its other values are, and is marked as a *Safety violation*. No
setting raises this ceiling. The page judges the level you state; it cannot stop a sweep that another program plays.

Every check is *pass*, *warn*, *fail* or *skipped*. A skipped check was not measured, so it did not pass. The session also
shows **Ready for PEQ** (`ready_for_peq`): *yes* if no sweep, no comparison and no calibration failed. Warnings do not prevent
it, and neither does a missing calibration, so read them first. It means that the measurements are good enough, not that a
correction is safe.

The rules, messages and rounding are those of `garage_audio/measurement_qa.py`, so `garage-audio mic-check` gives the same
report. [Measurement QA](measurement-qa.md) lists every check with its limits and the format of a sweep. One input differs: a
`sweep_id` written as `7.0` is accepted here and refused by the command, because a browser cannot tell it from `7`.

**Ask agent about the calibration**, **Ask agent about this sweep** and **Ask agent about the session** open Chat and send a
ready-made message at once. It holds the report and the limits, never the text of the calibration file. Labels you typed are
marked as labels and not instructions, with recognized secrets masked. The agent is told to advise first, and not to apply,
record or play anything.

All three checks work in a locked or view-only session. The agent buttons need an operator session, a chat that is ready,
which includes a configured AI provider, and a report to send. Locking turns them off and keeps what you typed. The panel
calls no operation of the server. If the server lists related ones, it only names them. It is hidden in native mode.

### Speaker protection and limiter calibration

**Speaker protection & limiter calibration** on **Measure** · Measurements (`#limiter`) works out a limiter ceiling and the
high-pass filters for a speaker driver, shows what a level does to that driver, and checks an edited plan. It is read-only:
everything is calculated in the browser from what you enter, every result is marked `applied: false`, and nothing is saved,
applied or sent to a device. It never plays sound.

**Limiter plan.** Choose one of six driver presets, which are classes of drivers and not products, or enter your own values:
power, impedance, enclosure and port tuning. What you enter wins over the preset. Also enter the gain of the amplifier, or its
power or output voltage; without the gain, 32 dB or more is assumed, with a warning. **Load demo** fills in an example. The
page shows the ceiling, what sets it, the voltages, the high-pass filters, warnings and a CamillaDSP preview as text.

**Heat and excursion at one level.** Enter a digital drive in dBFS, or a target loudness with a distance. The page sends a
steady sine through the plan of part 1, on paper only, and shows the heat in percent of the rating, the headroom of the
peaks, what the limiter takes off, and the excursion risk at each frequency. You can enter your own test frequencies.

**Audit of an edited plan.** Press **Copy current plan here** or paste a plan as JSON, and change it. The audit works out the
limits of the driver again and ignores what a plan says about its own safety. It fails closed: what is missing, unknown or
unreadable is a violation, never a pass.

These limits always hold:

| Value | Limit |
|---|---|
| Limiter | Always on and last on every channel, with a ceiling of at most 0 dBFS that is not above the limit of the driver |
| Gains and digital drive | Cuts only, never above 0 dB |
| Ported box | A subsonic high-pass at 0.75 times the port tuning or higher, and at least 15 Hz |
| Tweeter | A high-pass of at least 800 Hz |

A plan is a calculation from data sheets, not a guarantee. The usual margin of 2 dB does not cover a signal driven far above
the ceiling, which becomes a square wave and heats up to 3.01 dB more.

The rules, messages and rounding are those of `garage_audio/limiter_advisor.py`, so `garage-audio limiter` gives the same
plan, simulation and audit; the tests compare both. Pasted JSON is read as Python reads it: `4.0` is not an integer, names
keep their order, and `NaN` and `Infinity` are read and then reported as violations. Two differences remain. The logarithm
can differ in its last bit, which is far below the rounding of the results. JSON nested thousands of levels deep is refused by
both, but with another message. [Limiter advisor](limiter-advisor.md) explains the calculation, every check and the limitations.

**Ask agent about this plan** and **Ask agent about this level** open Chat and send a ready-made message at once. It holds the
calculated result and the limits, never the edited plan of part 3, and tells the agent to advise first and not to apply or
play anything. Text from a pasted plan is shown as plain text and never as HTML (the panel does not use `innerHTML`), with
recognized secrets masked.

All three parts work in a locked or view-only session. The agent buttons need an operator session, a chat that is ready,
which includes a configured AI provider, and a result to send. Locking turns them off and keeps what you typed. The panel
calls no operation of the server. If the server lists related ones, it only names them. It is hidden in native mode.

### Amplifier matching and cable loss

**Amplifier matching & cable loss** on **Measure** · Measurements (`#amp-match`) shows whether one amplifier channel suits its
speakers, how loud they get and what the speaker cable takes away, and checks an edited plan. It is read-only: everything is
calculated in the browser from what you enter, every result is marked `applied: false`, and nothing is saved, applied or sent
to a device. It never plays sound. **Switch the amplifier off before you change any wiring.**

**System evaluator.** Enter the ratings of the amplifier per channel, up to 32 types of speaker with a count for each, and the
wiring: parallel (also for a single speaker), series, or series strings in parallel. A target level, the distance and the
cable are optional; without them, the headroom and the cable are *skipped*, not passed. **Load demo** fills in an example. The
page shows the impedance of the load and its lowest dip, the power that reaches each speaker against its rating, the level and
headroom at the listener, the cable, and what to change.

**Speaker cable calculator.** Enter a gauge from 10 to 22 AWG and the length one way, in metres or feet, for copper or
copper-clad aluminium (CCA). The page shows the resistance there and back, the power loss, the effective damping factor, the
recommended minimum gauge and the longest run within the target. **Load cable demo** fills in an example.

**Fail-closed plan audit.** Press **Audit the current evaluation** or paste a plan or a result as JSON, and change it. The
audit works everything out again and ignores what a plan says about its own safety. A result that does not match its own
inputs fails, and so does what is missing, unknown or unreadable. A plan without a cable, or without the wiring of several
speakers, gets a warning.

These limits always hold:

| Value | Warning | Failure |
|---|---|---|
| Lowest impedance of the load | | Below the minimum of the amplifier: *overload*, or *near short circuit* below half of it |
| Power that a speaker can get | More than 1.5 times its continuous rating, or above its peak rating | More than 4 times its continuous rating |
| Target level | The peaks clip the amplifier or exceed the peak rating of the speakers | The average alone is too much for the amplifier or the speakers |
| Cable | Over its target (0.5 dB and 5 % of the load, unless you change it), a tilt of more than 0.5 dB, or a damping factor below 10 | Over its target and a loss of more than 3 dB |

**A load below the minimum of the amplifier always fails**, and the resistance of the cable does not count as protection.
Without a stated minimum, 0.8 times the nominal impedance of a speaker is assumed, so two 8 ohm speakers in parallel fail on
an amplifier with a minimum of 4 ohm. A pass means that the numbers fit, not that the wiring is right. Whether a cable gets
hot is not checked.

The rules, messages and rounding are those of `garage_audio/amp_matching.py`, which is also behind the `amp_match` operations;
the tests compare both. Pasted JSON is read as Python reads it: `14.0` is not a whole number, and `NaN` and `Infinity` are
read and then reported as violations. Two differences remain. A browser with a newer Unicode version than Python accepts newer
characters in a name. JSON nested many thousands of levels deep is read here, while Python stops reading it.
[Amplifier matching](amp-matching.md) explains the calculation, every check and the limitations.

**Ask agent about this system** and **Ask agent about this cable** open Chat and send a ready-made message at once. It holds
the calculated result and the limits, never the edited plan of part 3, and tells the agent to advise first and not to apply or
play anything. Names you typed are marked as labels and not instructions, with recognized secrets masked. The panel shows all
text as plain text and never as HTML (it does not use `innerHTML`).

All three parts work in a locked or view-only session. The agent buttons need an operator session, a chat that is ready,
which includes a configured AI provider, and a result to send. Locking turns them off and keeps what you typed. The panel
calls no operation of the server. If the server lists related ones, it only names them. It is hidden in native mode.

### Room treatment planner

**Room treatment planner** on **Measure** · Measurements (`#treatment`) shows what a porous panel absorbs and how panels and
bass traps change the RT60 of a room, and checks an edited plan. It is read-only: everything is calculated in the browser from
what you enter, every result is marked `applied: false`, and nothing is saved, applied or sent to a device. It never plays
sound. **Keep exits, vents, heaters and electrical panels clear, and use only materials with a fire certificate.**

**Porous absorber calculator.** Choose a material or enter your own flow resistivity, then the thickness and the mounting:
straight on the wall or with an air gap. The page shows the noise reduction coefficient (NRC), the quarter-wave frequency from
which the panel works best, a chart and a table of the absorption, and notes on fire and moisture. **Load absorber demo** fills
in an example.

**Room treatment planner.** Enter the inside of the room, its surfaces and, if you have them, the measured RT60, a target RT60
and a room mode to absorb. Add up to 32 types of panel and 32 types of bass trap, each with its count, size and placement, and
state whether it blocks anything. The page shows the RT60 per octave band before and after, after Sabine and Eyring, the
coverage of the walls and the ceiling, and what to change. **Load demo** fills in an example.

- **Bass trap design helper.** Enter a target frequency for a membrane or Helmholtz trap and leave out one size to have it
  worked out. If more are missing, usual sizes stand in and are marked *assumed*. **Add this trap to the plan** copies the trap;
  it still needs its area.
- **Your own limits.** A highest coverage, a budget and prices per m² are compared in this page only. They are not part of the
  plan, its verdict or its audit. While a price is missing, the cost is *not known*.

**Fail-closed plan audit.** Press **Audit the current plan** or paste a plan or a result as JSON, and change it. The audit works
everything out again and ignores what a plan says about its own safety. A result that does not match its own inputs fails, and
so does what is missing, unknown, unreadable or larger than 1 MiB.

These limits always hold:

| Value | Warning | Failure |
|---|---|---|
| Clearance | The audit warns when it is not stated; the plan shows the check as *skipped* | Anything blocks an exit, a vent or electrical equipment |
| Fire | No fire rating, or not known; near a heat source with a rating | Near a heat source without a known rating |
| Coverage of walls and ceiling | More than 60 % | More than 100 % |
| Depth with the air gap | | More than half of the smallest room dimension |
| Tuning of a trap | More than 5 % off its target | |
| RT60 | Below 0.20 s in any band, or more than 20 % off the target | |
| Bass against mid and high frequencies | Lasts more than 1.5 times as long | |

The results are estimates to choose between options. The RT60 formulas assume an even sound field, which a small room does not
have in the bass, so measure afterwards. A pass replaces neither the data sheet nor the local building rules.

The rules, messages and rounding are those of `garage_audio/treatment_planner.py`, which is also behind the `treatment`
operations; `web/tests/treatment-panel.test.js` compares both with fixed, random and tampered inputs. Pasted JSON is read as
Python reads it: `8.0` is not a whole number, of equal names the last one counts, and `NaN` and `Infinity` are read and then
reported as violations. The design helper and your own limits are not operations of the server.
[Treatment planner](treatment-planner.md) explains the calculation, every check and the limitations.

**Ask agent about this absorber** and **Ask the agent about this plan** open Chat and send a ready-made message at once. It
holds the calculated result and the limits, never the edited plan of part 3, and tells the agent to advise first and not to
apply or play anything. Names you typed are marked as labels and not instructions, with recognized secrets masked. The panel
shows all text as plain text and never as HTML (it does not use `innerHTML`).

All three parts work in a locked or view-only session. The agent buttons need an operator session, a chat that is ready,
which includes a configured AI provider, and a result to send. Locking turns them off and keeps what you typed. The panel
calls no operation of the server. If the server lists related ones, it only names them. It is hidden in native mode.

### Speaker & seat placement optimizer

**Speaker & listening seat placement optimizer** on **Measure** · Measurements (`#placement`) shows how good a layout of two
speakers and the seat is, searches for a better one, and checks an edited plan. It is read-only: everything is calculated in
the browser from what you enter, every result is marked `applied: false`, and nothing is saved, applied or sent to a device.
It never plays sound. **Never boost a null: move the speaker, the subwoofer or the seat.**

**Evaluate layout.** Enter the inside of the room and the places of both speakers and the seat, in metres from the left wall,
the front wall (the one behind the speakers) and the floor. Up to 4 subwoofers, the toe-in, the cabinet depth, the RT60 and a
preferred stereo angle are optional. An empty height counts as 1.1 m, except for a subwoofer. **Load demo** fills in an
example. The page shows:

- **Verdict.** A score from 0 to 100 with its parts, the rating (*good* from 80, *fair* from 60, otherwise *poor*), the issues
  and what to move. Subwoofers do not change the score.
- **Floor plan.** The room from above, to scale, with the front wall at the top, both speakers, the subwoofers, the seat and the
  stereo triangle. Dashed lines show where the speakers point if you gave a toe-in. Drag a marker to move it; a place that is
  refused is taken back. The number fields do the same without a pointer, and screen readers get the places as text.
- **Stereo triangle and toe-in.** The angle at the seat, the distances, the difference in arrival time, and the toe-in that aims
  each speaker at the seat.
- **Boundary nulls (SBIR).** The first null of the front wall, the nearest side wall, the floor and the ceiling for each speaker
  and subwoofer, and which nulls fall together. For subwoofers, a second table lists the nulls below 120 Hz.
- **Seat and room modes.** Where the seat is in the room, whether it is in a centre null, and how strongly the first two axial
  modes of each dimension are heard there. With an RT60, also the critical distance.

**Optimize placement.** Enter the room and, if you like, the least distance to a wall, the heights, the preferred angle and how
many placements to compare (up to 1000) and to show (up to 20). The page compares symmetric placements on a fixed grid, so the
same input always gives the same result, and lists the best ones with setup notes for the tape measure. **Load placement 1**
copies that one into the first part. The search does not place subwoofers. **Load search demo** fills in an example.

**Audit plan (fail-closed).** Press **Audit the current layout** or **Audit the search result**, or paste a plan as JSON, and
change it. The audit checks the places again and ignores what a plan says about its own quality: a changed score or rating
neither helps nor harms it. What is missing, unknown, unreadable or larger than 1 MiB fails. A plan that is sound but poor
passes with warnings.

These limits always hold:

| Value | Evaluation | Audit |
|---|---|---|
| Two speakers or subwoofers, or one of them and the seat | Refused at 0.3 m or less | Fails at 0.3 m or less |
| Speaker to a wall, the floor or the ceiling | Refused below 0.05 m | Fails below 0.1 m |
| Seat to a wall, the floor or the ceiling | Refused below 0.05 m | Fails below 0.2 m |
| Subwoofer to a wall, the floor or the ceiling | Refused below 0.05 m | Fails below 0.05 m |
| `applied` | Always `false` | Fails if it is missing or anything but `false` |
| A gain, boost or volume above 0, or a field that asks to play, apply or write | Not an input | Fails |

The results are estimates for an empty rectangular room, and the scores are rules of thumb to compare placements. Measure
afterwards. The panel does not know where doors, vents or heaters are, so keep those clear yourself.

The rules, messages and rounding are those of `garage_audio/placement_advisor.py`, which is also behind the `placement_evaluate`,
`placement_optimize` and `placement_audit` tools; `web/tests/placement-panel.test.js` compares both with fixed, random and
tampered inputs. Pasted JSON is read as Python reads it: of equal names the last one counts, and `NaN` and `Infinity` are read
and then reported as violations. [Placement advisor](placement-advisor.md) explains the calculation, every check and the
limitations.

**Ask the agent about this layout** and **Ask the agent about these placements** open Chat and send a ready-made message at
once. It holds the calculated result and the limits, never the edited plan of part 3, and tells the agent to advise first and
not to apply or play anything. The panel shows all text as plain text and never as HTML (it does not use `innerHTML`).

All three parts work in a locked or view-only session. The agent buttons need an operator session, a chat that is ready,
which includes a configured AI provider, and a result to send. Locking turns them off and keeps what you typed. The panel
calls no operation of the server. If the server lists related ones, it only names them. It is hidden in native mode.

### Speaker enclosure & port tuning

**Speaker enclosure & port tuning** on **Measure** · Measurements (`#enclosure`) works out a sealed or ported cabinet for a
driver, compares several, and checks an edited plan. It is read-only: everything is calculated in the browser from what you
enter, every result is marked `applied: false`, and nothing is saved, applied or sent to a device. It never plays sound.
**A ported cabinet always needs its subsonic high-pass filter. The panel says at which frequency, but does not set it.**

**Design a cabinet.** Choose one of six typical drivers, or **Custom driver** and enter the Thiele-Small values of the data
sheet. What you enter wins over the preset. Then choose sealed or ported and, if you like, the net volume, the input power and the
high-pass filter. A sealed cabinet also takes a target Qtc instead of the volume, a ported one the tuning and a round or slot
port with its count, flared ends and length as built. An empty field is worked out or gets its usual value. **Load demo**
fills in an example. The page shows:

- **Verdict.** *Pass*, *warn* or *FAIL*, whether the cabinet is safe, the violations, the warnings and what to change.
- **Subsonic protection.** Whether the filter suits the tuning, and the recommended frequency and range. A sealed cabinet needs
  none.
- **Cabinet and port.** Inside dimensions, net and gross volume, f3, and Qtc or tuning. For a port, its length, area and highest
  air velocity, and the power up to which it stays quiet.
- **Power and excursion.** The highest safe power and what limits it (heat, cone excursion or air in the port), the level at 1 m,
  and the excursion with and without the filter.
- **Curves.** The response, the air velocity in the port and the cone excursion from 10 to 500 Hz, with the limits. One slider
  reads all of them at the same frequency, also with the arrow keys. A table lists the values per band.
- **Checks, and the plan and report as JSON**, each with a copy button. Without HTTPS the browser may not allow copying; the text
  is then selected instead.

**Compare candidates.** **Add to the comparison** takes the cabinet of the first part. With 2 to 6 of them, choose a goal
(balanced, deepest bass, smallest cabinet or loudest) and press **Compare candidates**. An unsafe cabinet is always ranked last and
is never the best. **Load comparison demo** fills in an example.

**Audit a plan (fail-closed).** Press **Use the design above**, or paste a plan or a whole result as JSON, and change it. The audit
works everything out again. It does not believe the verdict in a plan, and results that the inputs of the plan do not give fail. A
missing value or filter is not filled in. What is missing, unknown, unreadable, marked as applied or larger than 1 MiB fails.

These limits always hold:

| Value | Warning | Failure |
|---|---|---|
| Subsonic high-pass of a ported cabinet | Outside 0.75 to 0.85 times the tuning | Below 0.65 times the tuning; missing in an audited plan |
| Air velocity in the port, flared or not | Above 17 m/s | Above 25 m/s |
| Cone excursion | | Above Xmax at any frequency, also below the tuning or f3 |
| Input power | | Above the rated power of the driver |
| Tuning that a stated port length gives | More than 5 % off | More than 15 % off |

**The length as built decides the tuning.** If you give both a tuning and a port length, the filter, the excursion and the air
velocity are checked at the tuning that the length really gives.

The results come from a small-signal model of the data sheet values. Real drivers differ, so measure the impedance after
building, and start quietly.

The rules, messages and rounding are those of `garage_audio/enclosure_advisor.py`, which is also behind the `enclosure_design`,
`enclosure_compare` and `enclosure_audit` tools; `web/tests/enclosure-panel.test.js` compares both with fixed, random and
tampered inputs. Pasted JSON is read as Python reads it: of equal names the last one counts, and `NaN` and `Infinity` are read
and then refused where a number is needed. [Enclosure advisor](enclosure-advisor.md) explains the calculation, every check and
the limitations.

**Ask the agent about this cabinet** and **Ask the agent about this comparison** open Chat and send a ready-made message at
once. It holds the calculated result and the limits, never the edited plan of part 3, and tells the agent to advise first and
not to apply or play anything. The panel shows all text as plain text and never as HTML (it does not use `innerHTML`).

All three parts work in a locked or view-only session. The agent buttons need an operator session, a chat that is ready,
which includes a configured AI provider, and a result to send. Locking turns them off and keeps what you typed. The panel
calls no operation of the server. If the server lists related ones, it only names them. It is hidden in native mode.

### Phase, polarity & crossover group delay

**Phase, polarity & crossover group delay** on **Measure** · Measurements (`#phase`) shows how two channels add up around a
crossover, when a chain of filters is audibly late, and checks an edited plan. It is strictly read-only: everything is calculated
in the browser from what you enter, every report is marked `applied: false` and `live_sound_changed: false`, and nothing is saved,
applied or sent to a device. It never plays sound. **A cancellation is never a reason for an EQ boost, and a tweeter always needs
its high-pass filter of at least 800 Hz.**

**Polarity and summation.** Choose an example, or enter your own values: the channels (left and right, sub and main, or woofer and
tweeter), the crossover type (LR2, LR4, BW2, BW4 or none) and frequency, how much later the second channel arrives, and the
polarity and level of each channel. Woofer and tweeter also take a separate tweeter high-pass. You can paste a measured phase
difference, one point per line; it replaces the calculated phase. Press **Evaluate the sum**. The page shows:

- **Verdict.** *Aligned*, *partial loss* (more than 1 dB below the in-phase sum) or *CANCELLATION* (more than 6 dB), with the
  warnings and what to change.
- **At the crossover.** The level of the sum, how far it is below the in-phase sum, the phase difference and the ripple around it.
- **Recommended.** The smallest change of delay and polarity that aligns the channels, and the level to expect.
- **Both polarities** at the present delay, side by side in a table.
- **Curves.** The level of the sum as it is, as recommended and with the polarity of the second channel turned, and the phase
  between the channels, from a quarter to four times the crossover frequency.

As a rule, LR2 and BW2 need one of the two bands inverted, and LR4 and BW4 do not. Aligned, Linkwitz-Riley bands add up to 0 dB at
the crossover and Butterworth bands to +3 dB.

**Group delay and measured dips.** Add up to 32 filters and boxes: high-pass, low-pass, sealed box, ported box with or without its
leakage Q, and all-pass. The frequency range and the number of points can be changed. You can also paste a measured response of 8 to
512 points with its level and its phase or excess phase. Press **Analyze group delay**. The page shows:

- **Group delay.** The highest and the worst value, the audible ranges, and a curve against the audibility threshold: one cycle in
  the bass and 1.6 ms from 625 Hz up. The verdict says whether to expect bass overhang, transient smear, both or neither.
- **Measured dips.** The depth of each dip of 3 dB or more and its kind. *Minimum phase* behaves like a resonance or a weak
  reflection, *not minimum phase* is a cancellation that EQ cannot repair, and *inconclusive* needs a better measurement. No kind
  justifies a boost. The measured level and phase are drawn too.

One slider per result reads its curves at the same frequency, also with the arrow keys. The values of the calculated curves are also
in a table. Each part gives its plan and its report as JSON with a copy button. Without HTTPS the browser may not allow copying; the
text is then selected instead.

**Audit a plan (fail-closed).** Press **Use the results above**, or paste a plan or a whole report as JSON, and change it. The audit
works everything out again from the inputs. Results that the inputs do not give fail, and so does what is unknown, unreadable, marked
as applied or live, or larger than 1 MiB. A plan with a cancellation passes only if it contains the recommended change that removes
it.

These limits always hold:

| Value | Limit |
|---|---|
| Delay | 0 to 200 ms, never negative; a recommended change is at most 20 ms, on the channel that is early |
| Level and EQ gain | 0 dB or less: only cuts |
| High-pass of a bi-amped tweeter | At least 800 Hz; a lower one is refused, and a missing one fails the audit |
| Cancellation in an audited plan | At most 6 dB below the in-phase sum at the crossover |

The results come from ideal filters and drivers, so they are a starting point. Measure before and after every change.

The rules, messages and rounding are those of `garage_audio/phase_advisor.py`; `web/tests/phase-panel.test.js` compares both with
fixed, random, tampered and hostile inputs. Pasted JSON is read as Python reads it: of equal names the last one counts, and `NaN`
and `Infinity` are read and then refused. [Phase advisor](phase-advisor.md) explains the calculation, the audit and the
limitations.

**Ask the agent about this sum** and **Ask the agent about this group delay** open Chat and send a ready-made message at once. It
holds the calculated result and the limits, never the edited plan of part 3, and tells the agent to advise first and not to apply
or play anything. The panel shows all text as plain text and never as HTML (it does not use `innerHTML`).

All three parts work in a locked or view-only session. The agent buttons need an operator session, a chat that is ready,
which includes a configured AI provider, and a result to send. Locking turns them off and keeps what you typed. The panel
calls no operation of the server. If the server lists related ones, it only names them. It is hidden in native mode.

### Stereo imaging, early reflections & comb filtering

**Stereo imaging, early reflections & comb filtering** on **Measure** · Measurements (`#imaging`) shows where the first
reflections of two speakers come from, which frequencies they cancel at the seat, whether both channels are alike there, and
checks an edited plan. It is strictly read-only: everything is calculated in the browser from what you enter, every report is
marked `applied: false` and `live_sound_changed: false`, and nothing is saved, applied or sent to a device. It never plays sound.
**Never boost a null: the reflection grows with the direct sound, so move the speaker or the seat, or treat the surface.**

**Room, speakers and seat.** Choose an example, or enter your own values in metres, seen from the seat, facing the speakers:

- **Room.** Length, width and height.
- **Left speaker, right speaker, and seat at ear height.** Each from the left wall, from the front wall (the wall behind the
  speakers) and above the floor. A speaker is measured at its acoustic centre.
- **Optional.** The height of a workbench, the speed of sound (343 m/s if empty) and the absorption of each surface, from 0
  (reflects everything) to 1 (absorbs everything). An empty absorption counts as a bare garage.

Press **Calculate imaging**. After that, every change is calculated at once. A value that is refused shows its reason instead of a
result.

**Early reflections and comb filtering.** The page shows:

- **Verdict.** *COMB FILTERING RISK* (a strong reflection arrives within less than 5 ms), *early reflections present* (only later
  ones, up to 20 ms) or *well controlled*. A reflection is strong from -15 dB against the direct sound.
- **Speakers, seat and side wall reflections from above.** The room with both speakers, the seat and the side wall reflection of
  each speaker, also as a straight line from its mirror image behind the wall. A dashed ring marks the seat with equal paths if
  yours is off centre.
- **Comb filter nulls of every reflection.** One row per reflection on a logarithmic axis from 20 Hz to 20 kHz. The longest mark
  is the first null, the others are its odd multiples. Weak or late reflections are faint, and a solid bar has more nulls than can
  be drawn.
- **What to treat, the loudest first.** For each strong reflection, the mirror point and what to do there.
- **Values of every reflection** in a table: extra path, delay, level, first null and peak, zone and mirror point.

**Reflection to inspect** chooses a reflection in both drawings, and **Read its comb filter at one frequency** reads its level and
the nearest null. Both work with the keyboard. On the drawing of the nulls you can also move the pointer to read a frequency and
press a row to choose it.

**Stereo triangle and symmetry.** The verdict is *symmetric*, *slightly asymmetric* or *ASYMMETRIC*. The page shows the stereo
angle (55 to 65° is good), the differences in arrival time and level, the shift of the phantom centre and the side wall reflections
of both channels. To correct it, move the seat by the distance shown. If nothing can be moved, use the delay and trim shown for the
nearer speaker, but not both corrections together. The workbench does not count here.

The plan and both reports are shown as JSON with a copy button. Without HTTPS the browser may not allow copying; the text is then
selected instead.

**Audit a plan (fail-closed).** Press **Use the results above**, or paste a plan or a whole report as JSON, and change it. The audit
works everything out again from the inputs and lists all its checks. A value that the inputs do not give fails, and so does what is
missing, unknown, unreadable, nested too deeply or larger than 1 MiB.

These limits always hold:

| Value | Limit |
|---|---|
| Suggested delay | Never negative, and only on the speaker that arrives first |
| Suggested trim | 0 dB or less, and only on the louder speaker |
| Gain, boost or trim in an audited plan | Above 0 dB fails |
| Delay in an audited plan | Below 0 fails |
| Audited plan or report | Must be marked `applied: false` and `live_sound_changed: false`; a field that says it plays, applies or writes something fails |

The model has flat walls and first reflections only, so the results are a starting point. Measure before and after every change.

The rules, messages and rounding are those of `garage_audio/imaging_advisor.py`; `web/tests/imaging-panel.test.js` compares both
with fixed, random, tampered and hostile inputs. Pasted JSON is read as Python reads it: of equal names the last one counts, and
`NaN` and `Infinity` are read and then refused. [Imaging advisor](imaging-advisor.md) explains the formulas, the audit and the
limitations.

**Ask the agent about these reflections** and **Ask the agent about this stereo image** open Chat and send a ready-made message at
once. It holds the calculated result and the limits, never the edited plan of part 4, and tells the agent to advise first and not
to apply or play anything. The panel shows all text as plain text and never as HTML (it does not use `innerHTML`).

All four parts work in a locked or view-only session. The agent buttons need an operator session, a chat that is ready, which
includes a configured AI provider, and a result to send. Locking turns them off and keeps what you typed. The panel calls no
operation of the server. If the server lists related ones, it only names them. It is hidden in native mode.

### Hardware BOM, budget & signal-chain compatibility

**Hardware BOM, budget & signal-chain compatibility** on **Measure** · Measurements (`#bom`) shows whether a DAC, amplifiers,
speakers and cables fit together, what a parts list costs against a budget and what it lacks, and checks an edited plan. It is
strictly read-only: everything is calculated in the browser from what you enter, every report is marked `applied: false` and
`live_sound_changed: false`, and nothing is bought, ordered, saved, applied or sent to a device. It never plays sound.
**Install a capacitor in series with every directly driven tweeter before the first power-up.**

**Signal-chain compatibility.** Choose an example, or enter your own values:

- **Topology, listening distance and tweeter protection frequency.** 2.0, 2.1, bi-amplified, or bi-amplified with a subwoofer.
- **DAC.** Output channels, output type, highest output voltage and sample rate.
- **Amplifiers**, up to 16. Name, channels, power at 8 and 4 ohm, minimum load, input for full power and input type.
- **Speakers**, up to 32. Name, role, impedance, RMS rating and sensitivity. Every speaker is one entry on an amplifier channel of
  its own. The channels are filled in the order of the roles, so list the amplifiers in the same order.
- **Cables and first power-up, optional.** Length and type of the interconnects, length (one way) and gauge of the speaker cable,
  the tweeter protection capacitor, a measurement microphone and ground-fault protection (GFCI).

Press **Check the signal chain**. After that, every change is calculated at once. A value that is refused shows its reason instead
of a result. The page shows:

- **Verdict.** *Compatible: yes* means that no check failed, **not** that it is safe to switch on. The status is *pass*,
  *warnings* or *FAIL*; read the warnings too.
- **Checks, from the DAC to the ear.** A checklist with one row for each of the 14 checks: pass, warning, FAIL or not checked. The
  first failure, or else the first warning, is chosen at the start. Choose a row with **Check to inspect** or press it to read its
  reason.
- **Figures.** Channels, the highest sound level at the seat and the role that limits it, cable loss and a suggested gauge. The
  sound level is a limit of the hardware, not a level to listen at.
- **Values of every part** in tables, with the recommended and the installed capacitor of each tweeter.

**Bill of materials and budget.** Enter the budget, the topology and up to 100 items with category, name, quantity, unit price and
whether you need them, then press **Evaluate the budget**. A price of 0 stands for something that is already there. The verdict is:

| Verdict | Meaning |
|---|---|
| *within budget* | The cost is at or below the budget |
| *over budget with the optional items* | It fits without the items listed under **Could be dropped or postponed** |
| *OVER BUDGET* | It does not fit even without the optional items that could be dropped |
| *INCOMPLETE* | The DAC, amplification, speakers or cables are missing |

Two charts break the cost down by category. **Cost against the budget** also has the total, and a dashed line marks the budget.
**Share of the cost against the usual share** has a pale band for the usual share, which is a rule of thumb. **Category to
inspect** chooses a category in both.

These rules protect the tweeters:

- **Tweeter capacitors there: No** always wins over a capacitor named in the list, and the page then says which item does not
  count. With **Not stated**, a capacitor named under *Cables & wiring* counts.
- End caps, dust caps, cap screws and names such as "no capacitor" do not count. Only the name is looked at, so check the list.
- A bi-amplified signal chain without a listed tweeter gets a warning even if a capacitor is stated, because it cannot be checked.
- The tweeter capacitors of a bi-amplified list are never suggested for dropping.

The plan and the report of both parts are shown as JSON with a copy button. Without HTTPS the browser may not allow copying; the
text is then selected instead.

**Audit a plan (fail-closed).** Press **Use the signal chain above** or **Use the budget above**, or paste a plan with `kind`,
`inputs` and `result`, and change it. The audit works everything out again from the inputs. What is missing, unknown, different,
unreadable, nested too deeply or larger than 1 MiB fails, and so does a plan that is not marked `applied: false` and
`live_sound_changed: false`. *Genuine: yes* says that the result follows from its inputs, not that the plan is good: the status of
the plan itself is shown beside it, and its risks are passed on as warnings.

The rules, messages and rounding are those of `garage_audio/bom_advisor.py`; `web/tests/bom-panel.test.js` compares both with
fixed, random, tampered and hostile inputs. Pasted JSON is read as Python reads it: `2.0` is not a whole number, of equal names the
last one counts, and `NaN` and `Infinity` are read and then refused. [BOM advisor](bom-advisor.md) explains the formulas, the
checks and the limitations. The ratings are taken as you state them, so check the data sheets.

**Ask the agent about this signal chain** and **Ask the agent about this budget** open Chat and send a ready-made message at once.
It holds the calculated result and the limits, never the edited plan of part 3, and tells the agent to advise first and not to
order, apply or play anything. The panel shows all text as plain text and never as HTML (it does not use `innerHTML`).

All three parts work in a locked or view-only session. The agent buttons need an operator session, a chat that is ready, which
includes a configured AI provider, and a result to send. Locking turns them off and keeps what you typed. The panel calls no
operation of the server. If the server lists related ones, it only names them. It is hidden in native mode.

### AC power circuit budget & ground-loop isolation

**AC power, circuit load & ground-loop isolation** on **Measure** · Measurements (`#power`) shows whether one branch circuit
carries the audio gear next to tools and heaters, in which order to switch everything on and off, where hum comes from and which
remedy is safe, and checks an edited plan. Like the panels for [imaging](#stereo-imaging-early-reflections--comb-filtering)
(`#imaging`) and [hardware](#hardware-bom-budget--signal-chain-compatibility) (`#bom`), it is strictly read-only: everything is
calculated in the browser from what you enter, every report is marked `applied: false` and `live_sound_changed: false`, and nothing
is switched, saved, applied or sent to a device. It never plays sound.

**Three rules have no exception:**

- **The safety earth is never lifted.** No cheater plug, no 3-to-2 adapter, no cut or taped ground pin, not even for a test.
- **Ground-fault protection (GFCI, RCD) stays in service.** If it trips, find out why.
- **No larger breaker or fuse.** It protects the wire in the wall. If it trips, take loads off the circuit.

Leave all work on fixed wiring to a licensed electrician.

**Load on one circuit.** Choose an example, or enter your own values:

- **Circuit.** 15 or 20 A at 120 V, 16 A at 230 V, a British 13 A plug, or your own voltage and breaker up to 20 A. Also the length
  of the cable from the panel (one way), 14 or 12 AWG copper, and whether the circuit has ground-fault protection.
- **Loads**, up to 32. A typical device, or your own name, category and watts. An empty field uses the value that it shows. All
  values are for one unit, and the quantity counts them. Use the nameplate if you can.

Press **Check the circuit**. After that, every change is calculated at once. A value that is refused shows its reason instead of a
result. The page shows:

- **Verdict.** *Safe to plan with: yes* means that no check failed, **not** that the wiring was inspected. The verdict is *pass*,
  *warnings* or *FAIL*; read the warnings too.
- **Load on the breaker.** A gauge with one bar each for what runs for hours, for everything running and for all peaks at once.
  Dashed lines mark the breaker and 80 % of it, the NEC limit for loads that run for three hours or more. The colours tell audio
  gear, motors and heaters, and lights and appliances apart.
- **Starting current, for a moment.** The worst single start and all starts at the same time, against the breaker, 3 times it (may
  trip) and 5 times it (likely trips). **Load to inspect**, or a press on a part of a bar, tells about one load in both charts.
- **Figures and advice.** Breaker load, what is left to the 80 % limit, worst start and voltage drop, and which tools and heaters
  share the circuit with audio gear or belong on a protected circuit of their own.
- **Order for switching on and off**, with the waits. Amplifiers go on last and off first.

**Hum and ground loops.** Enter the signal connection, what you hear or the measured frequency, the mains frequency, how many
circuits or outlets feed the audio gear, the USB connection, a TV or antenna line, and how far signal and power cables run side by
side. Then press **Find the cause**. The page shows:

- **Signal links and safety earth.** A drawing of the computer, the DAC, the amplifier and their outlets, with a dashed line for a
  loop through the signal cable. **Safe remedy to show** puts one of six remedies into the drawing: a balanced connection, an audio
  isolation transformer, a USB isolator, an optical link, one grounded power strip, or a pin-1 switch for the signal only. The
  safety earth of every device stays connected in every drawing.
- **Likely causes**, in points. The points put the causes in order; they are not probabilities.
- **What to do, in this order.** Every safe remedy once, the one for the most likely cause first.

You can also enter up to 16 fixes that you think about, in English. One that would lift the safety earth, bypass ground-fault
protection or fit a larger breaker or fuse is *REFUSED*, and the diagnosis fails. *No known danger recognized* is **no proof that a
fix is safe**: the check looks for known phrases and does not understand them.

Both reports are shown as JSON with a copy button. Without HTTPS the browser may not allow copying; the text is then selected
instead.

**Audit a plan (fail-closed).** Press **Use the circuit above** or **Use the diagnosis above**, or paste a whole report, and change
it. The audit works everything out again from the inputs. What is missing, unknown, different, unreadable or larger than 1 MiB
fails, and so does a plan that is not marked `applied: false` and `live_sound_changed: false`, or that has a dangerous fix in any
of its texts. A genuine report keeps its own verdict, so an overloaded circuit also fails its audit. The audit does not say that
the inputs describe the real wiring.

The rules, messages and rounding are those of `garage_audio/power_grounding_advisor.py`; `web/tests/power-panel.test.js` compares
both with fixed, random, tampered and hostile inputs and phrases. Pasted JSON is read as Python reads it: `2.0` is not a whole
number, of equal names the last one counts, and `NaN` and `Infinity` are read and then refused.
[Power and grounding advisor](power-grounding-advisor.md) explains the formulas, the checks and the limitations.

**Ask the agent about this circuit** and **Ask the agent about this noise** open Chat and send a ready-made message at once. It
holds the calculated result and the safety rules, never the edited plan of part 3, and tells the agent to advise first and not to
switch, apply or play anything. The panel shows all text as plain text and never as HTML (it does not use `innerHTML`).

All three parts work in a locked or view-only session. The agent buttons need an operator session, a chat that is ready, which
includes a configured AI provider, and a result to send. Locking turns them off and keeps what you typed. The panel calls no
operation of the server. If the server lists related ones, it only names them. It is hidden in native mode.

### Speaker wire gauge, cable run & interconnect loss

**Speaker wire gauge, cable run & interconnect loss** on **Measure** · Measurements (`#cabling`) shows whether a speaker wire is
thick enough and allowed where it runs, whether a signal cable loses treble or can pick up hum, and checks a result that comes from
somewhere else. Like the panels for [hardware](#hardware-bom-budget--signal-chain-compatibility) (`#bom`) and
[AC power](#ac-power-circuit-budget--ground-loop-isolation) (`#power`), it is strictly read-only: everything is calculated in the
browser from what you enter, every report is marked `applied: false` and `live_sound_changed: false`, and nothing is measured,
saved, applied or sent to a device. It never plays sound.

**Before you touch any wiring:**

- **Switch the system off and unplug it.** Leave mains wiring to an electrician.
- **No unrated lamp cord or zip cord in a wall or ceiling.** Use CL2 or CL3 rated cable there. The local code has the last word.
- **No speaker or signal cable in one conduit with AC**, and never lift a safety ground to cure hum.

**Speaker wire run.** Choose an example, or enter your own values:

- **Needed.** The length of the cable, one way, in feet or metres, the gauge from 10 to 22 AWG, and the nominal impedance.
- **Conductor, routing and jacket.** Copper or copper-clad aluminum (CCA); exposed, in a wall, in a conduit or overhead in the
  garage; and the rating of the jacket. They start as copper, exposed and no rating.
- **Optional.** The minimum impedance, the damping factor of the amplifier (200 if empty) and the continuous power. Give the
  minimum impedance if you know it, because the limits then count there.

Press **Check the speaker wire**. After that, every change is calculated at once. A value that is refused shows its reason instead
of a result. The page shows:

- **Verdict.** *Suitable*, *improve* or *DO NOT USE AS IS*, with a badge for each trouble. *Suitable* judges only the values that
  you gave.
- **Fire safety.** A red warning if the cable runs in a wall or overhead and its jacket has no rating.
- **Level lost in the cable.** A bar at the nominal and one at the minimum impedance. Dashed lines mark 0.42 dB, where the cable
  has 5 % of the impedance and is too thin, and 1 dB, above which it should not be used.
- **Damping factor** at the amplifier and at the speaker. It is not judged.
- **Figures and advice.** The recommended copper gauge, the resistance there and back, and the heat in the cable. CCA always gives
  a warning: it has 1.58 times the resistance of copper, like copper about 2 AWG thinner.

**Interconnect run.** Enter the connection (balanced XLR or TRS, unbalanced RCA or TS), the length, the output impedance of the
source, the capacitance of the cable in pF per metre and the AC wiring alongside. The input impedance of the load is 10000 ohm if
empty. A capacitance per foot times 3.281 is the value per metre. Then press **Check the interconnect**. The page shows:

- **Treble roll-off of the cable.** The loss over the frequency, with the value at 20 kHz. More than 0.5 dB there is a warning, and
  3 dB or more means *DO NOT USE AS IS*.
- **Hum risk**: *low*, *moderate* or *high*, with the points that lead to it. AC wiring alongside and a long run (over 5 m
  unbalanced, over 30 m balanced) add points, and a balanced line takes one off. This is a rule of thumb, not a level that you could
  measure, and it does not find a ground loop; the [AC power panel](#ac-power-circuit-budget--ground-loop-isolation) helps with
  that.

Both reports are shown as JSON with a copy button. Without HTTPS the browser may not allow copying; the text is then selected
instead.

**Audit a plan (fail-closed).** Press **Use the speaker wire above** or **Use the interconnect above**, or paste
`{"inputs": ..., "result": ...}` with a whole result. The audit works everything out again from the inputs. What is missing,
unknown, different, unreadable or larger than 1 MiB fails, and so does a plan in which `applied` or `live_sound_changed` is
anything but `false`. *Genuine: yes* means that the result follows from its inputs, **not** that the cable is good: the genuine
result of a bad cable passes with *Stated risk* warnings, and *Worked out again* shows its verdict. The audit does not say that the
inputs describe the real cable.

The rules, messages and rounding are those of `garage_audio/cabling_advisor.py`; `web/tests/cabling-panel.test.js` compares both
with fixed, random, tampered and hostile inputs. Pasted JSON is read as Python reads it: `12.0` is not a whole number and so no
gauge, of equal names the last one counts, and `NaN` and `Infinity` are read and then refused.
[Cabling advisor](cabling-advisor.md) explains the formulas, the thresholds and the limitations.

**Ask the agent about this speaker wire** and **Ask the agent about this interconnect** open Chat and send a ready-made message at
once. It holds the calculated result and the safety rules, never the pasted plan of part 3, and tells the agent to advise first and
not to apply or play anything. The panel shows all text as plain text and never as HTML (it does not use `innerHTML`).

All three parts work in a locked or view-only session. The agent buttons need an operator session, a chat that is ready, which
includes a configured AI provider, and a result to send. Locking turns them off and keeps what you typed. The panel calls no
operation of the server. If the server lists related ones, it only names them. It is hidden in native mode.

### Listening scenes and source routing

**Listening scenes & source routing** on **Listen** shows the [listening scenes](listening-scenes.md), applies
and reverts them, and inspects the [source routing rules](source-routing.md). It never starts playback. The
limits that always apply are at the top: cut-only EQ, limiter preserved, the 4-hour play cap (240 min) and a
volume ceiling that only lowers.

- **Scenes.** The active scene comes first, then the built-in and your custom ones. Badges show the kind,
  cut-only EQ, the duration or play cap, and the volume ceiling. A scene with a boost or a value outside the limits gets
  a safety warning and cannot be applied. *Changed since* means that the sound settings were changed after
  the scene; *not confirmed* means that the audio service did not answer.
- **Preview** lists the filters for mains and subwoofer, the subwoofer trim, the volume ceiling, the duration
  and the speaker-safety checks, and says whether the server would accept the scene now. It changes nothing. If
  the server cannot answer, you see the settings from the scene list.
- **Apply Scene** replaces the correction EQ, also a measured one, sets the subwoofer trim and lowers a higher
  volume to the ceiling. A change stops playback; press Play in your music app to hear it.
- **Revert to Previous** goes back one scene and also undoes later changes to the sound settings. It is off when
  there is nothing to go back to. After a failed change the panel reports the reason and rereads the state.
- **Ask Agent to Customize** opens Chat and sends a ready-made message at once. The message holds the scene ID
  and numbers, never names or descriptions. It tells the agent to stay inside the limits, to save a new custom
  scene and to ask you before it applies anything. It needs a configured AI provider.

**Source routing** lists the rules in the order in which they are tried, with source, time window, limits,
scene and state. Windows that run past midnight are marked *Overnight*. No rule is applied by itself.

- **Conflicts.** *Priority tie*: two overlapping rules have the same priority, so the ID decides. *Shadowed
  rule*: a rule can never win, because an earlier one always applies when it does. The page finds these itself
  and adds what the server reports. A rule that is not valid is named with the reason and not used.
- **Dry-run simulator.** Choose a source, a day and a local time to see which rule wins, all matching rules,
  the scene, the limits, what the strictest limit tightened, and conflicts. It is read-only: the page calculates
  it without asking the server, and nothing is changed or played.

The rules and conflicts come from `routing.list` and `routing.conflicts`, which the current dashboard server has. This
part only reads: add or change a rule with the `garage-audio routing` command, or press **Ask agent to set up routing**,
which sends a fixed message to Chat. With a server that does not list these operations, this part says that the rules are
not available.

Reading and changing scenes needs an operator session, so a view-only session sees a note instead of data. Press
**Refresh scenes and rules** after a change made elsewhere. A server without `scene_list` shows "Not available";
the rest of the page works as before. The panel is hidden in native mode.

### Chat

Chat talks to the [on-platform agent](agent-sdk.md).

- **Health and safety strip.** At the top, three badges show whether the agent is ready, what the last status
  read said about the audio service, and that the speaker-safety limits apply, for example "Direct-apply ·
  Speaker safety & 4h cap active". Point at the last badge to read each limit. The strip reports what the
  server answered, not whether sound can be heard.
- **Quick actions** above the message box send a ready-made question with one click, for example **Diagnose
  audio path**. The built-in ones only ask the agent to read. A draft you were typing comes back afterwards.
  They are off in a view-only session, while the page is locked, when no provider is set and while the agent
  is working. When the server sends no list, Chat uses its own.
- **Budget line.** Under the agent state, Chat shows how many runs are left this hour and today, and how
  many tokens are left today. A model on your own network has no token limit, so no tokens are shown.
  When a [limit](agent-sdk.md#budget) is used up, the line says until when the agent is paused, in your
  local time. The other controls still work. The line is hidden when no provider is set or the server
  reports no budget.
- **Saved conversation** lists every conversation with its title, number of messages, last activity and the
  number of *change calls*: tool calls that can change something, failed ones included. The line below shows the
  same for the open conversation. **New conversation** starts another one; the earlier ones stay.
- **Rename** asks for a title of up to 120 characters. Without one, the title is your first message.
- **Export JSON** downloads the transcript and the log of all tool calls. Recognized credentials are redacted,
  but your messages and room names are in it, so check the file before you share it
  ([contents](agent-sdk.md#export)).
- **Clear history** asks first, then removes the messages and the tool log but keeps the conversation.
- **Delete conversation** asks first and then removes the open conversation from the server. Neither can be
  undone, and changes the agent made stay in place.
- These four buttons need an operator session: a view-only session does not show them. They are off while the
  agent is working. If the server refuses, Chat shows the error and keeps the conversation. After
  "Agent session changed", press **Reload conversation** and try again.

**Tool activity.** Inside each turn, a timeline lists every tool call with its status (Running, OK or Error),
name and duration. Open **Details** to see the arguments and the start of the result, or the error. Recognized
credentials are redacted. Saved conversations show the same timeline; a call from an older version may have no
duration. While a reply streams from a server without `agent.context`, the details show only a short form of
the arguments; reload the page after an update so that page and server match.

**Changes made.** Under a reply, a card lists every change call of that turn: what it did, to what, whether
it worked and how long it took. It also appears when a run failed or was cancelled. A turn that only read
something has no card.

**Undo DSP change** appears on the last reply that changed the DSP settings, for example the EQ or a preset. One
click goes back one step and stops playback; press Play to hear the result. Before it acts, Chat checks that
nothing else has changed the DSP settings since. If something has, it undoes nothing and says so. The button
then disappears, as it does after a successful undo. A view-only session shows the card without the button.
Volume, playback and room changes have no undo button.

### Other controls

On Docker, the master level, subwoofer trim and legacy profile apply controls are not shown because
the server cannot offer them there. Saved profiles are applied from the Sound card instead. They appear only when the server reports
`legacy-native`. In a view-only session, controls that need the token are hidden and
each page offers **Unlock for changes**.

Older links such as `#check`, `#calibration`, `#improve`, `#verify` and `#advanced`
still work. `#connect` opens Listen while Chat is hidden, and `#tone` opens the Sound card.

To work through a measurement: **Rooms** (positions and goal) → **Measurements** (save
a quiet plan, import exports with their provenance) → **Profiles** (analyze, prepare a
proposal) → **Evidence** (compare). Synthetic files must be marked synthetic on import
and stay labelled that way. On plain HTTP the copy buttons may select text instead of
copying it.

This offline workflow has no production hardware capture/executor and no hardware sound approval, and it
does not apply its proposals. Default
server-attached UMIK/UMC planning and laptop REW imports are specifications/import
paths, not verified hardware capture. Source workflow details and exact named MCP
tools are in [agents.md](agents.md), [measurement-workflow.md](measurement-workflow.md)
and [API_CONTRACT.md](../API_CONTRACT.md). Obtain explicit attended sound authority
only after hardware identity/calibration/output mapping and safe capture support
are independently verified; this deployment grants none.

Current analysis revision 2 retains per-file timing/drift quality and predicted
pre/post target-fit metrics. Known absolute drift >100 ppm blocks proposals;
unknown drift remains explicitly provisional. Bounded cuts must improve aggregate
fit without worsening any position on sampled analysis-grid and original points.
An unresolved peak/no acceptable cut returns an honest leave-unchanged proposal.
Old derived revisions are suppressed on reads/lists, with recompute warnings;
select the session, Analyze imports, then Prepare offline proposal. Neither fresh
electrical validation nor sampled prediction establishes measured improvement.

## Job workspace and separate human verifier

Jobs are under Measure → Measurements. Open a disclosure before using what is in it.

Source jobs UI adds Activity/action manifest, actual readback/history, Cancel and
strictly gated Execute. Select a versioned plan, choose its position/channel, then
Prepare synthetic file/null job. Inspect the hash, signal bounds, deadlines and
immutable policy. Nothing is running or approved merely because it appears in
the dashboard. Production hardware stays disabled; file/null evidence is synthetic.
The new source interface is not a claim that its next release's LAN gates passed.

Bootstrap login always yields role `automation`. On the deployed container dashboard,
ALL human routes are unavailable, including via localhost:8098 publication or an
SSH tunnel. A matching loopback Host/Origin, forwarded headers, collapsed proxy
or accidentally configured verifier cannot change the wildcard listener boundary.
No human credential/approve controls may be offered on unknown/false readiness;
ordinary job prepare/read/cancel remains available. Separate native-fixture human login,
reauthentication, exact-manifest approval and revoke/logout use human-only HTTP
routes, never MCP or generic operations. Authentication is fresh for 60 seconds;
human sessions last at most 300 seconds, and approval expires no later than
60 seconds or session expiry. Logout/reauth, verifier/context changes, cancellation,
expiry and restart invalidate authority. The internal one-use grant is consumed
durably before spawning an owned child and is never returned to agents.

**No production human enrollment/provisioning was performed.** There is no
enrollment or bootstrap-elevation endpoint. An operator must separately provision
`GARAGE_HUMAN_AUTH_FILE` and a read-only accessible verifier outside application
state AND the automation credential directory. It must be an owned private regular
non-symlink file in a private owned directory. Current format is exactly
`user,realm,version,salt,password_hash,iterations`; password hashing uses PBKDF2
SHA256 (200000–1000000 iterations), separate strong password, hex salt/hash and
positive credential version. This describes separate native fixture prerequisites,
not permission to enroll a human on the deployed container. Never place the password, verifier or hashes in chat,
source, logs, release archives or MCP config. Review mounting/configuration and
realm isolation before any future manual provisioning; standard deployment does
not enroll a human. Missing verifier remains a prerequisite.

**Never enter an independent human password into the deployed port 8098, LAN or its SSH
tunnel.** Ordinary automation access through the retained tunnel is different from
human authority. Only a standalone native FILE/null fixture with an actual
127.0.0.1 listener and local loopback peer can offer approval, after separately
provisioned fixture identity and explicit positive server readiness. This is not
a new production port/listener or authorization to start a human service here.
Source authenticated `/api/status` and capabilities report `human_approval_available`
and `human_approval_unavailable_reason`; unknown/false readiness is fail-closed.
Local backend/UI executable fixtures and scoped safety review are complete;
this source change still needs frozen/deployed acceptance gates.
Even native-fixture approval scopes only synthetic
file/null work and can never enable speakers, microphone capture or profile apply.
An isolated dummy-human native test can prove actual FILE/null execution without
production enrollment; its evidence must stay separate. SSH/Docker administrators
remain trusted; URL/Host/Origin alone never establish confidentiality or authority.

The separate actual CamillaDSP FILE adapter proof uses new synthetic sweeps and
the existing stereo 2.1 profile: exact84000-frame output, bounded levels, unused
outputs zero. It is not a job-engine native DSP/FIFO integration or acoustic test.
Left/right sweeps also reach the sub sum, and dual-mono sub sweeps reach mains;
that normal playback profile stays unchanged. New manifest2 jobs instead use a
disposable isolated software branch and 23-channel FILE diagnostics; real native127
approved left/right/sub job tests passed with other outputs zero. This is not
hardware channel verification or a production FIFO bridge. Hardware jobs stay
unconditionally disabled; no device or native host service was opened.

Next packaging includes verified official CamillaDSP4.1.3 and a pinned Debian
Bookworm ALSA library, licenses and corresponding source provenance in `vendor/dsp`.
Root-owned fixed paths and child-only library lookup passed an isolated proof
image's actual synthetic FILE execution. Real integrated-job routing/guardian,
artifact-admission and parent-owned reaping tests also passed. Final frozen image,
LAN/SSH and isolated native UI acceptance are separate release gates.
No host packages, new ports, human provisioning or hardware access were added.

Verify actual authenticated health, useful safe state write/readback and persistence
after dashboard-only restart. Inspect MA/scanner identity/uptime before and after.
Browser desktop and phone-viewport checks are different from a physical-phone test.
Verify the actual LAN URL from the Mac (a separate LAN host), including login/status
at phone viewport size and rejected unauthenticated/bad-Host/bad-Origin/missing-CSRF
requests. A physical phone remains unverified until the user opens the LAN link.
Build/typecheck/HTTP alone prove neither browser journey nor hardware functionality.
Current inspected hardware lacks UMC/UMIK and native DSP policy service; no sound,
unmute, calibration or speaker-success claims are authorized by this deployment.
