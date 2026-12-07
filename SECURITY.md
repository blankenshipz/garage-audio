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
  Host and Origin checks; the ops MCP bearer token and its write, playback and measure
  gates; the remote MCP token validation;
* making an MCP tool or HTTP operation do more than its documented tier allows, in
  particular starting playback, raising volume or changing DSP without the required flag
  or human step;
* reaching the CamillaDSP websocket, the Soloist control port, the worker's event socket
  or the Music Assistant API from somewhere the design says cannot reach it;
* escaping the limits of a container role, or making a root component (the lifecycle
  owner, the guard, an installer or bootstrap script) act on attacker-chosen paths, images
  or devices;
* leaking a credential into logs, receipts, tool results or error messages;
* path traversal, unsafe archive handling or command injection anywhere.

Out of scope, because they are documented properties rather than defects:

* The dashboard uses plain HTTP, and trusted-LAN mode gives every device on that LAN an
  ordinary session without a token (see below).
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
3. Credentials: Spotify and Music Assistant account state, the dashboard token, MCP tokens.
4. The host: components that face the network should not be able to become root.

**Trust boundaries**

| Boundary | Mechanism |
|---|---|
| LAN to Music Assistant and Soloist | They run in a private network namespace with its own address. An nftables ruleset with a default-drop policy admits DHCP, mDNS and only the Spotify Connect pairing ports that the owner has verified. TCP 8095, 1234 and 1235 from the LAN are dropped (`garage_audio/audio_network.py`, `Carrier.start`) |
| Network to the audio interface | The device worker's container has `network_mode: none`. It receives audio through a PipeWire socket on a shared volume and play permission through a private event socket |
| Dashboard to the audio path | The dashboard container has no Docker socket and no sound device. It reaches the worker only through a read-only socket that accepts status, pause, stop and configuration operations |
| Agent to sound | The dashboard MCP server's playback tools are locked. The ops MCP server is read-only unless the operator sets `allow_write`, and needs `allow_playback` or `allow_measure` on top for anything audible |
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
* With `GARAGE_TRUSTED_LAN_AUTHORITY` set, **anyone who can reach that address gets an
  ordinary session without a token.** They can read room data and photos and use the
  ordinary controls ([dashboard.md](docs/dashboard.md), "Access and state"). They do not get the separate human
  authority that sound-making actions require; that is refused over plain LAN HTTP
  (`confidential_origin_required` in `garage_audio/webserver.py`).
* Set the variable to an empty value to require the token on the LAN as well. The token
  then crosses the LAN unencrypted at login.
* Requests must carry an exact configured `Host`, a same-origin `Origin`, and a CSRF token
  for state changes. Trusted-LAN mode accepts only RFC 1918 addresses.
* **Never expose port 8098 to the internet**, directly or through a port forward. For
  remote access use an SSH tunnel or a VPN you control.
* Treat a guest network or any network with untrusted devices as untrusted: do not enable
  trusted-LAN mode there.

### MCP servers

* The **dashboard MCP** server has no listener. Access is by SSH plus `docker exec`, so an
  account that can use it can already run Docker commands on the audio host, which is
  root-equivalent. The dashboard token never leaves the container.
* The **ops MCP** server binds to loopback and has no TLS. Its HTTP transport refuses to
  start without a bearer token read from a private file. Enabling `allow_write` lets a
  connected agent restart the owner and change DSP settings; `allow_playback` and
  `allow_measure` let it make sound with no per-action human approval. Its
  `get_containers` tool needs Docker socket access; grant that only if you accept that the
  server account becomes root-equivalent. One tool, `measure_calibration_fetch`, makes
  outbound HTTPS requests to an allowlisted host.
* The **remote MCP** connector is source only and not deployed.

### Do not publish control sockets

Never publish, proxy or forward the CamillaDSP websocket (TCP 1234), Soloist's control
port, or the PipeWire socket. They are unauthenticated and control the signal that reaches
your amplifier. Some ops MCP tools report `camilladsp_unreachable` in the Docker topology
for exactly this reason; that is the intended state.

### Credentials

Tokens live in private files (mode 0600, owned by the reading account) and are referenced
by path. Keep them out of `.env`, Git, issue reports, chat and MCP arguments. `state/`,
`secrets/` and `.env*` are ignored by Git (`.gitignore`); keep it that way in forks.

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
