import json

import pytest

import app.memories as memories
from app.i18n import AppError
from app.main import create_app
from app.narration import last_turn_lock
from app.provider import ChatResult, ProviderError, Settings, default_memory_profile
from app.storage import Message, SceneSelection, Session, TimeAdvance
from tests.conftest import FakeProvider

TRANSCRIPT = "*Lia osserva il ponte.* «Segna l'incrocio, Milo,» *dice Lia,* «poi svolta verso il mercato.»"
FILLER = " Le lanterne del ponte oscillano nel vento della sera." * 60
LONG_SCENE = [
    ("Chiedo a Lia un consiglio." + FILLER, "*Lia sorride.* «Vai alla Taverna del Falco,» *dice Lia.*" + FILLER),
    ("Le salvo la sorella dal fiume." + FILLER, "*Lia vede il viandante salvare sua sorella dal fiume.*" + FILLER),
]


@pytest.mark.parametrize(("quote", "passage"), [
    ("«Segna l'incrocio, Milo,» dice Lia, «poi svolta verso il mercato.」",
     "Segna l'incrocio, Milo,» *dice Lia,* «poi svolta verso il mercato"),
    ("Lia osserva il ponte...", "Lia osserva il ponte"),
    ("segna l'incrocio, milo, dice lia", "Segna l'incrocio, Milo,» *dice Lia"),
    ("Il suo nome è Lia.", None),
    ("«...»", None),
])
def test_locate_quote(quote, passage):
    assert memories.locate_quote(quote, TRANSCRIPT) == passage


def test_locate_quote_tolerates_a_copying_slip_in_a_long_quote():
    passage = memories.locate_quote("Lia osserva il ponte. Segna l'incrocio, Mila, dice Lia, poi svolta", TRANSCRIPT)
    assert passage.startswith("Lia osserva il ponte") and "svolta" in passage
    assert memories.locate_quote("Lia guarda il fiume e dice a Milo di girare verso la piazza", TRANSCRIPT) is None


@pytest.fixture
def dialogue():
    return Session(
        id="check", campaign="c", world="mondo-senza-nome", location="valdombra", character="lia",
        player="viandante", updated_at="2026-01-01T00:00:00Z",
        messages=[
            Message(role="user", content="Chiedo un consiglio."),
            Message(role="assistant", content=(
                "*Lia ti guarda.*\n\n«Segui il sentiero lungo il canale,» *dice Lia.*\n\n"
                "«Io prenderò il traghetto,» *aggiunge Berto.*"
            )),
        ],
    )


def proposal(quote, number=2):
    return memories.MemoryProposal(
        text="Lia ha dato un consiglio al viandante", source="detto da Lia",
        evidence=[memories.MemoryEvidence(message_number=number, quote=quote)],
    )


def test_quote_found_in_another_new_narrator_message_is_evidence(dialogue):
    dialogue.messages += [
        Message(role="user", content="Ringrazio."),
        Message(role="assistant", content="*Lia annuisce in silenzio.*"),
    ]
    entry = memories.validate_proposal(proposal("Segui il sentiero lungo il canale", number=4), dialogue, "Lia", 0, 4)
    assert entry.message_numbers == [2] and entry.evidence[0].message_number == 2


def test_line_attributed_to_the_npc_is_evidence(dialogue):
    entry = memories.validate_proposal(proposal("Segui il sentiero lungo il canale"), dialogue, "Lia", 0, 2)
    assert entry.evidence[0].quote == "Segui il sentiero lungo il canale"
    assert entry.session == "check"


def test_line_of_another_npc_is_not_evidence(dialogue):
    with pytest.raises(memories.UnsupportedMemory):
        memories.validate_proposal(proposal("Io prenderò il traghetto"), dialogue, "Lia", 0, 2)


@pytest.mark.parametrize("attribution", ["Lia says", "says Lia"])
def test_english_dialogue_attribution_is_evidence(dialogue, attribution):
    dialogue.messages[1].content = f'“Follow the path along the canal,” *{attribution}.*'
    entry = memories.validate_proposal(proposal("Follow the path along the canal"), dialogue, "Lia", 0, 2)
    assert entry.evidence[0].quote == "Follow the path along the canal"


