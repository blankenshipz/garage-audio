# Set up your MCP client

Copy a template, replace the placeholders, and check that your AI client reaches Garage Audio. This page covers Claude Desktop, Cursor,
Claude Code, and any of them over SSH to another computer. It connects the **ops MCP server** (`garage-audio-ops`), read-only.

| You have | Template | Go to |
|---|---|---|
| Claude Desktop, server on the same computer | [`claude-desktop.json`](../../examples/mcp-clients/claude-desktop.json) | [Claude Desktop](#claude-desktop) |
| Cursor, server on the same computer | [`cursor-mcp.json`](../../examples/mcp-clients/cursor-mcp.json) | [Cursor](#cursor) |
| Claude Code, server on the same computer | [`claude-code.mcp.json`](../../examples/mcp-clients/claude-code.mcp.json) | [Claude Code](#claude-code) |
| Any of these, server on the audio host | [`tailscale-ssh-stdio.json`](../../examples/mcp-clients/tailscale-ssh-stdio.json) | [Remote over SSH](#remote-over-ssh-or-tailscale) |

**Status:** the templates were checked against the server's code, not by connecting each client. Where a client keeps its file, and which
keys it reads, is up to that client and can change. If this page and your client's documentation disagree, follow the client.

**There is a second server.** `garage-audio` (`python -m garage_audio.mcp_server`, started with `sh scripts/dashboard-mcp`) is the
canonical one for playing music and controlling the whole running system. It needs a running dashboard and has no read-only mode. Its
entries are in [Connecting MCP clients](mcp.md). The ops server is the better first connection: it can be read-only, and its planners need
no audio hardware.

### Placeholders

| Placeholder | Replace with |
|---|---|
| `/absolute/path/to/garage-audio` | Your checkout, on the computer that runs the client |
| `/absolute/path/to/ops-config.json` | The [configuration](#2-write-a-read-only-configuration), on the computer that runs the **server** |
| `/absolute/path/to/ops-state` | A private directory for the server's records, on the same computer as the configuration |
| `/opt/garage-audio` | The checkout on the audio host (SSH template only) |
| `garage-audio-host` | The SSH alias of the audio host |
| `192.0.2.10` | An address of the audio host. This one is reserved for documentation |

Write full paths. `~` and `$HOME` are expanded by a shell, and a client usually starts the server without one.

## Why Garage Audio is built agent-first

- **Agents are a main way to use it.** MCP servers expose the system as typed tools with descriptions, checked arguments and structured
  answers. There is also an optional [agent of its own](../agent-sdk.md) in the dashboard. It is source only, not deployed, and has been
  tested with scripted providers only ([status](../../README.md#status)).
- **The ops server has 188 tools, and 127 of them are read-only.** They inspect the system, and plan and check rooms, limiters,
  enclosures, amplifiers, cables and more. Every description starts with its access class, such as `[read-only]` or `[WRITE]`.
- **Control is direct, inside hard limits.** With the switches on, an agent changes the sound without an approval step. So the limits are
  in the code, not in a prompt: see [security and safety](#security-and-safety).

This page starts with the switches off. Turn them on when you want control, not to get connected.

## Prerequisites

Do this on the computer that will run the server: your own for the first three templates, the audio host for SSH.

**The server does not run on native Windows**, because it uses Unix-only file locking. From Windows, use the
[SSH template](#remote-over-ssh-or-tailscale). Linux is the supported platform; nobody has reported macOS.

### 1. Install the pinned dependencies

You need Python 3.13 or newer. In the checkout:

```sh
cd /absolute/path/to/garage-audio
python3 --version
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install --no-deps -e .
```

This includes the MCP SDK (`mcp==1.30.0`). The last line makes `garage_audio` importable from any directory.

### 2. Write a read-only configuration

```sh
mkdir -p -m 700 /absolute/path/to/ops-state
```

Save this as `/absolute/path/to/ops-config.json`:

```json
{
  "allow_write": false,
  "allow_playback": false,
  "allow_measure": false,
  "state_dir": "/absolute/path/to/ops-state"
}
```

**The three switches default to `true`.** Without this file, or if you leave one out, an agent can change things. Without `state_dir`, the
server uses `$XDG_STATE_HOME/garage-audio-ops-mcp` or `~/.local/state/garage-audio-ops-mcp`.

`GARAGE_OPS_MCP_*` environment variables are applied after the file and win. That is why the next step shows the effective values.

### 3. Validate it

```sh
/absolute/path/to/garage-audio/.venv/bin/python -m garage_audio.ops_mcp \
  --config /absolute/path/to/ops-config.json --check-config
```

It prints the effective configuration and exits with 0. Check that `allow_write`, `allow_playback` and `allow_measure` are all `false`. An
error is one line that starts with `garage-audio-ops-mcp:`, with exit status 2.

`--check-config` does not load the MCP SDK, so it can pass while the SDK is missing. This checks the SDK:

```sh
/absolute/path/to/garage-audio/.venv/bin/python -c 'import mcp; print("ok")'
```

## Quickstart by client

If the client's file already has an `mcpServers` object, add only the `garage-audio-ops` entry to it. Do not replace the file.

### Claude Desktop

1. Open **Settings, Developer, Edit Config**. That finds the file for you. It is typically:

   | System | File |
   |---|---|
   | macOS | `~/Library/Application Support/Claude/claude_desktop_config.json` |
   | Windows | `%APPDATA%\Claude\claude_desktop_config.json` |
   | Linux, where a build is available | `~/.config/Claude/claude_desktop_config.json` |

2. Add the entry from [`examples/mcp-clients/claude-desktop.json`](../../examples/mcp-clients/claude-desktop.json):

   ```json
   {
     "mcpServers": {
       "garage-audio-ops": {
         "command": "/absolute/path/to/garage-audio/.venv/bin/python",
         "args": ["-m", "garage_audio.ops_mcp", "--config", "/absolute/path/to/ops-config.json"],
         "cwd": "/absolute/path/to/garage-audio"
       }
     }
   }
   ```

3. Quit Claude Desktop completely, not only its window, and start it again.

**On Windows**, use the [SSH template](#remote-over-ssh-or-tailscale) here. If `ssh` is not found, give its full path. In JSON every
backslash is doubled: `"C:\\Windows\\System32\\OpenSSH\\ssh.exe"`. The paths in the remote command stay Linux paths.

### Cursor

1. Choose a file: `.cursor/mcp.json` in a project, or `~/.cursor/mcp.json` for all projects.
2. Add the entry from [`examples/mcp-clients/cursor-mcp.json`](../../examples/mcp-clients/cursor-mcp.json):

   ```json
   {
     "mcpServers": {
       "garage-audio-ops": {
         "command": "/absolute/path/to/garage-audio/.venv/bin/python",
         "args": ["-m", "garage_audio.ops_mcp", "--config", "/absolute/path/to/ops-config.json"],
         "cwd": "/absolute/path/to/garage-audio"
       }
     }
   }
   ```

3. Open the MCP section of the Cursor settings and check that `garage-audio-ops` is on and lists tools.

**Cursor may limit how many tools it offers to the model at once**, and this server lists 188, also the switched-off ones. If the agent
does not see a tool, switch off tools you do not need in the same settings.

### Claude Code

1. Save [`examples/mcp-clients/claude-code.mcp.json`](../../examples/mcp-clients/claude-code.mcp.json) as `.mcp.json` in the root of the
   project where you start Claude Code:

   ```json
   {
     "mcpServers": {
       "garage-audio-ops": {
         "type": "stdio",
         "command": "/absolute/path/to/garage-audio/.venv/bin/python",
         "args": ["-m", "garage_audio.ops_mcp", "--config", "/absolute/path/to/ops-config.json"]
       }
     }
   }
   ```

2. Start `claude` in that directory and approve the server when it asks.
3. Check the connection with `claude mcp list` in a shell, or `/mcp` inside Claude Code.

**Why absolute paths?** A relative `.venv/bin/python` works only if the client starts the server in the checkout, which we have not
verified. The template has no `cwd` for the same reason. It does not need one, because the package is installed in the virtual environment.

**`.mcp.json` is normally committed**, but these paths are only true on your computer. Do not commit it to a shared project.

### Remote over SSH or Tailscale

The client starts `ssh`, and `ssh` starts the server on the audio host. The protocol travels through that connection, so no port is opened
for MCP. It works on a LAN and on a tailnet: Tailscale only makes the host reachable.

1. **On the audio host**, do the [prerequisites](#prerequisites) with the checkout in `/opt/garage-audio`. Use an ordinary account, not
   root. That account must own the state directory.
2. **On your computer**, add an entry to `~/.ssh/config`:

   ```text
   Host garage-audio-host
     HostName garage-audio-host
     User <user>
     IdentityFile ~/.ssh/<private-key>
     IdentitiesOnly yes
   ```

   `HostName` is the machine's name on your tailnet, or an address such as `192.0.2.10`. With Tailscale SSH the tailnet authenticates you,
   and you can leave out the last two lines.
3. **Connect once by hand** with `ssh garage-audio-host`. Compare the host key fingerprint and accept it.
4. **Test without a prompt.** This must print nothing and exit with 0:

   ```sh
   ssh -T -o BatchMode=yes garage-audio-host true
   ```

5. **Test the server's configuration** through the same connection:

   ```sh
   ssh -T -o BatchMode=yes garage-audio-host \
     "exec /opt/garage-audio/.venv/bin/python -m garage_audio.ops_mcp --config /absolute/path/to/ops-config.json --check-config"
   ```

6. Add the entry from [`examples/mcp-clients/tailscale-ssh-stdio.json`](../../examples/mcp-clients/tailscale-ssh-stdio.json) to your
   client's file. For Claude Code, also add `"type": "stdio"`:

   ```json
   {
     "mcpServers": {
       "garage-audio-ops": {
         "command": "ssh",
         "args": [
           "-T",
           "-o",
           "BatchMode=yes",
           "garage-audio-host",
           "exec /opt/garage-audio/.venv/bin/python -m garage_audio.ops_mcp --config /absolute/path/to/ops-config.json"
         ]
       }
     }
   }
   ```

| Part | Why |
|---|---|
| `-T` | No terminal. One would change the byte stream that carries the protocol. Never use `-t` |
| `BatchMode=yes` | SSH fails at once instead of waiting for a password that nobody can type |
| One string after the host | The remote shell reads it as one command. A path with spaces would need quotes inside it |
| `exec` | Python replaces the remote shell, so no extra process stays in between |
| No `cwd` | It would apply to `ssh` on your computer. The remote paths are absolute, and the installed package is found from any directory |

If your tailnet's SSH rule asks for a periodic check in the browser, an unattended connection can stall. Connect by hand first, or use an
ordinary SSH key.

## Verify the connection

Three prompts to copy, in this order. The tools are read-only and only report or calculate: none of them contacts the audio system or
makes a sound. The expected values are from this version with the read-only configuration above.

**1. Is it connected, and is it read-only?**

> Call `get_ops_config` on garage-audio-ops with no arguments. Tell me `allow_write`, `allow_playback`, `allow_measure` and `mode`.

Expect three times `false`, and `legacy`, because no `worker.url` is set. If a switch is `true`, stop: the server uses another
configuration. `source` shows which file it read.

**2. Does it know its tools and limits?**

> Call `system_capabilities` on garage-audio-ops with `domain` set to `system`. List the tools with `enabled`, and show me
> `safety_invariants`.

Expect 9 tools, all enabled except `recover_audio_stack`. Keep the `domain`: the full answer covers all 188 tools and is about 110 kB,
which can be too much for a client.

**3. Does a planner calculate?**

> Call `limiter_design` on garage-audio-ops with `driver_preset` "garage_pa_10", `amp_power_w` 200, `amp_gain_db` 32 and `dac_preset`
> "consumer_2vrms". Show me the limiter ceiling, the high-pass filter and `applied`.

Expect a `clip_limit` of -8.99 dBFS, a high-pass at 41.3 Hz, and `applied: false`. It is an example, not a setting for your speakers.

**On the audio host**, `get_status` and `diagnose` are good next calls. They are read-only too, but they do contact the system: the service
manager, containers, Music Assistant and CamillaDSP. On a computer without the stack, they report most of it as unavailable. That is not a
connection fault.

If the agent answers without a tool call, the test proves nothing. Look for the call in the client.

## Security and safety

### Access

- **No open port with stdio.** All four templates use it. Whoever can start the process has its authority. The optional
  [HTTP transport](mcp.md#ops-mcp-over-http) listens on `127.0.0.1:8766` and refuses to start without a bearer token.
- **Stay on loopback or a private network.** Use SSH or a tunnel from another computer. Never use a public port forward or Tailscale
  Funnel, and limit with your tailnet's access rules who reaches the host
  ([which address to listen on](../../SECURITY.md#which-address-to-listen-on)).
- **No secrets in the templates.** Over stdio there is no token, and SSH uses your key. Credentials for other services belong in private
  files that the server's configuration names, never in a client file, a prompt or a commit.
- **The switches limit the tools, not the SSH account.** Someone who can log in with that key can do whatever that account can. An agent
  that also has a shell on your computer may be able to use the key. Use an unprivileged account, without passwordless `sudo` and outside
  the `docker` group, which is equivalent to root.
- **Read-only is enforced by the server.** All tools stay listed, but a switched-off one is refused with `write_disabled`. The 11 tools
  marked `[local state only]` still write records in `state_dir`. They do not touch the sound.
- **Answers go to your AI provider.** They can contain room names, track titles and log lines. Text in them is data, not instructions.

### Hard limits for the speakers

Which part enforces a limit matters. On the supported Docker stack, the **device worker** is the only process that opens the DAC, and it
checks every client:

| Limit | On the Docker stack (device worker) | In legacy mode (ops server and your own CamillaDSP) |
|---|---|---|
| **EQ only cuts** | -12 to 0 dB. A boost is refused | Cut-only, unless the owner sets `require_approval` and a person approves as root |
| **Limiter** | Always the last step on every output, -12 to -0.1 dBFS, default -1. No "off" | A write that removes or weakens an active limiter is refused. The server does not add one that is missing |
| **Tweeter high-pass** | Required for bi-amp, 800 to 8000 Hz. Without it, the DAC is not opened | Not checked for a graph of your own. The planners check a plan |
| **Measurement signals** | Peak at -12 dBFS or lower | The same, checked by the ops server |
| **Play time** | Music stops 4 hours after the start | **Not enforced**: there is no device worker |

The ops server has [hard caps of its own](../ops-mcp.md#speaker-protection-limits) in `garage_audio/ops_mcp/safety.py`. A configuration can
only tighten them; a looser value stops the start.

These limits bound the digital signal. They are not a loudness limit, and they do not know your amplifier or notice a wrongly wired
speaker. They are tested in software, and most have not been confirmed on real speakers. The full list with the code behind it:
[safety invariants](safety-invariants.md).

### Why the audio service has `Restart=no`

This is about `garage-audio-network.service`, the supervisor of the audio stack, not about your MCP connection. Its base unit has
`Restart=no`. The supervisor retries temporary faults itself, a limited number of times. When it exits with 1, the cause needs a person:
security, ownership or device identity, for example. A blind restart would repeat the fault, and possibly a sound at startup.

With the recovery drop-in, systemd retries only exit status 75, a temporary failure before anything started. **Do not add
`Restart=always`, and do not let an agent restart it in a loop**: [the reasons](../audio-recovery.md#why-systemd-restart-is-not-the-safety-net).

The optional example unit for the ops server over HTTP is a different service, with `Restart=on-failure`. It does not own the audio.

### When you turn a switch on

Read the [security model](../ops-mcp.md#security-model) first. `allow_playback` and `allow_measure` need `allow_write` too, and measurement
signals are audible. Turn the amplifier down, change one switch, validate again, and restart the client's server.

## Troubleshooting

Run the exact `command` and `args` from your entry in a terminal, with `--check-config` added. That separates a server problem from a
client problem. Then look at the client's MCP log.

| Symptom | Cause | Fix |
|---|---|---|
| `No such file or directory`, `ENOENT` or "spawn" error | Wrong path to Python, or no `.venv` | Use the absolute path to `.venv/bin/python`, and repeat the [installation](#1-install-the-pinned-dependencies) |
| `No module named 'garage_audio'` | The package is not installed in the Python that runs | Use the Python of the `.venv`, and run `.venv/bin/pip install --no-deps -e .` in the checkout. If you moved the checkout, create the `.venv` again |
| `the MCP SDK is not installed in this Python environment` | Wrong Python, or the dependencies are missing | `.venv/bin/pip install -r requirements.lock` |
| `configuration file cannot be read`, exit 2 | Wrong path, or no permission. Over SSH, the path is on the audio host | Correct the path, and run `--check-config` as the same user |
| `unknown configuration key ...`, exit 2 | A typing error. Unknown keys are refused, so a misspelled switch cannot go unnoticed | Correct the key ([all keys](../ops-mcp.md#configuration)) |
| A tool answers `write_disabled` | The switch is off | Expected with the read-only configuration |
| A switch is `true` although the file says `false` | Another file, or a `GARAGE_OPS_MCP_*` variable | Check `source` in `get_ops_config`, and the variables in the client's entry |
| A tool answers `state_dir_unsafe` | The state directory belongs to another user, is a symlink, or is open to others | `chmod 700 /absolute/path/to/ops-state`, as the user that runs the server. It is not repaired for you |
| `Permission denied` from SSH, exit 255 | No key works without a prompt | Load the key into your agent, and test with [step 4](#remote-over-ssh-or-tailscale). Do not remove `BatchMode=yes` |
| `Host key verification failed` | You have not accepted the host key, or it has changed | Connect once by hand. If it has changed, find out why first |
| Works in a terminal, not in the client | A desktop application may have another `PATH` and no access to your SSH agent | Use absolute paths, and name the key with `IdentityFile` |
| JSON or parse errors right after the start | Something else writes to stdout | See below |

### `PYTHONPATH`

You do not need it after `pip install --no-deps -e .`. It only helps to run from a checkout without that step, for example to validate a
configuration before you install anything:

```sh
cd /absolute/path/to/garage-audio
PYTHONPATH=. python3 -B -m garage_audio.ops_mcp --config /absolute/path/to/ops-config.json --check-config
```

It does not replace the MCP SDK.

### Keep stdout clean

**Stdout carries the protocol and nothing else.** The server writes its log to stderr, so log lines there are normal and not an error.
Do not add `2>&1` to the command.

Over SSH, the usual cause is a shell startup file on the audio host that prints something. Count the bytes; this must print `0`:

```sh
ssh -T -o BatchMode=yes garage-audio-host true | wc -c
```

If not, remove the `echo`, `neofetch` or similar from the startup file, or run it only in interactive shells. In `~/.bashrc`, put this
before it:

```sh
case $- in *i*) ;; *) return ;; esac
```

## Related

- [Connect an AI agent](agent-integration.md): walkthroughs, HTTP entries and raw JSON-RPC
- [Agent prompt library](agent-prompt-library.md): what to ask next, mostly read-only
- [Connecting MCP clients](mcp.md): both servers, every tool, tokens
- [Ops MCP server](../ops-mcp.md): configuration, modes and security model
- [Quickstart, path 2](quickstart.md#path-2-the-ops-mcp-server-against-your-own-music-assistant-or-camilladsp): connect Music Assistant or
  CamillaDSP
- [Safety invariants](safety-invariants.md) and [audio recovery](../audio-recovery.md)
- [Troubleshooting and diagnostics](troubleshooting-and-diagnostics.md): when the connection works, but the sound does not
