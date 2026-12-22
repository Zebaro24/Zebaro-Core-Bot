"""What a User-Agent says: a bot or not, and roughly which device and browser.

Bots come from the maintained crawler-user-agents list (Googlebot, GPTBot, curl, headless Chrome,
link previews…). Device and browser are three and a handful of words: enough for a table, too coarse
to tell people apart.
"""

from functools import lru_cache

from crawleruseragents import is_crawler

# Order matters: Edge, Opera and Samsung say "Chrome" too, and Chrome says "Safari".
_BROWSERS = (
    ("Edge", ("Edg/", "EdgA/", "EdgiOS/")),
    ("Opera", ("OPR/", "OPT/")),
    ("Samsung Internet", ("SamsungBrowser/",)),
    ("Firefox", ("Firefox/", "FxiOS/")),
    ("Chrome", ("Chrome/", "CriOS/")),
    ("Safari", ("Safari/",)),
)


@lru_cache(maxsize=512)
def is_bot(user_agent: str) -> bool:
    """A browser always names itself, so an empty User-Agent is a script."""
    return not user_agent.strip() or is_crawler(user_agent)


def device(user_agent: str) -> str:
    if "iPad" in user_agent or ("Android" in user_agent and "Mobile" not in user_agent):
        return "tablet"
    if "Mobi" in user_agent or "iPhone" in user_agent:
        return "mobile"
    return "desktop"


def browser(user_agent: str) -> str:
    return next((name for name, marks in _BROWSERS if any(mark in user_agent for mark in marks)), "other")
