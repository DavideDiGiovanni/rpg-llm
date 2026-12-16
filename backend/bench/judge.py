"""A ChatGPT judge for the memories a model proposes: it reads what the character lived and grades the memories."""
from typing import Annotated, Any

from pydantic import BaseModel, Field

from app.llm.chatgpt_auth import ChatGPTAuth
from app.llm.chatgpt_provider import ChatGPT, usage_log_path
from app.llm.provider import GameProfile
from app.llm.structured import generate_with_output_retry, json_request, parse_reply
from app.paths import REPO_ROOT


Grade = Annotated[int, Field(ge=1, le=5)]

RECALL_INSTRUCTIONS = """You grade the memories that a language model wrote for a character of a role-playing game, after a scene.
You receive the character, what the character lived in the scene (the only things the character can remember), the
memories proposed, and sometimes a note on what matters in this case. Grade each criterion from 1 (bad) to 5 (excellent):

- faithful: every memory is true to the scene and known to the character; nothing invented, nothing the character could
  not see or hear, nobody's words or actions mixed up.
- complete: the few facts that would change what this character does or says later are there (a promise made, a
  secret learned, a decision, a change in a relationship). A character remembers an episode, not every clue and gesture:
  grade 4 or 5 when those are covered, and do not ask for details, objects or minor steps.
- voice: the memories are in the first person, natural and in the character's register, not clinical or purple.
- distinct: no two memories tell the same episode; each adds something.
- proportion: the number and length of the memories fit what happened; a short scene needs few memories.

Do not require particular words. List in "problems" each concrete defect, at most five, one short sentence each, quoting
the memory when useful; leave it empty when there is none."""

UNIFY_INSTRUCTIONS = """You grade how a language model tidied the memories of a character of a role-playing game: it may
discard a new memory that repeats another one, or join two into a single wording. You receive the character, the earlier
memories, the new memories, and the memories left after the tidying. Grade each criterion from 1 (bad) to 5 (excellent):

- repetitions_gone: no two memories left tell the same episode or fact.
- nothing_lost: every distinct fact of the earlier and new memories is still in the memories left, in the same or a
  joined wording.
- faithful: the memories left say nothing that the earlier and new memories do not say, and no fact is changed.
- voice: the memories left are in the first person, natural and in the character's register.

Do not require particular words. A tidying that rightly changed nothing deserves 5 on every criterion. List in "problems"
each concrete defect, at most five, one short sentence each; leave it empty when there is none."""


PROFILE_INSTRUCTIONS = """You grade how a language model updated the profile of a character of a role-playing game after a
scene. The profile has a «Now» (pending questions, goals, commitments, mood, condition, tensions) and proposals about
relationships. You receive the memories the model had already read, the new memories, the last messages of the scene
(which the model also saw, to know what still waits for an answer), the «Now» before and after, and the proposals. A fact
from any of these is grounded. Grade each criterion from 1 (bad) to 5 (excellent):

- grounded: every change follows from the new memories (or closes something they settle); nothing is invented, nothing
  contradicts the memories, and a relationship proposal says what the new memories show about that person.
- current: what the new memories change in the character's mood, condition, goals, commitments, pending questions and
  tensions is reflected; what they settle is removed. When nothing changed in some field and nothing needed to, that is
  right.
- concise: each field stays short and about the present, one line per topic; past events do not pile up, nothing is
  repeated across fields, and no proposal merely restates the old text.
- consistent: the new «Now» reads as one coherent person in the same register, without a mood and a condition that
  contradict each other.

Dates written as «Anno N, stagione, giorno D» are added by the game from the scene's date: they are not inventions. The
«Now» is written in the first person by design. Do not require particular words. List in "problems" each concrete defect,
at most five, one short sentence each; leave it empty when there is none."""


class ProfileVerdict(BaseModel):
    grounded: Grade
    current: Grade
    concise: Grade
    consistent: Grade
    problems: list[str] = Field(default_factory=list, max_length=5)


class RecallVerdict(BaseModel):
    faithful: Grade
    complete: Grade
    voice: Grade
    distinct: Grade
    proportion: Grade
    problems: list[str] = Field(default_factory=list, max_length=5)


class UnifyVerdict(BaseModel):
    repetitions_gone: Grade
    nothing_lost: Grade
    faithful: Grade
    voice: Grade
    problems: list[str] = Field(default_factory=list, max_length=5)


def grade_names(verdict: BaseModel) -> list[str]:
    return [name for name in type(verdict).model_fields if name != "problems"]


def judge_profile(model: str) -> GameProfile:
    return GameProfile(provider="chatgpt", model=model, reasoning_effort="low")


def judge[V: BaseModel](profile: GameProfile, instructions: str, sources: dict[str, Any], verdict: type[V]) -> V:
    auth = ChatGPTAuth(REPO_ROOT)
    result = generate_with_output_retry(
        profile, lambda chosen: ChatGPT(chosen, auth, usage_log_path(REPO_ROOT)), json_request(instructions, sources),
        schema=verdict.model_json_schema(),
    )
    return parse_reply(result, verdict)
