"""How the app compares the names of people and places."""

import re
from unicodedata import combining, normalize


LEADING_ARTICLE = re.compile(r"^(?:(?:il|lo|la|i|gli|le|un|uno|una)\s+|(?:l|un)')")


def plain(text: str) -> str:
    """Text without accents and case, with one kind of apostrophe."""
    stripped = "".join(char for char in normalize("NFD", text) if not combining(char))
    return stripped.casefold().replace("’", "'")


def name_key(name: str) -> str:
    """What two names must share to be the same alias: «il Viandante» and «viandante» share «viandante»."""
    words = " ".join(re.findall(r"[\w']+", plain(name)))
    return LEADING_ARTICLE.sub("", words, count=1).strip()