@pytest.mark.parametrize("negation", ["didn't hear", "hasn't heard"])
def test_english_quote_that_excludes_the_npc_is_not_evidence(dialogue, negation):
    dialogue.messages[1].content = f"Lia {negation} the traveler give his name."
    with pytest.raises(memories.UnsupportedMemory):
        memories.validate_proposal(proposal(dialogue.messages[1].content), dialogue, "Lia", 0, 2)


def test_english_speech_addressed_to_the_npc_is_not_their_dialogue(dialogue):
    quote = "Where did you hide the missing key?"
    dialogue.messages[1].content = f'*Berto asks Lia,* “{quote}”'
    with pytest.raises(memories.UnsupportedMemory):
        memories.validate_proposal(proposal(quote), dialogue, "Lia", 0, 2)


def test_analysis_identifies_the_player_character_and_labels_roles(project, dialogue):
    instructions = project.prompt_rules("memory", "it")
    messages = memories.analysis_messages(dialogue, "Lia", [], 0, 2, 0, instructions=instructions, player_name="Lasher")
    sources = json.loads(messages[1]["content"])
    assert sources["png"] == "Lia" and sources["personaggio_del_giocatore"] == "Lasher"
    assert [message["ruolo"] for message in sources["nuovi_messaggi"]] == ["giocatore", "narratore"]


def reply(*proposals):
    return json.dumps({"proposals": [
        {"text": text, "source": "vissuto in prima persona", "evidence": [{"message_number": number, "quote": quote}]}
        for number, quote, text in proposals
    ]})


@pytest.mark.parametrize("evidence_id", [1, 9])
def test_retry_can_select_literal_evidence_without_copying_it(dialogue, evidence_id):
    dialogue.messages[1].content = (
        '*Lia ti osserva mentre porgi il braccio.*\n\n"Non posso abbandonare il ponte", *ammette infine.*'
    )
    dialogue.messages.append(Message(role="assistant", content="Lia lascia il ponte."))
    records = []

    class Provider:
        def structured_chat(self, messages, schema):
            sources = json.loads(messages[1]["content"])
            if "citazioni" not in sources:
                content = reply((2, "Non posso abbandonare il ponte", "Lia è rimasta al ponte"))
            else:
                assert [item["message_number"] for item in sources["citazioni"]] == [2]
                assert schema["$defs"]["IndexedMemoryProposal"]["properties"]["evidence_id"]["enum"] == [1]
                content = json.dumps({"proposals": [{
                    "text": "Lia ha incontrato Ada al ponte", "source": "vissuto in prima persona",
                    "evidence_id": evidence_id,
                }]})
            return ChatResult(content=content, done_reason="stop")

    batch = memories.extract(
        default_memory_profile(), lambda _profile: Provider(), dialogue, "Lia", [], 1, 2, 1, set(), records.append,
        instructions="Estrai le memorie", player_name="Ada", location_name="Ponte", language="it", prompt_budget=4096,
    )
    assert [record["attempt"] for record in records] == [1, 2]
    if evidence_id == 1:
        assert batch.rejected == 0
        entry, = batch.additions
        assert entry.text == "Lia ha incontrato Ada al ponte"
        assert entry.evidence[0].quote == "Lia ti osserva mentre porgi il braccio"
    else:
        assert batch.rejected == 1 and not batch.additions


def first_batch_valid(first_new):
    if first_new == 1:
        return reply((3, "«Vai alla Taverna del Falco,» dice Lia.", "Lia ha consigliato la Taverna del Falco"),
                     (3, "Il suo nome è Lia.", "Lia si è presentata"))
    return reply((5, "Lia ringrazia il viandante.", "Lia è grata"))


def endpoints(project, provider):
    settings = Settings.read(project.settings_path)
    router = memories.memories_router(project, lambda: settings, lambda _profile: provider)
    routes = {route.path.rsplit("/", 1)[-1]: route.endpoint for route in router.routes}
    return routes["analyze"], routes["{entry_id}"]


