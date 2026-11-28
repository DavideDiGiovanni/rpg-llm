import json
from datetime import UTC, datetime

import pytest

import app.memories as memories
from app.alias_links import LinkRequest, MergeRequest, NewAlias, aliases_router
from app.aliases import alias_path, campaign_people, name_key, present_aliases, read_aliases
from app.checkpoints import load_checkpoint, save_checkpoint
from app.i18n import AppError
from app.provider import ChatResult, Settings

NOW = datetime(2026, 11, 28, tzinfo=UTC)


class LinkProvider:
    def __init__(self, links):
        self.links = links
        self.requests = []

    def structured_chat(self, messages, schema):
        self.requests.append(json.loads(messages[1]["content"]))
        return ChatResult(content=json.dumps({"collegamenti": self.links}), done_reason="stop")


class NoModel:
    def structured_chat(self, messages, schema):
        raise AssertionError("No name should reach the model.")


def entry(identifier, text, scene, pinned=False):
    return memories.MemoryEntry(
        id=identifier, text=text, source="vissuto in prima persona", session=scene.id, message_numbers=[2],
        evidence=[memories.MemoryEvidence(message_number=2, quote="Lia osserva il ponte")], status="approved",
        pinned=pinned,
    )


def relation(person, text, memory_ids):
    return memories.ProfileVersion(
        id=f"r-{name_key(person).replace(' ', '-')}", person=person, text=text, memories=memory_ids,
        origin="model", status="approved", created_at=NOW,
    )


def routes(project, provider):
    settings = Settings.read(project.settings_path)
    router = aliases_router(project, lambda: settings, lambda _profile: provider)
    return {(next(iter(route.methods)), route.path.removeprefix(router.prefix)): route.endpoint
            for route in router.routes}


@pytest.fixture
def scene(project, make_scene):
    scene = make_scene([("Saluto Lia.", "*Lia osserva il ponte.*")])
    memories.save_archive(project, scene, memories.MemoryArchive(
        entries=[
            entry("m1", "Milo Ferri ha restituito a Lia un lasciapassare smarrito", scene),
            entry("m2", "Il viandante ha pagato il pedaggio a Lia", scene),
        ],
        profile=[
            relation("il viandante", "Lia lo considera un viaggiatore qualunque.", ["m2"]),
            relation("Milo Ferri", "Lia apprezza l'onestà di Milo Ferri.", ["m1"]),
        ],
    ))
    return scene


def test_name_keys_ignore_case_accents_and_leading_articles():
    assert name_key("il Viandante") == name_key("viandante") == "viandante"
    assert name_key("L’Oste") == "oste"
    assert name_key("Città   Vecchia!") == "citta vecchia"


def test_names_matching_an_alias_are_linked_without_the_model(project, campaign, scene):
    state = routes(project, NoModel())[("GET", "")](campaign.id)
    assert state.unlinked == ["Milo Ferri"]
    assert [person.name for person in state.people] == ["Viandante", "Lia"]


def test_proposals_link_names_after_approval(project, campaign, scene):
    provider = LinkProvider([
        {"nomi": ["Milo Ferri"], "persona": 1, "ricordi": [1], "motivo": "Milo Ferri è il nome del viandante."},
    ])
    endpoints = routes(project, provider)
    state = endpoints[("POST", "/link")](campaign.id, LinkRequest())
    request = provider.requests[0]
    assert [name["nome"] for name in request["nomi_da_collegare"]] == ["Milo Ferri"]
    assert request["ricordi"][0]["testo"].startswith("Milo Ferri ha restituito")
    viandante = state.people[0]
    assert [(alias.name, alias.status) for alias in viandante.names] == [("Milo Ferri", "pending")]
    assert viandante.names[0].memories == ["Milo Ferri ha restituito a Lia un lasciapassare smarrito"]
    state = endpoints[("PUT", "/names/{name_id}")](
        campaign.id, viandante.names[0].id, memories.MemoryReview(status="approved"))
    assert state.people[0].aliases == ["Viandante", "Milo Ferri"]
    assert state.unlinked == []


def test_the_end_of_scene_asks_only_about_new_names(project, campaign, scene):
    provider = LinkProvider([])
    endpoints = routes(project, provider)
    endpoints[("POST", "/link")](campaign.id, LinkRequest())
    routes(project, NoModel())[("POST", "/link")](campaign.id, LinkRequest())
    endpoints[("POST", "/link")](campaign.id, LinkRequest(all=True))
    assert len(provider.requests) == 2


