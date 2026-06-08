"""Prompt templates shared across providers.

The default and sanitize prompts live here rather than under any single
provider so that the pipeline and non-Gemini backends can reach them without
crossing module boundaries. Providers may import them, override them, or
ignore them entirely.
"""

DEFAULT_PROMPT = (
    'Respond ONLY with a single descriptive title in the EXACT format: '
    '"<Document Name> - <3-5 words detailing unique summaries or conclusions> - <date YY_MM>" '
    'for the following file text: "{text}".'
)

SANITIZE_PROMPT = 'Respond only with sanitized text for the following: "{text}"'
