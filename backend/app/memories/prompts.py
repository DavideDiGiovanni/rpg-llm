from app.core.prompts import prompt_rules
from app.i18n import Language


def memory_style(language: Language) -> str:
    """The writing rules of memories, shared by recall, unification, rewrites and merges."""
    return prompt_rules("memory_style", language)


def memory_instructions(language: Language) -> str:
    """The recall prompt: the rules of the recollection followed by the writing rules."""
    return f"{prompt_rules('memory', language)}\n\n{memory_style(language)}"
