#!/usr/bin/env python3
"""Check that the tool tables in docs/guides/mcp.md list every MCP tool, and no unknown tool.

Standard library only; reads the source tree, starts no server and contacts nothing. Fenced code
blocks are ignored. For each of the three servers it checks that server's section of the page:

* Every tool in the code must be listed, in backticks, in a Markdown table row, in a column headed
  ``Tools`` or ``Legacy name``. Nothing else counts as documentation: not prose, not a list, not
  another column or table, such as "Use instead" or the table of key arguments.
* No backticked, tool-shaped name anywhere in the section, prose included, may be something other
  than a tool of that server. A name is tool-shaped if it is a tool of any server or starts with
  the first word of one, such as ``playback_``. Intentional exceptions are in NOT_TOOLS.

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
# a prompt, two registry aliases that work when called but are not listed, and two field names.
NOT_TOOLS = {'Garage Audio MCP': {'measurement_next_action', 'diagnose', 'ma_search'},
             'Ops MCP': {'phase_deg', 'coverage_pct'},
             'Remote MCP': set()}
# Headers of the table columns that list tools. Other columns only refer to them.
TOOL_COLUMNS = {'Tools', 'Legacy name'}


def remote_tools():
    """TOOLS of garage_audio/remote_mcp.py, read without importing it: that needs the MCP SDK."""
    tree = ast.parse((ROOT / 'garage_audio/remote_mcp.py').read_text(encoding='utf-8'))
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == 'TOOLS' for target in statement.targets):
            return set(ast.literal_eval(statement.value))
    raise SystemExit('garage_audio/remote_mcp.py: no TOOLS assignment found')


def without_fences(page):
    """The page without its fenced code blocks."""
    kept, fence = [], None
    for line in page.splitlines():
        text = line.strip()
        if fence:
            if text.startswith(fence) and not text.strip(fence[0]):
                fence = None
            continue
        opening = re.match(r'`{3,}|~{3,}', text)
        if opening:
            fence = opening.group()
        else:
            kept.append(line)
    return '\n'.join(kept)


def backticked(text):
    return set(re.findall(r'`([a-z][a-z0-9_]*)`', text))


def listed_names(body):
    """The backticked names in the tool columns of the Markdown tables in ``body``."""
    names, header = set(), None
    for line in body.splitlines():
        row = line.strip()
        if not row.startswith('|'):
            header = None
            continue
        cells = [cell.strip() for cell in re.split(r'(?<!\\)\|', row)[1:]]
        if header is None:
            header = cells
            continue
        for heading, cell in zip(header, cells):
            if heading in TOOL_COLUMNS:
                names |= backticked(cell)
    return names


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
    page = without_fences((ROOT / PAGE).read_text(encoding='utf-8'))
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
        listed = listed_names(body)
        unknown = {name for name in backticked(body)
                   if name in every_tool or name.startswith(prefixes)} - tools - NOT_TOOLS[title]
        print(f'{title}: {len(tools)} tools in the code, {len(tools & listed)} documented')
        problems += [f'{title}: missing from the tool tables in {PAGE}: {name}' for name in sorted(tools - listed)]
        problems += [f'{title}: in {PAGE}, but not a tool of this server: {name} (if it is mentioned on purpose '
                     'and is not a tool, add it to NOT_TOOLS in scripts/check-mcp-docs.py)'
                     for name in sorted(unknown)]
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