class NoIndexedProposals(FakeProvider):
    """Answers the retry with numbered evidence with no proposals."""

    def structured_chat(self, messages, schema):
        result = super().structured_chat(messages, schema)
        if "IndexedMemoryProposal" in schema.get("$defs", {}):
            return ChatResult(content=reply(), done_reason="stop")
        return result


def test_invalid_quotes_are_dropped_and_progress_is_saved(project, make_scene):
    scene = make_scene(LONG_SCENE)
    provider = NoIndexedProposals(first_batch_valid)
    analyze, _review = endpoints(project, provider)
    result = analyze(scene.id)
    assert provider.batches == [1, 4, 4]
    assert [entry.text for entry in result.entries] == ["Lia ha consigliato la Taverna del Falco"]
    assert result.analyzed_messages == 5 and result.rejected_proposals == 2
    log = memories.memory_log_path(project).read_text().splitlines()
    assert [json.loads(line)["attempt"] for line in log] == [1, 1, 2]


def test_failed_batch_keeps_earlier_batches(project, make_scene):
    scene = make_scene(LONG_SCENE)
    provider = FakeProvider(lambda first_new: first_batch_valid(first_new) if first_new == 1 else "non è JSON")
    analyze, _review = endpoints(project, provider)
    with pytest.raises(ProviderError):
        analyze(scene.id)
    state = memories.read_memories(project, project.read(scene.id))
    assert state.analyzed_messages == 3 and len(state.entries) == 1


def test_truncated_memory_batch_retries_with_more_output_tokens(project, make_scene):
    scene = make_scene(LONG_SCENE)
    settings = Settings.read(project.settings_path)
    requests = []

    class Provider(FakeProvider):
        def __init__(self, limit):
            super().__init__(first_batch_valid)
            self.limit = limit

        def structured_chat(self, messages, schema):
            requests.append((self.limit, messages, schema))
            if len(requests) <= 2:
                return ChatResult(content='{"proposals":[', done_reason="length")
            if len(requests) > 3:
                return ChatResult(content=reply(), done_reason="stop")
            return super().structured_chat(messages, schema)

    router = memories.memories_router(project, lambda: settings, lambda profile: Provider(profile.options.num_predict))
    analyze = next(route.endpoint for route in router.routes if route.path.endswith("/analyze"))
    result = analyze(scene.id)

    assert [limit for limit, _, _ in requests] == [1024, 2048, 4096, 1024]
    assert requests[0][1:] == requests[1][1:] == requests[2][1:]
    assert [entry.text for entry in result.entries] == ["Lia ha consigliato la Taverna del Falco"]
    assert result.analyzed_messages == len(scene.messages)
    assert settings.memory.options.num_predict == 1024


def test_memories_are_shared_by_the_campaign(project, campaign, make_scene):
    scene = make_scene(LONG_SCENE)
    analyze, review = endpoints(project, NoIndexedProposals(first_batch_valid))
    entry = analyze(scene.id).entries[0]
    review(scene.id, entry.id, memories.EntryReview(status="approved"))
    folder = memories.memory_dir(project, scene)
    assert f"\n{entry.text}.\n" in (folder / "memorie.md").read_text()
    (folder / "appunti.md").write_text("Lia ha una sorella al mulino.")

    project.end_scene(scene.id, TimeAdvance(kind="stesso_giorno", moment="sera"))
    other = project.create(SceneSelection(campaign=campaign.id, location="valdombra", character="lia"))
    view = memories.read_memories(project, other)
    assert view.analyzed_messages == 0 and [item.session for item in view.entries] == [scene.id]
    context = memories.memory_context(project, other, 1024)
    assert entry.text in context and "Lia ha una sorella al mulino." in context


