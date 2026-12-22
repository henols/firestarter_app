"""Shell completion with no rc-file edit: the shipped scripts and the first-run write."""

from pathlib import Path

import pytest

from firestarter import shell_completion
from firestarter.cli_handlers import cli
from firestarter.shell_completion import (
    completion_script,
    install_user_completion,
    user_completion_path,
)

COMPLETIONS = Path(__file__).resolve().parent.parent / "completions"


@pytest.mark.parametrize(
    ("shell", "name"),
    [("bash", "firestarter"), ("zsh", "_firestarter"), ("fish", "firestarter.fish")],
)
def test_the_shipped_script_is_the_one_click_makes(shell, name):
    assert (COMPLETIONS / name).read_text() == completion_script(cli, shell), (
        f"Regenerate: _FIRESTARTER_COMPLETE={shell}_source firestarter "
        f"> completions/{name}"
    )


def test_zsh_with_oh_my_zsh_uses_its_custom_completions(tmp_path):
    (tmp_path / ".oh-my-zsh").mkdir()
    assert user_completion_path("zsh", {}, tmp_path) == (
        tmp_path / ".oh-my-zsh" / "custom" / "completions" / "_firestarter"
    )


def test_zsh_follows_zsh_and_zsh_custom(tmp_path):
    omz, custom = tmp_path / "omz", tmp_path / "mine"
    omz.mkdir()
    env = {"ZSH": str(omz)}
    assert user_completion_path("zsh", env, tmp_path) == (
        omz / "custom" / "completions" / "_firestarter"
    )
    env["ZSH_CUSTOM"] = str(custom)
    assert user_completion_path("zsh", env, tmp_path) == (
        custom / "completions" / "_firestarter"
    )


def test_plain_zsh_and_bash_get_no_file(tmp_path):
    assert user_completion_path("zsh", {}, tmp_path) is None
    assert user_completion_path("bash", {}, tmp_path) is None
    assert user_completion_path("", {}, tmp_path) is None


def test_fish_uses_its_config_folder(tmp_path):
    assert user_completion_path("fish", {}, tmp_path) == (
        tmp_path / ".config" / "fish" / "completions" / "firestarter.fish"
    )
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}
    assert user_completion_path("fish", env, tmp_path) == (
        tmp_path / "xdg" / "fish" / "completions" / "firestarter.fish"
    )


@pytest.fixture
def fish_home(tmp_path, monkeypatch):
    monkeypatch.setenv("SHELL", "/usr/bin/fish")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return tmp_path / ".config" / "fish" / "completions" / "firestarter.fish"


def test_the_script_is_written_one_time(fish_home):
    assert install_user_completion(cli) == fish_home
    assert fish_home.read_text() == completion_script(cli, "fish")
    assert install_user_completion(cli) is None


def test_a_failed_write_does_not_raise(fish_home, monkeypatch):
    def refuse(*args, **kwargs):
        raise PermissionError("read-only")

    monkeypatch.setattr(shell_completion.Path, "write_text", refuse)
    assert install_user_completion(cli) is None
    assert not fish_home.exists()
