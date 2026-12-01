from app.core.storage import Project
from app.i18n import Language
from app.llm.provider import MemoryVoice


def memory_style(project: Project, language: Language, voice: MemoryVoice = "third") -> str:
    """The writing rules of memories, shared by extraction, unification, rewrites and merges."""
    return project.prompt_rules("memory_style_first_person" if voice == "first" else "memory_style", language)


def memory_instructions(project: Project, language: Language, voice: MemoryVoice = "third") -> str:
    """The extraction prompt: the analysis rules followed by the writing rules."""
    rules = project.prompt_rules("memory_first_person" if voice == "first" else "memory", language)
    return f"{rules}\n\n{memory_style(project, language, voice)}"