def test_cast_members_only_analyze_turns_from_their_arrival(project, campaign):
    project.create_cast_card(campaign.world, "characters", "# Berto\n\nIl custode del ponte.")
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", characters=["lia"]))
    scene.messages = [
        Message(role="assistant", content="Lia trova una chiave nel fango."),
        Message(role="user", content="Svelo il mio nome a Lia."),
        Message(role="assistant", content="Lia ringrazia. Berto ascolta il viandante da lontano."),
        Message(role="user", content="Richiesta di introduzione.", opening_pass=True, character_intros=["berto"]),
        Message(role="assistant", content="Berto raggiunge il ponte e vede la lanterna del viandante."),
    ]
    scene.add_character("berto", 4)
    project.save(scene)

    class Provider:
        requests = []

        def structured_chat(self, messages, schema):
            sources = json.loads(messages[1]["content"])
            self.requests.append(sources)
            if sources["png"] == "Lia":
                content = reply((1, "Lia trova una chiave nel fango.", "Lia ha trovato una chiave"))
            elif sources["numeri_validi_per_evidence"] == [5]:
                content = reply(
                    (3, "Berto ascolta il viandante da lontano.", "Berto ha appreso il nome del viandante"),
                    (5, "Berto raggiunge il ponte e vede la lanterna del viandante.", "Berto ha visto la lanterna"),
                )
            else:
                content = reply()
            return ChatResult(content=content, done_reason="stop")

    provider = Provider()
    analyze, review = endpoints(project, provider)
    berto = analyze(scene.id, character="berto")
    assert berto.analyzed_messages == 5 and berto.rejected_proposals == 1
    assert [entry.message_numbers for entry in berto.entries] == [[5]]
    assert memories.read_memories(project, scene).analyzed_messages == 0
    assert last_turn_lock(project, scene) == "error.turn.memories_analyzed"
    assert provider.requests[0]["raccordo"] == []
    assert [message["message_number"] for message in provider.requests[0]["nuovi_messaggi"]] == [5]

    lia = analyze(scene.id)
    assert [entry.message_numbers for entry in lia.entries] == [[1]]
    assert [message["message_number"] for message in provider.requests[1]["nuovi_messaggi"]] == [1, 2, 3, 5]
    review(scene.id, berto.entries[0].id, memories.EntryReview(status="approved"), character="berto")
    assert memories.read_memories(project, scene).entries[0].status == "pending"

    scene.messages.extend([Message(role="user", content="Tendo la lanterna."),
                           Message(role="assistant", content="Berto prende la lanterna.")])
    project.save(scene)
    assert analyze(scene.id, character="berto").analyzed_messages == 7
    assert memories.read_memories(project, scene).analyzed_messages == 5
    assert [message["message_number"] for message in provider.requests[-1]["raccordo"]] == [5]
    assert analyze(scene.id, character="berto").analyzed_messages == 7
    assert len(provider.requests) == 3


def test_memory_reads_and_analyses_do_nothing_without_a_cast(project, campaign):
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", characters=[]))
    provider = FakeProvider(lambda _: pytest.fail("A scene with no cast asked for memory proposals."))
    analyze, _review = endpoints(project, provider)
    assert analyze(scene.id) == memories.MemoryAnalysisResult()
    assert memories.read_memories(project, scene) == memories.MemoryState()
    assert memories.memory_context(project, scene, 1024) == ""
    with pytest.raises(AppError) as error:
        analyze(scene.id, character="lia")
    assert error.value.status_code == 404


def test_initial_opening_is_evidence_for_a_cast_member(project, make_scene):
    scene = make_scene([])
    scene.messages[0].content = "Lia trova una chiave nel fango."
    project.save(scene)
    provider = FakeProvider(lambda _: reply((1, scene.messages[0].content, "Lia ha trovato una chiave")))
    analyze, _review = endpoints(project, provider)
    state = analyze(scene.id, character="lia")
    assert state.analyzed_messages == 1
    assert [entry.message_numbers for entry in state.entries] == [[1]]


def test_extraction_retries_a_player_name_from_an_unused_card(project, make_scene):
    scene = make_scene([("Le offro una chiave.", "Lia ti guarda mentre le offri la chiave.")])
    player_card = project.card_path(scene.world, "players", "lasher")
    player_card.parent.mkdir()
    player_card.write_text("# Lasher\n")
    scene.player = "lasher"
    project.save(scene)

    class Provider:
        def structured_chat(self, messages, schema):
            sources = json.loads(messages[1]["content"])
            assert sources["personaggio_del_giocatore"] == "Lasher"
            if "citazioni" in sources:
                evidence_id = next(item["id"] for item in sources["citazioni"] if item["message_number"] == 3)
                content = json.dumps({"proposals": [{
                    "text": "Lasher ha offerto una chiave a Lia",
                    "source": "vissuto in prima persona",
                    "evidence_id": evidence_id,
                }]})
            else:
                content = reply((3, scene.messages[2].content, "Viandante ha offerto una chiave a Lia"))
            return ChatResult(content=content, done_reason="stop")

    analyze, _review = endpoints(project, Provider())
    assert [entry.text for entry in analyze(scene.id).entries] == ["Lasher ha offerto una chiave a Lia"]


