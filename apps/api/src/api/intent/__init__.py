"""Intent engine: classify a shopper message (spec 004)."""

from api.intent.classify import IntentError, classify, get_client
from api.intent.prompt import PROMPT
from api.intent.schema import FILTER_FIELDS, SEARCH_INTENTS, Intent, IntentResult

__all__ = [
    "FILTER_FIELDS",
    "PROMPT",
    "SEARCH_INTENTS",
    "Intent",
    "IntentError",
    "IntentResult",
    "classify",
    "get_client",
]
