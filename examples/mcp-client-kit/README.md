# MCP client kit

Three templates that connect an AI client to the **Ops MCP server** (`garage-audio-ops`), and a validator that refuses real secrets.
The full walkthrough is the [agent and MCP integration guide](../../docs/AGENT_AND_MCP_INTEGRATION_GUIDE.md).

| Client | Template | How it connects |
|---|---|---|
| Claude Desktop | [`claude_desktop_config.json`](claude_desktop_config.json) | HTTP through the third-party `mcp-remote` package; needs Node.js |
| Cursor | [`cursor_mcp.json`](cursor_mcp.json) | HTTP |
| OpenCode (V2 config format) | [`opencode_mcp.json`](opencode_mcp.json) | HTTP |

**Status:** checked against the server's code, not by connecting the real client applications.

## Use a template

1. Start the server [read-only](../../docs/AGENT_AND_MCP_INTEGRATION_GUIDE.md#start-read-only).
2. Copy the entry into your client's own configuration, **outside this repository**.
3. In the copy, replace `<GARAGE_HOST>` (`127.0.0.1` with an SSH tunnel) and `<YOUR_MCP_TOKEN>`. For Claude Desktop with any other host than
   `127.0.0.1` or `localhost`, also add `"--allow-http"` to the end of `args`.
4. Restart the client and ask it to call `get_ops_config`.

For stdio, on one computer or over SSH, use the [stdio templates](../mcp-clients) or the [other config kit](../mcp-client-configs/README.md).

## Validate

From the root of the repository, with Python 3.13 or newer. It needs no packages, network or audio hardware:

```sh
python3 examples/mcp-client-kit/validate_mcp_configs.py
python3 examples/mcp-client-kit/validate_mcp_configs.py --guide docs/AGENT_AND_MCP_INTEGRATION_GUIDE.md
python3 examples/mcp-client-kit/validate_mcp_configs.py --json path/to/your-template.json
```

| Exit status | Meaning |
|---|---|
| 0 | Pass |
| 1 | Not valid JSON, a wrong shape, an unknown placeholder or an unknown tool |
| 2 | A real-looking token, a real address or a home directory. Also wrong command-line usage |

It is meant for templates you want to share. **A filled-in copy fails with 2 on purpose.** The report names the kind of leak and never the
value. A pass is not proof that a file holds no secret: a short or unusual one can slip through.
