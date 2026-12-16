import re

from .query_builder import PublicationCountPlan


REFERENCE_PROMPT = (
    "Show the number of FSU publications by year from 2020 to 2025."
)


def _normalize(prompt: str) -> str:
    return re.sub(r"[?.!]+$", "", prompt.strip().lower())


def adapt_root_prompt(prompt: str) -> PublicationCountPlan:
    normalized = _normalize(prompt)
    supported = {
        "demo",
        _normalize(REFERENCE_PROMPT),
    }
    if normalized not in supported:
        raise ValueError(
            f'Unsupported question. Try: "{REFERENCE_PROMPT}"'
        )
    return PublicationCountPlan()
