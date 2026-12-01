"""Classify one shopper message with OpenAI Structured Outputs (spec 004, Behaviour)."""

import os

import openai
from pydantic import ValidationError

from api.intent.prompt import PROMPT
from api.intent.schema import FILTER_FIELDS, SEARCH_INTENTS, IntentResult

DEFAULT_MODEL = "gpt-4o"


class IntentError(Exception):
    """A classification failure, with ``code`` and ``message`` ready for the envelope's error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def get_client() -> openai.OpenAI:
    """Build the real client. The SDK reads ``OPENAI_API_KEY`` from the environment."""
    return openai.OpenAI()


def classify(message: str, client: openai.OpenAI) -> IntentResult:
    """Return the intent and stated fields for one message, or raise ``IntentError``."""
    request = {
        "model": os.environ.get("INTENT_MODEL") or DEFAULT_MODEL,
        "instructions": PROMPT,
        "input": f"<message>\n{message}\n</message>",
        "text_format": IntentResult,
        "temperature": 0,
    }
    try:
        try:
            response = client.responses.parse(**request)
        except ValidationError:
            try:
                response = client.responses.parse(**request)
            except ValidationError as exc:
                raise IntentError("intent_invalid_output", str(exc)) from exc
    except openai.APIError as exc:
        raise IntentError("intent_upstream_error", str(exc)) from exc

    if response.status != "completed":
        detail = f"response status is {response.status}"
        reason = getattr(response.incomplete_details, "reason", None)
        if reason:
            detail += f" ({reason})"
        raise IntentError("intent_incomplete", detail)

    result = response.output_parsed
    if result is None:
        raise IntentError("intent_refused", "the model refused to classify the message")

    if result.intent not in SEARCH_INTENTS:
        result = result.model_copy(update=dict.fromkeys(FILTER_FIELDS))
    return result
