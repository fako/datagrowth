from typing import Any, ClassVar

from datagrowth.exceptions import DGHttpNoAuthentication
from datagrowth.llm import LLMCosts, LLMModel, LLMVendors
from datagrowth.registry import DATAGROWTH_REGISTRY, Tag
from datagrowth.resources.prompt.pydantic import PromptResource, PromptInputsValidator
import datagrowth.resources.http.extractors.requests  # noqa: F401 registers the requests extractor


# Models that support adaptive thinking and effort, which this resource always sends.
# Costs are in dollars per million tokens.
ANTHROPIC_OPTIONS = [("max_tokens", int,), ("effort", str,)]
DATAGROWTH_REGISTRY.register_llm(Tag(category="llm", value="anthropic/claude-sonnet-5-5"), LLMModel(
    identifier="claude-sonnet-5-5", vendor=LLMVendors.ANTHROPIC, max_inputs=1_000_000, max_outputs=128_000,
    costs=LLMCosts(input_tokens=2.00, output_tokens=10.00, cache_tokens=0.10), options=ANTHROPIC_OPTIONS,
))
DATAGROWTH_REGISTRY.register_llm(Tag(category="llm", value="anthropic/claude-opus-5-5"), LLMModel(
    identifier="claude-opus-5-5", vendor=LLMVendors.ANTHROPIC, max_inputs=1_000_000, max_outputs=128_000,
    costs=LLMCosts(input_tokens=4.00, output_tokens=20.00, cache_tokens=0.20), options=ANTHROPIC_OPTIONS,
))
# Haiku costs are for prompts up to 100K tokens, longer prompts cost five times as much
DATAGROWTH_REGISTRY.register_llm(Tag(category="llm", value="anthropic/claude-haiku-5-5"), LLMModel(
    identifier="claude-haiku-5-5", vendor=LLMVendors.ANTHROPIC, max_inputs=1_000_000, max_outputs=128_000,
    costs=LLMCosts(input_tokens=0.10, output_tokens=0.50, cache_tokens=0.01), options=ANTHROPIC_OPTIONS,
))


class AnthropicPromptResource(PromptResource):

    URI_TEMPLATE = "https://api.anthropic.com/v1/messages"
    NAMESPACE: ClassVar[Tag] = Tag(category="namespace", value="anthropic")
    DEFAULT_MODEL: ClassVar[Tag | None] = Tag(category="llm", value="anthropic/claude-sonnet-5-5")
    HEADERS = {
        "anthropic-version": "2023-06-01"
    }

    def auth_headers(self) -> dict:
        api_key = self.config.api_key
        if api_key is None:
            raise DGHttpNoAuthentication("Missing anthropic api_key configuration", resource=self)
        return {"x-api-key": api_key}

    def headers(self, *args: Any, **kwargs: Any) -> dict[str, str]:
        headers = super().headers(*args, **kwargs)
        headers["anthropic-version"] = "2023-06-01"
        return headers

    def data(self, prompt: str | None = None, model: str | None = None, **kwargs: Any) -> dict[str, Any]:
        assert model, "Data method expected to get a model name"
        assert prompt, "Data method expected to get a prompt"
        options = kwargs.get("options", {})
        options = dict(options) if isinstance(options, dict) else {}

        data: dict[str, Any] = {
            "model": model,
            "max_tokens": options.pop("max_tokens", self._get_llm_definition().max_outputs),
            "thinking": {"type": "adaptive"},
            "messages": [{"role": "user", "content": prompt}],
        }
        output_config: dict[str, Any] = {}
        if "effort" in options:
            output_config["effort"] = options.pop("effort")

        template = kwargs.get("template")
        if isinstance(template, str) and template.endswith(".json.tpl"):
            context = kwargs.get("context", {})
            output_config["format"] = {
                "type": "json_schema",
                "schema": context["json_schema"],
            }
        if output_config:
            data["output_config"] = output_config
        return data

    def handle_errors(self) -> None:
        # High-over checks of HTTP errors and wrong types
        super().handle_errors()
        if not super().success:  # failure in http layer, we don't need to handle anything else
            return None
        # Grabbing data to parse special case errors
        _, data = super().content
        assert isinstance(data, dict), f"AnthropicPromptResource has unexpected content of type: {type(data)}"

        error_message = None
        error_code = None
        stop_reason = data.get("stop_reason")
        if stop_reason == "max_tokens":
            error_code = self.ErrorCodes.MAX_TOKENS_EXCEEDED.value
            error_message = "Anthropic response exceeded maximum output tokens."
        elif stop_reason == "refusal":
            error_code = self.ErrorCodes.CONTENT_FILTER.value
            error_message = "Anthropic models declined to respond to the prompt."
        if error_code is not None and error_message is not None:
            self.update(self._error_resource(self.llm, self.signature, error_code, error_message))
        return None

    @property
    def content(self) -> tuple[str | None, Any]:
        # Do not try to render content when something went wrong
        if not self.success or not self.signature:
            return None, None
        _, data = super().content
        assert isinstance(data, dict), f"AnthropicPromptResource has unexpected content of type: {type(data)}"

        # Thinking and fallback blocks are skipped, only generated text is content
        text = "".join(
            block["text"] for block in data.get("content", [])
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
        )

        # Parse and return the message
        assert issubclass(self.INPUTS_VALIDATOR, PromptInputsValidator), \
            f"PromptResource needs PromptInputsValidator as INPUTS_VALIDATOR, but found '{self.INPUTS_VALIDATOR}'"
        llm = self._get_llm_definition()
        inputs = self.INPUTS_VALIDATOR.from_llm(llm, *self.signature.args, **self.signature.kwargs)
        if inputs.output:
            return "application/json", inputs.output.model_validate_json(text)
        return "text/plain", text

    ########################
    # Prompt helpers
    ########################

    def get_token_usage(self) -> dict[str, int]:
        if not self.success:
            raise RuntimeError("Can't calculate token usage for failed Resource")
        _, data = super(PromptResource, self).content
        assert isinstance(data, dict), f"AnthropicPromptResource has unexpected content of type: {type(data)}"
        usage = data["usage"]
        prompt = usage.get("input_tokens", 0)
        completion = usage.get("output_tokens", 0)
        return {
            "prompt": prompt,
            "completion": completion,
            "cache_creation": usage.get("cache_creation_input_tokens") or 0,
            "cache_read": usage.get("cache_read_input_tokens") or 0,
            "total": prompt + completion,
        }
