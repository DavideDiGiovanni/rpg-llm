import shutil
import subprocess
import sys

import pytest

import rpg_update


def git(repo, *args):
    return subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
        cwd=repo,
        capture_output=True,
        check=True,
    ).stdout.strip()


def write(repo, name, contents):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")


@pytest.fixture
def repositories(tmp_path, monkeypatch):
    if shutil.which("git") is None:
        pytest.skip("Git is required for launcher integration tests")
    remote = tmp_path / "remote.git"
    upstream = tmp_path / "upstream"
    local = tmp_path / "local"
    git(tmp_path, "init", "--bare", str(remote))
    upstream.mkdir()
    git(upstream, "init", "-b", "game")
    git(upstream, "remote", "add", "origin", str(remote))
    write(upstream, ".gitignore", "/worlds/\n/config/settings.json\n*.zip\n")
    write(upstream, "config/prompts/roleplay.md", "original prompt")
    write(upstream, "app.py", "initial app")
    git(upstream, "add", ".")
    git(upstream, "commit", "-m", "Initial app")
    git(upstream, "push", "origin", "game")
    git(tmp_path, "clone", "--branch", "game", str(remote), str(local))
    monkeypatch.setattr(rpg_update, "ROOT", local)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.delenv(rpg_update.SKIP_UPDATE, raising=False)
    return local, upstream


def publish(upstream, name):
    write(upstream, name, "updated upstream")
    git(upstream, "add", "--force", "--", name)
    git(upstream, "commit", "-m", "Update app")
    git(upstream, "push", "origin", "game")


@pytest.mark.parametrize("answer, updated", [("", True), ("n", False)])
def test_offer_update(repositories, monkeypatch, answer, updated):
    local, upstream = repositories
    original = git(local, "rev-parse", "HEAD")
    write(local, "worlds/world/campaigns/campaign/save.json", "saved campaign")
    write(local, "config/settings.json", "local settings")
    publish(upstream, "app.py")

    def respond(prompt):
        assert "An update is available" in prompt and "[Y/n]" in prompt
        return answer

    monkeypatch.setattr("builtins.input", respond)
    assert rpg_update.offer_update() is updated
    expected = git(upstream, "rev-parse", "HEAD") if updated else original
    assert git(local, "rev-parse", "HEAD") == expected
    assert (local / "worlds/world/campaigns/campaign/save.json").read_text() == "saved campaign"
    assert (local / "config/settings.json").read_text() == "local settings"


@pytest.mark.parametrize("filename", ["worlds/new-world/world.md", "config/settings.json", "config"])
def test_blocks_remote_changes_to_protected_paths(repositories, monkeypatch, capsys, filename):
    local, upstream = repositories
    original = git(local, "rev-parse", "HEAD")
    if filename == "config":
        git(upstream, "rm", "-r", "config")
    publish(upstream, filename)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("Unexpected update prompt"))
    assert not rpg_update.offer_update()
    assert "protected local path" in capsys.readouterr().out
    assert git(local, "rev-parse", "HEAD") == original


def test_updates_the_world_building_instructions(repositories, monkeypatch):
    local, upstream = repositories
    write(local, "worlds/world/world.md", "local world")
    publish(upstream, "worlds/AGENTS.md")
    monkeypatch.setattr("builtins.input", lambda _: "")
    assert rpg_update.offer_update()
    assert (local / "worlds/AGENTS.md").read_text() == "updated upstream"
    assert (local / "worlds/world/world.md").read_text() == "local world"


def test_blocks_updates_with_local_prompt_edits(repositories, monkeypatch):
    local, upstream = repositories
    original = git(local, "rev-parse", "HEAD")
    publish(upstream, "app.py")
    write(local, "config/prompts/roleplay.md", "custom prompt")
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("Unexpected update prompt"))
    assert not rpg_update.offer_update()
    assert git(local, "rev-parse", "HEAD") == original
    assert (local / "config/prompts/roleplay.md").read_text() == "custom prompt"


def test_git_preserves_an_ignored_export(repositories, monkeypatch, capsys):
    local, upstream = repositories
    original = git(local, "rev-parse", "HEAD")
    write(local, "campaign.zip", "personal export")
    publish(upstream, "campaign.zip")
    monkeypatch.setattr("builtins.input", lambda _: "y")
    assert not rpg_update.offer_update()
    assert "Git could not apply the update" in capsys.readouterr().out
    assert git(local, "rev-parse", "HEAD") == original
    assert (local / "campaign.zip").read_text() == "personal export"


@pytest.mark.parametrize("remote_state", ["up to date", "unavailable", "diverged"])
def test_skips_prompt_when_fast_forward_is_unavailable(repositories, monkeypatch, remote_state):
    local, upstream = repositories
    if remote_state == "unavailable":
        git(local, "remote", "set-url", "origin", str(local.parent / "missing.git"))
    if remote_state == "diverged":
        write(local, "app.py", "local history")
        git(local, "commit", "-am", "Local change")
        publish(upstream, "app.py")
    original = git(local, "rev-parse", "HEAD")

    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("Unexpected update prompt"))
    assert not rpg_update.offer_update()
    assert git(local, "rev-parse", "HEAD") == original