def test_extraction_allows_a_quote_from_the_named_speaker_into_the_next_paragraph(project, make_scene):
    scene = make_scene([])
    passage = "Lia guarda il ponte. " + FILLER[:205] + '\n\n«Ho nascosto la chiave», *ammette finalmente.*'
    scene.messages[0].content = passage
    project.save(scene)

    class Provider(FakeProvider):
        def structured_chat(self, messages, schema):
            if "MemoryEvidence" in schema.get("$defs", {}):
                limit = schema["$defs"]["MemoryEvidence"]["properties"]["quote"]["maxLength"]
                assert 220 < len(passage) <= limit
            return super().structured_chat(messages, schema)

    analyze, _review = endpoints(project, Provider(lambda _: reply((1, passage, "Lia ha nascosto la chiave"))))
    state = analyze(scene.id, character="lia")
    assert [entry.text for entry in state.entries] == ["Lia ha nascosto la chiave"]


def test_optional_character_is_a_query_parameter_for_memory_routes(project):
    routes = create_app(project.root).openapi()["paths"]
    for path, method in [
        ("", "get"), ("/markdown", "get"), ("/analyze", "post"), ("/{entry_id}", "put"),
        ("/{entry_id}/pin", "put"), ("/{entry_id}/text", "put"), ("/profile/analyze", "post"),
        ("/profile/manual", "post"), ("/profile/{version_id}", "put"), ("/rewrites/analyze", "post"),
        ("/reorganize/analyze", "post"),
    ]:
        parameters = routes[f"/api/sessions/{{session_id}}/memories{path}"][method]["parameters"]
        character = next(parameter for parameter in parameters if parameter["name"] == "character")
        assert character["in"] == "query" and not character["required"]


def test_dismissed_memory_cannot_be_restored(project, make_scene):
    scene = make_scene(LONG_SCENE)
    analyze, review = endpoints(project, NoIndexedProposals(first_batch_valid))
    entry = analyze(scene.id).entries[0]
    review(scene.id, entry.id, memories.EntryReview(status="dismissed"))
    with pytest.raises(AppError):
        review(scene.id, entry.id, memories.EntryReview(status="approved"))


def test_reviewing_a_pending_memory_does_not_overwrite_a_newer_decision(project, make_scene):
    scene = make_scene(LONG_SCENE)
    analyze, review = endpoints(project, NoIndexedProposals(first_batch_valid))
    entry = analyze(scene.id).entries[0]
    approve = memories.EntryReview(status="approved", only_pending=True)
    review(scene.id, entry.id, approve)
    assert review(scene.id, entry.id, approve).entries[0].status == "approved"
    with pytest.raises(AppError) as error:
        review(scene.id, entry.id, memories.EntryReview(status="dismissed", only_pending=True))
    assert error.value.status_code == 409
    assert memories.read_memories(project, project.read(scene.id)).entries[0].status == "approved"


def test_memory_can_be_rewritten(project, make_scene):
    scene = make_scene(LONG_SCENE)
    analyze, review = endpoints(project, NoIndexedProposals(first_batch_valid))
    entry = analyze(scene.id).entries[0]
    review(scene.id, entry.id, memories.EntryReview(status="approved"))
    settings = Settings.read(project.settings_path)
    router = memories.memories_router(project, lambda: settings, lambda _profile: None)
    rewrite = next(route.endpoint for route in router.routes if route.path.endswith("/text"))
    text = "Il viandante le ha chiesto un consiglio e lei lo ha mandato alla Taverna del Falco."
    state = rewrite(scene.id, entry.id, memories.MemoryEdit(text=text, source="detto da Lia"))
    assert (state.entries[0].text, state.entries[0].proposed_text) == (text, entry.text)
    assert f"\n{text}\n" in (memories.memory_dir(project, scene) / "memorie.md").read_text()
    review(scene.id, entry.id, memories.EntryReview(status="dismissed"))
    with pytest.raises(AppError):
        rewrite(scene.id, entry.id, memories.MemoryEdit(text=text, source="detto da Lia"))


