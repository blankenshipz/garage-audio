# Security policy

## Supported versions

Only the latest release is supported. Fixes are made on `main` and shipped in the next
release; older releases are not patched.

| Version | Supported |
|---|---|
| Latest release (currently 0.1.0) | Yes |
| Anything older | No |

Garage Audio is an early, single-installation project. There is no security team and no
guaranteed response time.

## Reporting a vulnerability

**Please do not open a public issue for a security problem.**

Report it privately through GitHub's private vulnerability reporting: open the
repository's **Security** tab and choose **Report a vulnerability**. That creates a
private advisory visible only to you and the maintainer (Zach Blankenship, the repository
owner).

If the Security tab does not offer that button, private reporting has not been enabled for
the repository. In that case open a public issue that says only "I have a security report
and need a private channel", with no details, or contact the repository owner through the
contact information on their GitHub profile.

Include, as far as you can:

* what an attacker can do, and from where (same LAN, same host, a container, an MCP client);
* the affected file or component and the version or commit;
* steps to reproduce, ideally using the synthetic tests rather than real hardware;
* whether it can cause **sound at unexpected volume**, which this project treats as a
  safety issue as well as a security one.

Please redact your own addresses, host names, serial numbers and tokens. Never include a
real token or a token file.

## What counts

In scope:

* bypassing an authentication or authorisation check: the dashboard token, session, CSRF,
  Host and Origin checks; the bearer tokens of the Garage Audio and ops MCP
  servers; the ops MCP write, playback and measure switches; the remote MCP token validation;
