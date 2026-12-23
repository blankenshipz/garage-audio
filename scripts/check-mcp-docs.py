#!/usr/bin/env python3
"""Check that docs/guides/mcp.md lists every MCP tool, and no tool that does not exist.

Standard library only; reads the source tree, starts no server and contacts nothing. For each of
the three servers it collects the backticked, tool-shaped names in that server's section of the
page and compares them with the tools in the code. A name is tool-shaped if it is one of the tools
or starts with the first word of a tool of any server, such as ``playback_``.

Exit status: 0 if the page and the code agree, 1 if a tool is missing or unknown, or a section of
the page was not found.
"""
import ast
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio.capability_registry import REGISTRY  # noqa: E402
from garage_audio.mcp_server import LEGACY_TOOLS  # noqa: E402
from garage_audio.ops_mcp.tools import TOOL_NAMES  # noqa: E402

PAGE = 'docs/guides/mcp.md'
# Section heading -> tool-shaped names it mentions on purpose that are not listed tools there:
# a prompt, and two registry aliases that work when called but are not listed.
NOT_TOOLS = {'Garage Audio MCP': {'measurement_next_action', 'diagnose', 'ma_search'},
             'Ops MCP': set(),
             'Remote MCP': set()}


def remote_tools():
    """TOOLS of garage_audio/remote_mcp.py, read without importing it: that needs the MCP SDK."""
    tree = ast.parse((ROOT / 'garage_audio/remote_mcp.py').read_text(encoding='utf-8'))
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == 'TOOLS' for target in statement.targets):
            return set(ast.literal_eval(statement.value))
    raise SystemExit('garage_audio/remote_mcp.py: no TOOLS assignment found')


def section(page, title):
    """The text below ``## title`` up to the next heading of that level, or None."""
    parts = page.split(f'\n## {title}\n', 1)
    if len(parts) != 2:
        return None
    body = parts[1].split('\n## ', 1)[0]
    if title == 'Ops MCP':  # its text before this heading names settings, not only tools
        parts = body.split('\n### Ops tools\n', 1)
        return parts[1] if len(parts) == 2 else None
    return body


def main():
    page = (ROOT / PAGE).read_text(encoding='utf-8')
    servers = {'Garage Audio MCP': set(REGISTRY.names()) | set(LEGACY_TOOLS),
               'Ops MCP': set(TOOL_NAMES),
               'Remote MCP': remote_tools()}
    every_tool = set().union(*servers.values())
    prefixes = tuple(sorted({name.split('_', 1)[0] + '_' for name in every_tool}))
    problems = []
    for title, tools in servers.items():
        body = section(page, title)
        if body is None:
            problems.append(f'{title}: section not found in {PAGE}')
            continue
        named = {name for name in re.findall(r'`([a-z][a-z0-9_]*)`', body)
                 if name in every_tool or name.startswith(prefixes)} - (NOT_TOOLS[title] - tools)
        print(f'{title}: {len(tools)} tools in the code, {len(tools & named)} documented')
        problems += [f'{title}: missing from {PAGE}: {name}' for name in sorted(tools - named)]
        problems += [f'{title}: in {PAGE}, but not a tool of this server: {name}' for name in sorted(named - tools)]
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