def test_a_dismissed_name_proposed_again_can_be_reviewed(project, campaign, scene):
    link = {"nomi": ["Milo Ferri"], "persona": 1, "ricordi": [1], "motivo": "Milo Ferri è il nome del viandante."}
    endpoints = routes(project, LinkProvider([link]))
    proposal = endpoints[("POST", "/link")](campaign.id, LinkRequest()).people[0].names[0]
    endpoints[("PUT", "/names/{name_id}")](campaign.id, proposal.id, memories.MemoryReview(status="dismissed"))
    state = endpoints[("POST", "/link")](campaign.id, LinkRequest(all=True))
    assert [(alias.name, alias.status) for alias in state.people[0].names] == [("Milo Ferri", "pending")]
    state = endpoints[("PUT", "/names/{name_id}")](campaign.id, proposal.id, memories.MemoryReview(status="approved"))
    assert state.people[0].aliases == ["Viandante", "Milo Ferri"]


@pytest.mark.parametrize("link", [
    {"nomi": ["Milo Ferri"], "persona": 0, "ricordi": [1], "motivo": "Una persona nuova con un nome solo."},
    {"nomi": ["Milo Ferri"], "persona": 9, "ricordi": [1], "motivo": "Una persona che non esiste."},
    {"nomi": ["Milo Ferri"], "persona": 1, "ricordi": [7], "motivo": "Un ricordo che non esiste."},
    {"nomi": ["Berto"], "persona": 1, "ricordi": [1], "motivo": "Un nome che non è da collegare."},
])
def test_invalid_proposals_are_rejected(project, campaign, scene, link):
    state = routes(project, LinkProvider([link]))[("POST", "/link")](campaign.id, LinkRequest())
    assert state.rejected_proposals == 1
    assert all(not person.names for person in state.people)


def test_names_by_hand_merges_and_conflicts(project, campaign, scene):
    endpoints = routes(project, NoModel())
    add = endpoints[("POST", "/people/{person_id}/names")]
    state = add(campaign.id, "players-viandante", NewAlias(name="Faggio"))
    assert state.people[0].aliases == ["Viandante", "Faggio"]
    with pytest.raises(AppError) as conflict:
        add(campaign.id, "characters-lia", NewAlias(name="il faggio"))
    assert conflict.value.status_code == 409
    archive = read_aliases(project, campaign.world, campaign.id)
    stranger = archive.people[0].model_copy(update={"id": "stranger", "card": None, "names": []})
    archive.people.append(stranger)
    alias_path(project, campaign.world, campaign.id).write_text(archive.model_dump_json())
    add(campaign.id, "stranger", NewAlias(name="Milo Ferri"))
    state = endpoints[("POST", "/people/{person_id}/merge")](campaign.id, "stranger", MergeRequest(into="players-viandante"))
    assert state.people[0].aliases == ["Viandante", "Faggio", "Milo Ferri"]
    assert len(state.people) == 2
    faggio = state.people[0].names[0]
    state = endpoints[("DELETE", "/people/{person_id}/names/{name_id}")](campaign.id, "players-viandante", faggio.id)
    assert state.people[0].aliases == ["Viandante", "Milo Ferri"]
    with pytest.raises(AppError):
        endpoints[("POST", "/people/{person_id}/merge")](campaign.id, "characters-lia", MergeRequest(into="players-viandante"))


def test_memories_with_an_alias_of_the_player_are_pertinent(project, campaign, make_scene):
    scene = make_scene([("Mi avvicino.", "*Lia ti guarda e sospira.*")])
    memories.save_archive(project, scene, memories.MemoryArchive(entries=[
        entry("saved", "Il viandante ha salvato Lia dalle acque del fiume", scene),
        *[entry(f"routine{index}", f"Un mercante ha pagato il pedaggio numero {index} al ponte", scene)
          for index in range(30)],
    ]))
    context = memories.memory_context(project, project.read(scene.id), 200)
    assert "Il viandante ha salvato Lia" in context


def test_other_people_are_present_through_any_of_their_aliases(project, campaign, make_scene):
    scene = make_scene([("Saluto Lia.", "*Lia osserva il ponte.*")])
    routes(project, NoModel())[("POST", "/people/{person_id}/names")](campaign.id, "characters-lia", NewAlias(name="la guardia"))
    people = campaign_people(project, campaign.world, read_aliases(project, campaign.world, campaign.id))
    assert present_aliases(people, ["Parlo con la guardia."], "viandante", "nessuno") == ["viandante", "lia", "guardia"]
    assert present_aliases(people, ["Parlo con la guardia."], "viandante", "lia") == ["viandante"]


def test_checkpoints_keep_the_aliases(project, campaign, scene):
    routes(project, NoModel())[("POST", "/people/{person_id}/names")](campaign.id, "players-viandante", NewAlias(name="Faggio"))
    checkpoint = save_checkpoint(project, scene.id, "manual", "Con gli alias")
    loaded = load_checkpoint(project, campaign, checkpoint.id).campaign
    people = campaign_people(project, loaded.world, read_aliases(project, loaded.world, loaded.id))
    assert people[0].aliases == ["Viandante", "Faggio"]