INSULT = ("Insulto il re.", "*Lia vede il viandante alzare la voce contro il re.* «Che insolenza!» *esclama Lia.* "
                            "*Lia chiude il cancello.*")


def approved(entry_id, text, scene):
    return memories.MemoryEntry(
        id=entry_id, text=text, source="vissuto in prima persona", evidence=[], session=scene.id,
        message_numbers=[], status="approved",
    )


def test_unification_joins_and_discards_repeated_proposals(project, make_scene):
    scene = make_scene([INSULT])
    memories.save_archive(project, scene, memories.MemoryArchive(entries=[
        approved("insulto", "Il viandante ha insultato il re", scene),
        approved("cancello", "Lia ha chiuso il cancello del ponte", scene),
    ]))
    provider = FakeProvider(
        lambda _first_new: reply(
            (3, "Lia vede il viandante alzare la voce contro il re", "Il viandante ha alzato la voce insultando il re"),
            (3, "Lia vede il viandante alzare la voce contro il re", "Lia ha visto il viandante contestare il re"),
            (3, "«Che insolenza!» esclama Lia", "Lia si è indignata per l'insolenza del viandante"),
            (3, "Lia chiude il cancello", "Lia ha chiuso di nuovo il cancello"),
        ),
        unify={"ripetizioni": [
            {"nuovo": 3, "precedente": 1, "esito": "integrazione",
             "testo": "Il viandante ha alzato la voce insultando il re", "fonte": "vissuto in prima persona"},
            {"nuovo": 5, "precedente": 4, "esito": "integrazione",
             "testo": "Lia si è indignata vedendo il viandante contestare il re", "fonte": "vissuto in prima persona"},
            {"nuovo": 4, "precedente": 2, "esito": "duplicato"},
            {"nuovo": 6, "precedente": 2, "esito": "duplicato"},
        ]},
    )
    analyze, review = endpoints(project, provider)
    result = analyze(scene.id)
    assert [item["numero"] for item in provider.unify_requests[0]["voci"]] == [1, 2, 3, 4, 5, 6]
    assert provider.unify_requests[0]["primo_nuovo"] == 3
    assert provider.unify_requests[0]["voci"][2]["scena"] == provider.unify_requests[0]["voci"][3]["scena"]
    assert provider.unify_requests[0]["voci"][2]["messaggi"] == [3]
    pending = [entry for entry in result.entries if entry.status == "pending"]
    assert [(entry.text, entry.merged_from) for entry in pending] == [
        ("Il viandante ha alzato la voce insultando il re", ["insulto"]),
        ("Lia si è indignata vedendo il viandante contestare il re", []),
    ]
    assert pending[1].proposed_text == "Lia ha visto il viandante contestare il re"
    assert len(pending[1].evidence) == 2
    assert result.rejected_proposals == 2
    state = review(scene.id, pending[0].id, memories.EntryReview(status="approved"))
    assert next(entry for entry in state.entries if entry.id == "insulto").status == "archived"


def test_failed_unification_keeps_the_proposals(project, make_scene):
    scene = make_scene([INSULT])
    memories.save_archive(project, scene, memories.MemoryArchive(entries=[
        approved("insulto", "Il viandante ha insultato il re", scene),
    ]))
    provider = FakeProvider(
        lambda _first_new: reply((3, "Lia chiude il cancello", "Lia ha chiuso il cancello")),
        unify={"ripetizioni": "nessuna"},
    )
    analyze, _review = endpoints(project, provider)
    result = analyze(scene.id)
    assert [entry.status for entry in result.entries] == ["approved", "pending"]
    record = json.loads(memories.memory_log_path(project).read_text().splitlines()[-1])
    assert record["task"] == "unify" and "error" in record