* making an MCP tool or HTTP operation do more than its documented tier allows, in
  particular getting past a [fixed speaker-safety limit](#what-an-agent-can-do), a switch the
  owner has turned off, or `require_approval`;
* reaching the CamillaDSP websocket, the Soloist control port, the worker's event socket
  or the Music Assistant API from somewhere the design says cannot reach it;
* escaping the limits of a container role, or making a root component (the lifecycle
  owner, the guard, an installer or bootstrap script) act on attacker-chosen paths, images
  or devices;
* leaking a credential into logs, receipts, tool results or error messages;
* path traversal, unsafe archive handling or command injection anywhere.

Out of scope, because they are documented properties rather than defects:

* The dashboard uses plain HTTP, and trusted-LAN mode gives every device on that LAN a
  view-only session without a token (see below).
* A connected agent or MCP client changes settings and plays sound without asking, inside the
  fixed limits. That is the default (see below).
* A member of the `docker` group, or anyone with root on the host, controls everything.
* Vulnerabilities in Music Assistant, CamillaDSP, PipeWire, Squeezelite, Docker or other
  upstream projects. Report those upstream. Do tell us if this project's use or pinned
  version makes one exploitable.
* Denial of service by someone who is already on the trusted LAN.

## Threat model in brief

This summarises the design described in [architecture](docs/design/architecture.md),
[dashboard.md](docs/dashboard.md), [ops-mcp.md](docs/ops-mcp.md) and
[container-audio.md](docs/container-audio.md). It states what the code is written to do.
None of it has had an independent security review, and the project has run on one host.

**What the design tries to protect**

1. The speakers and the people near them: no component should produce sound, or louder
   sound, without the documented authority.
2. The audio interface: only one process, in one container with no network, may open it.
3. Credentials: Spotify and Music Assistant account state, the dashboard token, MCP tokens,
   AI provider keys.
4. The host: components that face the network should not be able to become root.

**Trust boundaries**

| Boundary | Mechanism |
|---|---|
| LAN to Music Assistant and Soloist | They run in a private network namespace with its own address. An nftables ruleset with a default-drop policy admits DHCP, mDNS and only the Spotify Connect pairing ports that the owner has verified. TCP 8095, 1234 and 1235 from the LAN are dropped (`garage_audio/audio_network.py`, `Carrier.start`) |
| Network to the audio interface | The device worker's container has `network_mode: none`. It receives audio through a PipeWire socket on a shared volume and play permission through a private event socket |
| Dashboard to the audio path | The dashboard container has no Docker socket and no sound device. It reaches the worker only through a control socket that accepts status, pause, stop, configuration and measurement operations. The worker checks its own limits on each one |
| Agent to sound | **There is no approval step by default.** Access is the boundary: SSH, the bearer token or the dashboard token. Whoever has it can play sound and change settings, inside [limits that no tool can raise](#what-an-agent-can-do) |
| Unprivileged to root | Root-run code reads its inputs only from root-owned, non-writable paths, pins them by sha256, and accepts only local image ids (`garage_audio/audio_boot.py`) |

## Things you should know before deploying

### Components that run as root

* The **lifecycle owner** (`garage-audio-network.service`, `scripts/audio-lifecycle.py`) and
  its **guard** (`garage_audio.audio_network`). They create network namespaces, run
  `docker`, `nsenter`, `nft`, `ip`, `busybox udhcpc` and `tcpdump`, add host routes, and
  rewrite two network fields in Music Assistant's `settings.json`.
* The **installers and bootstrap scripts**: `scripts/install-audio-network.py`,
  `scripts/bootstrap-container-audio.py` (udev rules, a system account, device node
  ownership), `scripts/install-ma-enrollment.py`, and the Music Assistant enrollment
  helper `garage_audio.ma_enrollment_installer`.
* One container, `audio-volume-init`, runs as uid 0 with three capabilities (`CHOWN`,
  `FOWNER`, `DAC_OVERRIDE`), no network, once per generation, to set ownership on the
  shared volumes (`compose.audio.yaml`).
* In the legacy native generation: `scripts/provision.py`, the root DSP service, and
  `garage_audio/spotify_socket_guard.py`, which loads a cgroup connect filter into the
  kernel.

Read these before running them. They were written for one host and fail closed on
anything unexpected, but "fails closed on the author's machine" is not an audit.

Every other role runs as an unprivileged uid with all capabilities dropped and
`no-new-privileges`; all of them except Music Assistant also have a read-only root
filesystem (the Compose files).

### The dashboard on your LAN is plain HTTP

* The dashboard listens on port 8098 of the host's LAN address and on loopback. There is
  no TLS.
* With `GARAGE_TRUSTED_LAN_AUTHORITY` set, **anyone who can reach that address gets a
  view-only session without a token.** They can read room data, photos, measurements,
  system and playback status, the setup configuration and the on-platform agent's
  conversations, stop or pause the speakers, and connect Music Assistant. Where the dashboard
  has `MA_TOKEN_FILE` (set by `compose.dashboard-enrollment.yaml`), they can also read the
  Music Assistant player names and, with `GARAGE_MA_PLAYER_ID` set, the titles in the garage
  player's queue. The current track is among them, but not marked. The dashboard pages do not
  show the track to a view-only session, but the API answers (`VIEWER_READ_OPERATIONS` in
  `garage_audio/application.py`). They cannot change settings, start playback or use the agent
  ([view-only and operator sessions](docs/dashboard.md#view-only-and-operator-sessions)).
* Entering the dashboard token gives an operator session, which can change settings, start
  playback and use the agent.
* Set the variable to an empty value to require the token on the LAN as well. The token
  then crosses the LAN unencrypted at login.
* Requests must carry an exact configured `Host`, a same-origin `Origin`, and a CSRF token
  for state changes. Trusted-LAN mode accepts only RFC 1918 addresses.
* **Never expose port 8098 to the internet**, directly or through a port forward. For
  remote access use an SSH tunnel or a VPN you control.
* Treat a guest network or any network with untrusted devices as untrusted: do not enable
  trusted-LAN mode there.

Two test files guard these rules over real HTTP on loopback. `tests/trusted_lan.py` pins the exact
list of operations that a view-only session may call, and checks that every other operation is
refused with `operator_session_required` before it reaches the application.
`tests/dashboard_sessions.py` covers login throttling, and DNS rebinding: a request whose `Host` is
not exactly a configured one is refused. It also covers session capacity, HTTPS origins and which
addresses may be configured. **CI does not run either file today.** They need `jsonschema`, so they
cannot join the standard-library runner, and adding them to the `python-dependency-tests` job in
`.github/workflows/ci.yml` is pending. Until then, run them by hand, isolated, in an environment
with `requirements.lock` installed. In this isolated setup, two listener tests in `trusted_lan.py`
are skipped because they need a non-loopback address:

```sh
for t in trusted_lan dashboard_sessions; do
  unshare -rn sh -c 'ip link set lo up; PYTHONPATH=. exec .venv/bin/python -B "tests/$1.py"' sh "$t"
done
```

### What an agent can do

This applies to every MCP client and to the on-platform agent.

**Changes apply directly.** An agent can start playback, set the volume anywhere from 0 to
100, change EQ, crossover and presets, and play measurement signals, with no approval record
and no confirmation. Where the server has the host access for it, it can also restart the
audio stack.

**These limits always apply on the supported Docker stack.** They are enforced in the tools and
the device worker, and no tool can raise them:

| Limit | Value |
|---|---|
| Correction EQ | Cut-only: -12 to 0 dB, at most six filters per channel |
| Protection limiter | Always the last stage on every output, at -1 dBFS by default; only the root-owned policy can move it, between -12 and -0.1 dBFS |
| Measurement signals | Peak at -12 dBFS or lower |
| Playback | The worker stops the music 4 hours after it started. Pausing does not extend that, and a pause of more than 10 minutes ends playback. A new Play after a stop starts a new 4 hours |

These are electrical and digital limits, not a loudness guarantee: they do not know your
amplifier's gain or your speakers. Set the amplifier so that full volume is safe.

**To allow less:**

* On the Docker stack, for every client: the root-owned `/etc/garage-audio/tuning/tuning.json`
  with `hardware_apply: false` (no DSP changes) or `measurement: false` (no measurement
  signals). **With no file, both are allowed.** An unusable file refuses both, and playback too. A
  valid file does not restrict playback or volume.
* For the ops MCP server only: `allow_write`, `allow_playback` and `allow_measure`. All three
  **default to `true`** (`garage_audio/ops_mcp/config.py`), so a configuration that leaves them
  out is writable. `allow_write: false` makes it read-only. `require_approval: true` requires a
  record that a human writes as root for each DSP change and measurement session.
* For the remote connector: `GARAGE_REMOTE_READ_ONLY=true`, or tokens without `garage:control`.

The Garage Audio MCP server has no read-only mode of its own.

### MCP servers

* **Garage Audio MCP** (`garage_audio/mcp_server.py`), the main server, has two transports:
  * **stdio** (default): no listener. Access is by SSH plus `docker exec`, so an account that can
    use it can already run Docker commands on the audio host, which is root-equivalent. The
    dashboard token never leaves the container.
  * **HTTP** (`--transport http`): listens on `127.0.0.1:8770` by default and has no TLS. It
    refuses to start without a bearer token of at least 32 characters. **Anyone with that token
    controls the system.** Only a warning is logged if you bind it to another address with
    `--host`; use an SSH tunnel or a TLS proxy you control instead. Do not reuse the dashboard
    token.
* **Ops MCP** runs on the audio host over stdio, or over HTTP on `127.0.0.1:8766` with the same
  bearer token rule and no TLS. Its `get_containers` tool needs Docker socket access; grant that
  only if you accept that the server account becomes root-equivalent. One tool,
  `measure_calibration_fetch`, makes outbound HTTPS requests to an allowlisted host.
* The **remote MCP** connector is source only and not deployed.

Tool results can contain room names, notes, track titles and log lines. An MCP client normally
passes them to its own AI provider.

### The on-platform agent and your data

The dashboard's agent is **off until you configure a provider** ([agent-sdk.md](docs/agent-sdk.md)).
Once it is on, each request sends the following to that provider, which may be an external
company:

* the system prompt and the tool descriptions;
* your messages and the rest of the conversation, tool calls included;
* tool results: system state, room names and notes, measurement data, track and player names, host
  log lines, ids and IP addresses.

Known credential shapes in tool results are replaced with `[redacted]` before the result is stored or
sent ([details](docs/agent-sdk.md#tool-results)). Other kinds of secret are not found, and nothing
you type into a message is changed.

Room photos are not sent. The provider's own terms decide what it keeps, and it may bill you. To
keep the data on your network, point `GARAGE_AGENT_BASE_URL` at a model server of your own.

The agent refuses new messages above an hourly and a daily [budget](docs/agent-sdk.md#budget) of
runs and tokens, and one run can repeat volume, transport, play and measurement tools only a few
times. So a loop or a client that keeps calling `agent_ask` cannot run up an unbounded bill.
The token count is what the provider reports; also set a spending limit at the provider.

Text from outside, such as track titles and imported files, reaches the model. It is stripped of
control and invisible characters and marked as untrusted, and the agent is told to treat it as data.
That is not a guarantee; the fixed limits above, which no text can change, are what protects the
speakers.

Conversations are stored in the dashboard state directory. `garage-audio backup` includes them,
and a view-only LAN session can read them.

### Do not publish control sockets

Never publish, proxy or forward the CamillaDSP websocket (TCP 1234), Soloist's control
port, or the PipeWire socket. They are unauthenticated and control the signal that reaches
your amplifier. Some ops MCP tools report `camilladsp_unreachable` in the Docker topology
for exactly this reason; that is the intended state.

### Credentials

**Never commit a credential**, and keep them out of issue reports, chat, MCP arguments and
client configuration files.

* **Tokens** (dashboard, Music Assistant, MCP) belong in private files: mode 0600, owned by the
  account that reads them. The configuration refers to them by path.
* **AI provider keys** can go in either of two places:
  * the file `agent-token`, mode 0600, in `GARAGE_DASHBOARD_AUTH_DIR`. This is the better choice:
    the key stays out of the container's environment, which `docker inspect` shows;
  * `.env`, or the frozen environment file on the owner-managed stack, as `ANTHROPIC_API_KEY`,
    `OPENAI_API_KEY` or `GARAGE_AGENT_API_KEY`. That file is then a secret: set it to mode 0600.
* `state/`, `secrets/`, `.env` and `.env.*` are ignored by Git, except `.env.example`, which holds
  placeholders only. Keep it that way in forks.
* `garage-audio backup` leaves out files whose names mark them as credentials, but the archive is
  still private: it is not encrypted, and it holds your device serial and conversations.

### Supply chain

* Python dependencies are pinned by version in `requirements.lock`, **without hashes**.
  One (`camilladsp`) is fetched as a source archive from GitHub.
* Base images are pinned by digest. `Dockerfile.audio` installs distribution packages
  without version pins.
* `vendor/` contains a prebuilt CamillaDSP binary and an ALSA library package, each
  verified against a recorded sha256 at image build time
  ([vendor/dsp/PROVENANCE.md](vendor/dsp/PROVENANCE.md)).
* The Soloist receiver binary is not part of this repository. The owner pins it by sha256
  but its provenance is not documented here.
* No images are published; you build your own.

## Disclosure

Once a report is confirmed, the fix will be released and the advisory published with
credit to the reporter, unless you ask not to be named. Please give the maintainer a
reasonable time to respond before disclosing publicly; this is a spare-time project.
