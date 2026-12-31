# MCP client config kit

Templates and sample prompts for the **Ops MCP** server (`garage-audio-ops`). Start with the
[5-minute quickstart](../../docs/AI_AGENT_AND_MCP_QUICKSTART.md).

**Never commit a filled-in token.** Copy a template out of the repository, or into a file your client keeps private, and fill in the copy.
A project file such as `.cursor/mcp.json` or `opencode.json` is often committed: check before you put a token in it.

**Status:** we have not connected any of these templates to the real client applications. They were checked against the server's code.
If a template and your client's documentation disagree, follow the client.

## Which file

| Client | File | Transport |
|---|---|---|
| Claude Desktop | [`claude-desktop.json`](claude-desktop.json) | HTTP, through the third-party `mcp-remote` package that `npx` downloads (needs Node.js) |
| Cursor | [`cursor-mcp.json`](cursor-mcp.json) | HTTP |
| OpenCode (V2 config format) | [`opencode-mcp.json`](opencode-mcp.json) | HTTP |
| Another client | [`generic-mcp-client.json`](generic-mcp-client.json) | HTTP and stdio over SSH. Keep one of the two entries |

If your client's file already has servers, add only the `garage-audio-ops` entry. The OpenCode template uses the V2 format, with servers
under `mcp.servers`; see the [OpenCode MCP documentation](https://opencode.ai/docs/mcp-servers/). OpenCode also accepts `{env:NAME}` in a
header, which keeps the token out of the file.

These templates reach the server from another computer. For stdio on the same computer, Claude Code, and the full read-only setup, use the
[MCP client setup guide](../../docs/guides/mcp-client-setup.md) and its [templates](../mcp-clients).

## Placeholders

| Placeholder | Replace with |
|---|---|
| `<GARAGE_HOST>` | HTTP: `127.0.0.1` with an SSH tunnel, or the private-network address the server accepts. SSH: your SSH alias or `user@host` |
| `<TOKEN>` | The HTTP bearer token of the server |
| `<CHECKOUT_PATH>` | The checkout on the audio host, as a full path without spaces |
| `<CONFIG_PATH>` | The server's configuration file on the audio host, as a full path without spaces |

Plain HTTP to anything but `127.0.0.1` or `localhost` also needs `"--allow-http"` at the end of the `args` in `claude-desktop.json`.

## Sample prompts

[`sample-agent-prompts.json`](sample-agent-prompts.json) holds prompts to copy, with the tools each one should call, in order, their access
classes, example arguments and what to expect. An agent may choose other tools.

## Check the kit

From the repository root, with Python 3.13 or newer:

```sh
python3 examples/mcp-client-configs/verify_mcp_configs.py
```

It starts no server and contacts nothing. It checks the templates, looks for host-specific values, and compares tool names, access classes
and example arguments with the server's registry. It checks the files **in this repository**, not your filled-in copy: a real address or
token fails on purpose.
