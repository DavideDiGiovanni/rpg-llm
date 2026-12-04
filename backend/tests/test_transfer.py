from zipfile import ZipFile

import pytest

from app.campaign.checkpoints import load_checkpoint, save_checkpoint
from app.campaign.transfer import TransferError, delete_campaign, export_archive, import_archive, transfer_router
from app.core.models import CampaignRequest, CardSource, Message, SceneSelection
from app.core.storage import Project
from app.core.story_time import StoryDate
from app.core.tasks import CLAIMS
from app.i18n import AppError


WORLD = "mondo-senza-nome"


def names(path):
    with ZipFile(path) as archive:
        return set(archive.namelist())


def other_project(tmp_path):
    (tmp_path / "altro" / "worlds").mkdir(parents=True)
    return Project(tmp_path / "altro")


def zip_file(tmp_path, files):
    path = tmp_path / "archivio.zip"
    with ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return path


def test_campaign_export_holds_the_world_and_only_that_campaign(project, campaign, make_scene):
    scene = make_scene([])
    checkpoint = save_checkpoint(project, scene.id, "manual", "Inizio")
    other = project.create_campaign(CampaignRequest(name="Altra", world=WORLD))
    archive = names(export_archive(project, WORLD, [campaign.id]))
    root = f"worlds/{WORLD}"
    assert {f"{root}/world.md", f"{root}/characters/lia/card.md", f"{root}/characters/viandante/card.md",
            f"{root}/locations/valdombra/opening.md"} <= archive
    assert f"{root}/campaigns/{campaign.id}/scenes/{scene.id}.json" in archive
    assert f"{root}/campaigns/{campaign.id}/checkpoints/{checkpoint.id}/checkpoint.json" in archive
    assert not any(other.id in name for name in archive)


def test_world_export_holds_every_campaign(project, campaign):
    other = project.create_campaign(CampaignRequest(name="Altra", world=WORLD))
    archive = names(export_archive(project, WORLD, [campaign.id, other.id]))
    assert {f"worlds/{WORLD}/campaigns/{entry.id}/campaign.json" for entry in (campaign, other)} <= archive


def test_import_into_another_project_restores_world_and_campaign(project, campaign, make_scene, tmp_path):
    scene = make_scene([("Saluto Lia.", "«Buongiorno» *dice Lia.*")])
    target = other_project(tmp_path)
    result = import_archive(target, export_archive(project, WORLD, [campaign.id]))
    assert result.world_created and not result.skipped and not result.different_files
    assert [entry.id for entry in result.campaigns] == [campaign.id]
    assert target.read(scene.id).messages == project.read(scene.id).messages
    assert [entry.id for entry in target.worlds()] == [WORLD]


def test_campaign_archive_preserves_calendar_and_weather(project, tmp_path):
    original = project.create_campaign(CampaignRequest(
        name="Inverno", world=WORLD, start_season="inverno",
    ))
    selection = SceneSelection(campaign=original.id, location="valdombra", character="lia")
    scene = project.create(selection)
    # A transcript with a time jump in the middle, as older campaigns hold.
    scene.date = original.date = original.date.advance(30, "sera")
    scene.weather = original.weather(scene.date)
    scene.messages.append(Message(role="assistant", content="*Il tempo passa.*", story_date=scene.date))
    project.save(scene)
    project.save_campaign(original)
    checkpoint = save_checkpoint(project, scene.id, "manual", "Cambio d'anno")
    branch = load_checkpoint(project, original, checkpoint.id)
    target = other_project(tmp_path)
    imported, = import_archive(target, export_archive(project, WORLD, [branch.campaign.id])).campaigns

    assert imported.start_season == "inverno"
    assert imported.date == StoryDate(year=2, season="primavera", day=1, moment="sera")
    imported_scene = target.read(branch.session.id)
    assert imported_scene.started_on == StoryDate(season="inverno")
    assert imported_scene.messages[-1].story_date == imported.date
    assert imported_scene.weather == original.weather(imported.date)
    assert imported.weather_seed == original.id
    assert imported.weather(imported.date) == original.weather(imported.date)

    import_archive(target, export_archive(project, WORLD, [original.id]))
    imported_original = target.campaign(original.id)
    resumed = load_checkpoint(target, imported_original, checkpoint.id)
    assert resumed.campaign.date == imported.date
    assert resumed.campaign.weather(imported.date) == imported.weather(imported.date)


