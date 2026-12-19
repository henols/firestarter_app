"""Shell completion that works with no edit to a shell rc file.

The wheel installs the scripts in `completions/` under its prefix. bash-completion
loads `<prefix>/share/bash-completion/completions/firestarter` next to the
command's `bin/` folder for every install type. The zsh and fish files in the
wheel are found only when the prefix is a system one (`/usr`, `/usr/local`).

For a user, venv or pipx install, `install_user_completion` writes the zsh or
fish script one time to a folder that the shell loads on its own.
"""

import logging
import os
from collections.abc import Mapping
from pathlib import Path

import click
import click.shell_completion

logger = logging.getLogger("Firestarter")

PROG_NAME = "firestarter"
COMPLETE_VAR = "_FIRESTARTER_COMPLETE"


def completion_script(cli: click.Command, shell: str) -> str:
    """The completion script for `shell`, as `_FIRESTARTER_COMPLETE=<shell>_source
    firestarter` prints it."""
    cls = click.shell_completion.get_completion_class(shell)
    if cls is None:
        raise ValueError(f"No completion support for shell {shell!r}")
    return cls(cli, {}, PROG_NAME, COMPLETE_VAR).source()


def user_completion_path(shell: str, env: Mapping[str, str], home: Path) -> Path | None:
    """The file that `shell` loads on its own, or None when there is none to
    write to. bash needs none: the wheel's file covers it."""
    if shell == "zsh":
        # Plain zsh has no user folder in its default fpath. oh-my-zsh always
        # puts $ZSH_CUSTOM/completions in fpath.
        omz = Path(env["ZSH"]) if env.get("ZSH") else home / ".oh-my-zsh"
        if not omz.is_dir():
            return None
        custom = Path(env["ZSH_CUSTOM"]) if env.get("ZSH_CUSTOM") else omz / "custom"
        return custom / "completions" / f"_{PROG_NAME}"
    if shell == "fish":
        config = env.get("XDG_CONFIG_HOME") or str(home / ".config")
        return Path(config) / "fish" / "completions" / f"{PROG_NAME}.fish"
    return None


def install_user_completion(cli: click.Command) -> Path | None:
    """Write the completion script of the user's shell, when it is missing.
    Returns the file written, else None. Never raises: completion must not
    make a command fail."""
    shell = Path(os.environ.get("SHELL", "")).name
    path = user_completion_path(shell, os.environ, Path.home())
    if path is None or path.exists():
        return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(completion_script(cli, shell))
    except OSError as e:
        logger.debug(f"Could not install {shell} completion at {path}: {e}")
        return None
    logger.info(f"Installed {shell} completion: {path}. Open a new shell to use it.")
    return path
