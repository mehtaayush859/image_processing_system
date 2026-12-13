"""``sightguard agent``: the terminal front end of the agent loop.

    SIGHTGUARD_LLM__PROVIDER=ollama SIGHTGUARD_API_KEY=... \\
        sightguard agent "make a 128px thumbnail of my sprint whiteboard" --output-dir out/

The terminal is the trust anchor here: confirmation prompts are read from it (never from a pipe,
where a script or an injected file could answer "y"), and everything the model or the server
said is printed as sanitised plain text.
"""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from sightguard.agent.loop import Agent, AgentResult, StopReason
from sightguard.agent.settings import AgentCliSettings
from sightguard.client import ApiClient
from sightguard.ids import is_ulid
from sightguard.llm.factory import build_provider
from sightguard.logs import configure_logging
from sightguard.rag.answer import sanitize
from sightguard.telemetry.setup import start_telemetry
from sightguard.telemetry.tracing import TelemetryConfigError
from sightguard.tools.api import Png, RestImageApi
from sightguard.tools.registry import TOOLS

MAX_FILES_PER_NAME: Final = 1000


class AgentCliError(Exception):
    """A message for the user; printed without a traceback."""


def confirm_on_terminal(tool: str, args: Mapping[str, Any]) -> bool:
    """Ask the person at the terminal. Without a terminal the answer is no (fail closed)."""
    shown = sanitize(json.dumps(dict(args), sort_keys=True))
    if not sys.stdin.isatty():
        print(f"declined {tool} {shown}: confirmation needs a terminal", file=sys.stderr)
        return False
    print(f"The agent wants to run {tool} {shown}", file=sys.stderr)
    try:
        return input("Allow? [y/N] ").strip().lower() in {"y", "yes"}
    except EOFError:
        return False


class FileSink:
    """Writes tool images into one existing directory, under names the agent chooses
    (``<asset>-<tool>-<n>.png``), never overwriting or following a planted link."""

    def __init__(self, directory: Path) -> None:
        if not directory.is_dir():
            raise AgentCliError(f"--output-dir {directory} is not a directory")
        self._dir = directory

    def __call__(self, asset_id: str, tool: str, image: Png) -> str:
        if not is_ulid(asset_id):  # validated by the tool already; never trust a path part
            raise ValueError("asset IDs in file names must be ULIDs")
        for n in range(1, MAX_FILES_PER_NAME + 1):
            path = self._dir / f"{asset_id}-{tool}-{n}.png"
            try:
                with path.open("xb") as file:  # O_EXCL: fails on any existing entry, links too
                    file.write(image.data)
            except FileExistsError:
                continue
            return path.name
        raise ValueError(f"too many files for {asset_id} {tool}")


def print_result(result: AgentResult) -> None:
    print(result.answer)
    if result.citations:
        print("Sources: " + ", ".join(result.citations))
    for event in result.events:
        saved = f" -> {event.saved_as}" if event.saved_as else ""
        print(f"  [{event.tool}: {event.outcome}{saved}]")


def build_agent(url: str, ca_cert: Path | None, output_dir: Path | None, key: str) -> Agent:
    settings = AgentCliSettings()
    try:  # traces only: a one-shot CLI has nothing worth scraping
        start_telemetry(settings.telemetry, "sightguard-agent", metrics=False)
    except TelemetryConfigError as err:
        raise AgentCliError(str(err)) from err
    provider = build_provider(settings.llm)
    if provider is None:
        raise AgentCliError("set SIGHTGUARD_LLM__PROVIDER (e.g. ollama) to choose a model")
    try:
        client = ApiClient(url, key, ca_cert=ca_cert)
    except ValueError as err:
        raise AgentCliError(str(err)) from err
    sink = FileSink(output_dir) if output_dir is not None else None
    # Least privilege: without somewhere to put images, the image tools are not offered at all.
    tools = [t for t in TOOLS if sink is not None or not t.makes_image]
    return Agent(
        provider,
        RestImageApi(client),
        tools,
        settings=settings.agent,
        max_output_tokens=settings.llm.max_output_tokens,
        confirm=confirm_on_terminal,
        image_sink=sink,
    )


def run(agent: Agent, task: str | None, verbose: bool) -> int:
    """One task, or one per line until an empty line or EOF. 0 if every task was answered."""
    configure_logging(logging.INFO if verbose else logging.WARNING)
    if task is not None:
        result = agent.run(task)
        print_result(result)
        return 0 if result.stop is StopReason.ANSWERED else 1
    status = 0
    while True:  # each task is its own session: nothing carries over
        try:
            line = input("agent> ").strip()
        except EOFError:
            return status
        if not line:
            return status
        result = agent.run(line)
        print_result(result)
        if result.stop is not StopReason.ANSWERED:
            status = 1
