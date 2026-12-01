"""Day 1 smoke test for the Gemini API (3 requests). Run after putting GEMINI_API_KEY in .env:

    uv run python scripts/smoke_gemini.py

Checks: (1) structured output into a Pydantic model, (2) manual function calling with automatic
calling disabled, (3) whether tools and a response schema can be combined in one call. Prints
the usage-metadata fields so the gateway can be written against the real names.
"""

from google import genai
from google.genai import types
from pydantic import BaseModel

from rca.config import get_settings


class Finding(BaseModel):
    """The structured answer the smoke test asks for."""

    service: str
    error_code: str
    likely_cause: str


def get_error_summary(service: str) -> dict:
    """Return error counts for a service in the incident window."""
    return {"service": service, "errors": {"PAY-4012": 128}}


def main() -> None:
    """Check the key, structured output, tool calling, and both together."""
    settings = get_settings()
    client = genai.Client(
        api_key=settings.require("gemini_api_key"),
        http_options=types.HttpOptions(timeout=settings.llm_timeout_s * 1000),
    )
    model = settings.llm_model_default
    print(f"model: {model}")

    # 1. structured output
    response = client.models.generate_content(
        model=model,
        contents="payment-service logs PAY-4012 'Could not get a database connection'. Summarise.",
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=Finding,
            thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW),
        ),
    )
    print("1 structured:", response.parsed)
    print("  usage fields:", response.usage_metadata)

    # 2. manual function calling
    tools_cfg = types.GenerateContentConfig(
        tools=[get_error_summary],
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW),
    )
    response = client.models.generate_content(
        model=model,
        contents="Which errors does payment-service have? Use the tool.",
        config=tools_cfg,
    )
    print("2 function calls:", [(call.name, call.args) for call in (response.function_calls or [])])

    # 3. tools + schema together
    try:
        response = client.models.generate_content(
            model=model,
            contents="Look up payment-service errors with the tool, then answer.",
            config=types.GenerateContentConfig(
                tools=[get_error_summary],
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                response_mime_type="application/json",
                response_schema=Finding,
            ),
        )
        print(
            "3 tools+schema: accepted; calls:", response.function_calls, "parsed:", response.parsed
        )
    except Exception as exc:  # reporting whatever the API says is the point here
        print(f"3 tools+schema: rejected ({type(exc).__name__}: {exc})")


if __name__ == "__main__":
    main()
