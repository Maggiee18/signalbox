"""The models Signalbox knows, who runs them, and their list price.

Prices are US dollars per million tokens, from https://console.groq.com/docs/models on 29 December 2026.
Dollars per million tokens is the same number as millionths of a dollar per token, so costs are counted
in whole millionths ("micros") and never lose cents to rounding.
"""

import math
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Model:
    provider: str
    input_price: Decimal
    output_price: Decimal

    def cost_micros(self, prompt_tokens, completion_tokens):
        """Estimated cost at list price, rounded up."""
        return math.ceil(prompt_tokens * self.input_price + completion_tokens * self.output_price)


GROQ_MODELS = {
    "openai/gpt-oss-120b": Model("groq", Decimal("0.33"), Decimal("0.71")),
    "openai/gpt-oss-20b": Model("groq", Decimal("0.17"), Decimal("0.36")),
}
# Each fake model behaves one way, so a test picks a failure by picking a model.
FAKE_MODELS = {f"fake/{name}": Model("fake", Decimal(1), Decimal(2)) for name in (
    "ok", "backup", "slow", "rate-limited", "broken", "echo-error", "retired", "bad-key", "redirect", "nonsense")}


def catalogue(settings):
    return {**GROQ_MODELS, **(FAKE_MODELS if settings.fake_base_url else {})}