def test_campaign_archive_and_checkpoint_preserve_cast_entry_points(project, campaign, make_scene, tmp_path):
    project.create_cast_card(CardSource(WORLD), "# Berto\n\nCustode del ponte.")
    scene = make_scene([("Aspetto Berto.", "*Berto si avvicina a Lia.*")])
    scene.add_character("berto", 2)
    project.save(scene)
    checkpoint = save_checkpoint(project, scene.id, "manual", "Arrivo di Berto")

    target = other_project(tmp_path)
    import_archive(target, export_archive(project, WORLD, [campaign.id]))
    imported = target.read(scene.id)
    resumed = load_checkpoint(target, target.campaign(campaign.id), checkpoint.id).session
    for restored in (imported, resumed):
        assert restored.character == "lia" and restored.characters == ["lia", "viandante", "berto"]
        assert restored.character_starts == {"lia": 0, "viandante": 0, "berto": 2}
        assert restored.messages[restored.character_starts["berto"]].content == "*Berto si avvicina a Lia.*"


def test_import_keeps_existing_files_and_campaigns(project, campaign, tmp_path):
    archive = export_archive(project, WORLD, [campaign.id])
    lore = project.worlds_dir / WORLD / "world.md"
    lore.write_text("# Mondo cambiato\n", encoding="utf-8")
    (project.worlds_dir / WORLD / "characters" / "lia" / "card.md").unlink()
    result = import_archive(project, archive)
    assert not result.world_created and not result.campaigns
    assert [skipped.name for skipped in result.skipped] == ["Prova"]
    assert result.different_files == [f"{WORLD}/world.md"] and result.added_files == 1
    assert lore.read_text(encoding="utf-8") == "# Mondo cambiato\n"
    assert (project.worlds_dir / WORLD / "characters" / "lia" / "card.md").is_file()


def test_import_numbers_a_taken_campaign_name(project, campaign, tmp_path):
    target = other_project(tmp_path)
    import_archive(target, export_archive(project, WORLD, []))
    target.create_campaign(CampaignRequest(name="Prova", world=WORLD))
    result = import_archive(target, export_archive(project, WORLD, [campaign.id]))
    assert [entry.name for entry in result.campaigns] == ["Prova (2)"]
    assert target.campaign(campaign.id).name == "Prova (2)"


@pytest.mark.parametrize("files", [
    {"worlds/a/world.md": "# A", "worlds/a/../../fuori.md": "x"},
    {"worlds/a/world.md": "# A", "worlds/b/world.md": "# B"},
    {"worlds/a/world.md": "# A", "mondi/a/lore.md": "# A"},
    {"altro/a/world.md": "# A"},
    {"worlds/a/locations/x/card.md": "# X"},
    {"worlds/a/world.md": "# A", "worlds/a/campaigns/c1/scenes/s.json": "{}"},
    # Player cards come from before every character could be played.
    {"worlds/a/world.md": "# A", "worlds/a/players/ada/card.md": "# Ada"},
    {"worlds/a/world.md": "# A", "worlds/a/campaigns/c1/players/ada/card.md": "# Ada"},
    {"mondi/a/lore.md": "# A", "mondi/a/giocatori/ada/player.md": "# Ada"},
])
def test_import_refuses_unsafe_or_incomplete_archives(project, tmp_path, files):
    with pytest.raises(TransferError):
        import_archive(project, zip_file(tmp_path, files))
    assert not (project.worlds_dir / "a").exists()


def test_import_refuses_a_file_that_is_not_a_zip(project, tmp_path):
    path = tmp_path / "finto.zip"
    path.write_bytes(b"non zip")
    with pytest.raises(TransferError):
        import_archive(project, path)


def test_delete_moves_the_campaign_to_the_trash(project, campaign, make_scene):
    scene = make_scene([])
    trash = delete_campaign(project, campaign.id)
    assert trash == project.root / ".trash" / WORLD / "campaigns" / campaign.id
    assert (trash / "scenes" / f"{scene.id}.json").is_file()
    assert campaign.id not in {entry.id for entry in project.campaigns()}


@pytest.mark.parametrize("key", [("world-analysis", "scena"), ("profile", "campagna", "lia")])
def test_delete_waits_for_operations_on_the_campaign(project, campaign, key):
    delete = next(
        route.endpoint for route in transfer_router(project).routes
        if route.path == "/api/campaigns/{campaign_id}" and "DELETE" in route.methods
    )
    with CLAIMS.claim(key, campaign.id, "error.campaign.busy"), pytest.raises(AppError) as error:
        delete(campaign.id)
    assert error.value.status_code == 409
    assert project.campaign(campaign.id)
