"""Load prompt and skill files at runtime."""

from __future__ import annotations

from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]


def load_prompt(name: str) -> str:
    return (APP_DIR / "prompts" / f"{name}.md").read_text(encoding="utf-8").strip()


def load_skill(name: str) -> str:
    return (APP_DIR / "skills" / f"{name}.md").read_text(encoding="utf-8").strip()
