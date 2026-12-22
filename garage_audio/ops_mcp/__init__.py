"""Operator MCP server for the garage audio stack (observe, recover, control, tune).

Runs on the audio host. The canonical MCP server for the whole system is ``garage_audio.mcp_server``;
this one adds host diagnosis, the microphone measurement engine and guided room correction. Core modules here are stdlib-only and importable without the MCP SDK; only
``transport`` imports the SDK. Changes apply directly by default; the
operator can switch writes, playback or measurement off, or require approval, in the configuration.
The speaker-safety limits in ``safety`` hold with any configuration.
"""

from .. import __version__ as VERSION

SERVER_NAME = 'garage-audio-ops'
