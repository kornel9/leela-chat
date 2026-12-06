"""Environment loading from the project's ``.env`` file.

Per docs/ENGINEERING_RULES.md §4 secrets live in ``.env`` (gitignored); ``.env.example``
documents the keys. ``anthropic.Anthropic()`` reads ``ANTHROPIC_API_KEY``
from ``os.environ``, so the .env must be loaded before constructing the
client.

The Anthropic key is stored in ``.env`` under ``LEELA_ANTHROPIC_API_KEY``
rather than ``ANTHROPIC_API_KEY`` on purpose: the Claude Code dev CLI reads a
project's ``.env`` and would otherwise try to authenticate *itself* with that
key, breaking the subscription login in this folder. :func:`load_env` aliases
it back to ``ANTHROPIC_API_KEY`` in-process so the Anthropic client still
finds it.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from loguru import logger


def project_root() -> Path:
    """Return the project root directory.

    This module lives at ``leela_chat/llm/env.py``; the project root is two
    levels up.
    """
    return Path(__file__).resolve().parents[2]


def load_env(dotenv_path: Path | None = None) -> bool:
    """Load ``.env`` from disk into ``os.environ``.

    Args:
        dotenv_path: Explicit path to .env. Defaults to ``<project root>/.env``.

    Returns:
        True if a file was found and loaded; False if no .env exists at the
        target path (shell environment will be used as-is).
    """
    if dotenv_path is None:
        dotenv_path = project_root() / ".env"

    found = False
    if dotenv_path.exists():
        load_dotenv(dotenv_path, override=False)
        logger.debug(f"loaded .env from {dotenv_path}")
        found = True
    else:
        logger.debug(f"no .env at {dotenv_path}; relying on shell env")

    _alias_provider_keys()
    return found


def _alias_provider_keys() -> None:
    """Alias project-prefixed provider keys to the names the SDKs expect.

    The Anthropic key is stored as ``LEELA_ANTHROPIC_API_KEY`` so the Claude
    Code dev CLI does not pick it up from ``.env`` and authenticate itself with
    it (which breaks the subscription login in this folder). The Anthropic SDK
    reads ``ANTHROPIC_API_KEY``, so we copy it across here — in-process only,
    and without clobbering a value already present in the real environment.
    """
    if not os.environ.get("ANTHROPIC_API_KEY") and os.environ.get(
        "LEELA_ANTHROPIC_API_KEY"
    ):
        os.environ["ANTHROPIC_API_KEY"] = os.environ["LEELA_ANTHROPIC_API_KEY"]
    # Same aliasing for the OpenAI key — the eval cross-family judge
    # (``leela_chat/eval/judge.py``) reads ``OPENAI_API_KEY``. Store it as
    # ``LEELA_OPENAI_API_KEY`` for the same Claude-Code-CLI reason as the
    # Anthropic key (a plain ``OPENAI_API_KEY`` in ``.env`` also works as-is).
    if not os.environ.get("OPENAI_API_KEY") and os.environ.get(
        "LEELA_OPENAI_API_KEY"
    ):
        os.environ["OPENAI_API_KEY"] = os.environ["LEELA_OPENAI_API_KEY"]
