"""Versioned prompt files.

Prompts live in `<name>.v<N>.md`. `load_prompt(name)` returns the highest version. The
version string (e.g. `orchestrator.v1`) and a short content hash are logged on every agent
run, so eval results can be tied to the exact prompt that produced them.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).parent
_FILE = re.compile(r"^(?P<name>[a-z_]+)\.v(?P<version>\d+)\.md$")


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    text: str

    @property
    def id(self) -> str:
        digest = hashlib.sha256(self.text.encode()).hexdigest()[:8]
        return f"{self.name}.v{self.version}+{digest}"


@cache
def load_prompt(name: str, version: int | None = None) -> Prompt:
    candidates: dict[int, Path] = {}
    for path in PROMPTS_DIR.glob(f"{name}.v*.md"):
        match = _FILE.match(path.name)
        if match and match.group("name") == name:
            candidates[int(match.group("version"))] = path
    if not candidates:
        raise FileNotFoundError(f"no prompt files for {name!r} in {PROMPTS_DIR}")
    chosen = version if version is not None else max(candidates)
    if chosen not in candidates:
        raise FileNotFoundError(f"prompt {name}.v{chosen} not found")
    return Prompt(name=name, version=chosen, text=candidates[chosen].read_text("utf-8").strip())
