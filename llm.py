from abc import ABC, abstractmethod
from dataclasses import dataclass


# USD per 1K tokens: (input_rate, output_rate)
COST_TABLE: dict = {
    # Qwen classic
    "qwen-flash":         (0.00015, 0.00045),
    "qwen-turbo":         (0.0003,  0.0006),
    "qwen-plus":          (0.0004,  0.0012),
    "qwen-max":           (0.0024,  0.0080),
    "qwen-long":          (0.0005,  0.0020),
    # Qwen3 series
    "qwen3-8b":           (0.0001,  0.0004),
    "qwen3-14b":          (0.0002,  0.0006),
    "qwen3-30b-a3b":      (0.0004,  0.0012),
    "qwen3-32b":          (0.0006,  0.0018),
    "qwen3-235b-a22b":    (0.0014,  0.0056),
    "qwen3-max":          (0.0024,  0.0080),
    # Qwen3.5 / 3.6 / 3.7
    "qwen3.5-flash":      (0.00015, 0.00045),
    "qwen3.5-plus":       (0.0004,  0.0012),
    "qwen3.5-27b":        (0.0005,  0.0015),
    "qwen3.6-flash":      (0.00015, 0.00045),
    "qwen3.6-plus":       (0.0004,  0.0012),
    "qwen3.7-max":        (0.0024,  0.0080),
    "qwen3.7-plus":       (0.0006,  0.0018),
    # DeepSeek
    "deepseek-v3.2":      (0.0003,  0.0009),
    "deepseek-v4-flash":  (0.00015, 0.00060),
    "deepseek-v4-pro":    (0.0006,  0.0024),
    # Others
    "kimi-k2.6":          (0.0006,  0.0024),
    "glm-5.1":            (0.0003,  0.0009),
    "qwq-plus":           (0.0006,  0.0024),
    "ccai-pro":           (0.0006,  0.0018),
    # Claude
    "claude-haiku-4-5":            (0.001,  0.005),
    "claude-sonnet-4-5":           (0.003,  0.015),
    "claude-3-5-haiku-20241022":   (0.001,  0.005),
    "claude-3-5-sonnet-20241022":  (0.003,  0.015),
    "claude-3-haiku-20240307":     (0.00025,0.00125),
}
DEFAULT_COST = (0.001, 0.003)


class BudgetExhaustedError(Exception):
    pass


@dataclass
class TokenCost:
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float


class BudgetTracker:
    def __init__(self, budget_usd: float):
        self._budget = budget_usd
        self._spent = 0.0
        self._records: list = []

    def record(self, model: str, in_tokens: int, out_tokens: int) -> None:
        in_rate, out_rate = COST_TABLE.get(model, DEFAULT_COST)
        cost = (in_tokens / 1000) * in_rate + (out_tokens / 1000) * out_rate
        self._spent += cost
        self._records.append(TokenCost(model, in_tokens, out_tokens, cost))
        if self._spent > self._budget:
            raise BudgetExhaustedError(
                f"Budget exhausted: spent ${self._spent:.4f} of ${self._budget:.4f}"
            )

    def total_spent(self) -> float:
        return self._spent

    def remaining(self) -> float:
        return max(0.0, self._budget - self._spent)

    def summary(self) -> dict:
        return {
            "budget_usd": self._budget,
            "spent_usd": round(self._spent, 6),
            "remaining_usd": round(self.remaining(), 6),
            "calls": len(self._records),
        }


class LLMClient(ABC):
    @abstractmethod
    def chat(self, messages: list, model: str) -> str:
        pass


class QwenClient(LLMClient):
    """OpenAI-compatible client for Alibaba Cloud DashScope / Qwen models."""

    def __init__(self, api_key: str, base_url: str, budget_tracker: BudgetTracker):
        try:
            from openai import OpenAI
        except ImportError:
            raise ImportError("openai package required: pip install openai")
        self._client = OpenAI(api_key=api_key, base_url=base_url)
        self._budget = budget_tracker

    def chat(self, messages: list, model: str) -> str:
        response = self._client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.9,
        )
        content = response.choices[0].message.content or ""
        usage = response.usage
        if usage and usage.prompt_tokens is not None:
            in_tok  = usage.prompt_tokens
            out_tok = usage.completion_tokens or 0
        else:
            # Fallback: estimate from character count (~4 chars per token)
            in_chars  = sum(len(m.get("content", "")) for m in messages)
            in_tok    = max(1, in_chars  // 4)
            out_tok   = max(1, len(content) // 4)
        self._budget.record(model, in_tok, out_tok)
        return content


class AnthropicClient(LLMClient):
    """Anthropic Claude client."""

    def __init__(self, api_key: str, budget_tracker: BudgetTracker):
        try:
            import anthropic
        except ImportError:
            raise ImportError("anthropic package required: pip install anthropic")
        import anthropic as _anthropic
        self._client = _anthropic.Anthropic(api_key=api_key)
        self._budget = budget_tracker

    def chat(self, messages: list, model: str) -> str:
        system_content = ""
        user_messages = []
        for msg in messages:
            if msg["role"] == "system":
                system_content = msg["content"]
            else:
                user_messages.append(msg)

        response = self._client.messages.create(
            model=model,
            max_tokens=1024,
            system=system_content if system_content else "You are a helpful assistant.",
            messages=user_messages,
        )
        self._budget.record(model, response.usage.input_tokens, response.usage.output_tokens)
        return response.content[0].text if response.content else ""
