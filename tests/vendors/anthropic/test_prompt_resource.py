import pytest

from pathlib import Path
from datetime import datetime, timezone
from typing import ClassVar
from uuid import uuid4
from pydantic import BaseModel, ConfigDict

from datagrowth.exceptions import DGHttpNoAuthentication
from datagrowth.configuration import create_config
from datagrowth.llm import LLMModel, LLMVendors
from datagrowth.registry import DATAGROWTH_REGISTRY, Tag
from datagrowth.resources.pydantic import Result
from datagrowth.resources.http.signature import HttpMethod
from datagrowth.resources.prompt.pydantic import PromptInputsValidator, PromptResource
from datagrowth.resources.storage.file_system import FileSystemStorage
from datagrowth.vendors.anthropic.resources import AnthropicPromptResource


class JsonOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")  # Anthropic requires additionalProperties false on objects
    answer: str


class MockAnthropicPromptResource(AnthropicPromptResource):
    STORAGE: ClassVar[Tag | None] = Tag(category="storage", value="file_system")


PROMPTS_DIRECTORY = Path(__file__).parent / "prompts"
ANTHROPIC_DEFAULT_TAG = Tag(category="llm", value="anthropic/claude-sonnet-5-5")
ANTHROPIC_DEFAULT_MODEL = DATAGROWTH_REGISTRY.get_llm(ANTHROPIC_DEFAULT_TAG)


@pytest.fixture
def resource() -> MockAnthropicPromptResource:
    config = create_config("anthropic", {"api_key": "anthropic-test-key"})
    return MockAnthropicPromptResource(config=config, llm=ANTHROPIC_DEFAULT_TAG)


@pytest.fixture
def mock_anthropic_content(monkeypatch: pytest.MonkeyPatch):
    def mock_content(data: dict | None) -> None:
        monkeypatch.setattr(PromptResource, "content", property(lambda _self: ("application/json", data)))

    return mock_content


def configure_storage(resource: MockAnthropicPromptResource) -> None:
    assert isinstance(resource.storage, FileSystemStorage)
    resource.storage.config.update({
        "directories": {
            "project": None,
            "data": "snapshots",
            "snapshots": "snapshots",
            "tmp": str(Path("/tmp")),
            "templates": str(PROMPTS_DIRECTORY),
        },
    })


# ==============================
# validate_inputs
# ==============================


def test_validate_inputs_accepts_llm_allowed_options() -> None:
    inputs = PromptInputsValidator.from_llm(
        ANTHROPIC_DEFAULT_MODEL,
        "chat.tpl",
        options={"max_tokens": 1024, "effort": "low"},
    )

    assert inputs.args == ("chat.tpl", None)
    assert inputs.kwargs["options"] == {"max_tokens": 1024, "effort": "low"}


def test_validate_inputs_rejects_unsupported_option() -> None:
    with pytest.raises(ValueError, match="unsupported option 'temperature'"):
        PromptInputsValidator.from_llm(ANTHROPIC_DEFAULT_MODEL, "chat.tpl", options={"temperature": 0.7})


def test_validate_inputs_rejects_option_with_invalid_type() -> None:
    with pytest.raises(ValueError, match="option 'max_tokens'.*expected type 'int'"):
        PromptInputsValidator.from_llm(ANTHROPIC_DEFAULT_MODEL, "chat.tpl", options={"max_tokens": "many"})


def test_validate_inputs_accepts_template_name_with_tpl_extension() -> None:
    inputs = PromptInputsValidator.from_llm(ANTHROPIC_DEFAULT_MODEL, "chat.tpl")
    assert inputs.template == "chat.tpl"


def test_validate_inputs_rejects_template_name_without_tpl_extension() -> None:
    with pytest.raises(ValueError, match="expected template name to have the .tpl or json.tpl extension"):
        PromptInputsValidator.from_llm(ANTHROPIC_DEFAULT_MODEL, "chat.txt")


def test_validate_inputs_defaults_method_to_post() -> None:
    inputs = PromptInputsValidator.from_llm(ANTHROPIC_DEFAULT_MODEL, "chat.tpl")
    assert inputs.method == HttpMethod.POST


def test_validate_inputs_rejects_non_post_method() -> None:
    with pytest.raises(ValueError, match="only supports POST method"):
        PromptInputsValidator.from_llm(ANTHROPIC_DEFAULT_MODEL, "chat.tpl", method=HttpMethod.GET)


def test_validate_inputs_rejects_json_template_without_output() -> None:
    with pytest.raises(ValueError, match="requires output to be set"):
        PromptInputsValidator.from_llm(ANTHROPIC_DEFAULT_MODEL, "chat.json.tpl")


def test_validate_inputs_sets_json_schema_for_json_template() -> None:
    inputs = PromptInputsValidator.from_llm(
        ANTHROPIC_DEFAULT_MODEL,
        "chat.json.tpl",
        output=JsonOutput,
        context={"name": "DataGrowth"},
    )

    assert "json_schema" in inputs.context
    assert inputs.context["json_schema"] == JsonOutput.model_json_schema()


# ==============================
# prepare_extract
# ==============================


def test_prepare_extract_renders_template_and_builds_signature(resource: MockAnthropicPromptResource) -> None:
    configure_storage(resource)
    signature = resource.prepare_extract("hello_world.tpl", context={"name": "DataGrowth"}, options={"effort": "low"})

    assert signature.method == HttpMethod.POST
    assert signature.url == "https://api.anthropic.com/v1/messages"
    assert signature.kwargs["context"] == {"name": "DataGrowth"}
    assert signature.kwargs["options"] == {"effort": "low"}
    assert isinstance(signature.data, dict)
    assert signature.data["model"] == ANTHROPIC_DEFAULT_MODEL.identifier
    assert signature.data["max_tokens"] == ANTHROPIC_DEFAULT_MODEL.max_outputs
    assert signature.data["thinking"] == {"type": "adaptive"}
    assert signature.data["output_config"] == {"effort": "low"}
    assert signature.data["messages"][0]["role"] == "user"
    assert signature.data["messages"][0]["content"].strip() == \
        "Hello, I'm DataGrowth! Please repeat only my name, thank you!"


def test_prepare_extract_uses_max_tokens_option(resource: MockAnthropicPromptResource) -> None:
    configure_storage(resource)
    signature = resource.prepare_extract("hello_world.tpl", context={"name": "DataGrowth"},
                                         options={"max_tokens": 1024})

    assert isinstance(signature.data, dict)
    assert signature.data["max_tokens"] == 1024
    assert "output_config" not in signature.data


def test_prepare_extract_builds_json_output_format_for_json_template(resource: MockAnthropicPromptResource) -> None:
    configure_storage(resource)
    schema = JsonOutput.model_json_schema()
    signature = resource.prepare_extract(
        "json_response.json.tpl",
        output=JsonOutput,
        context={"name": "DataGrowth"},
        options={"effort": "low"},
    )

    assert isinstance(signature.data, dict)
    assert signature.data["messages"][0]["role"] == "user"
    message = signature.data["messages"][0]["content"]
    assert schema["title"] in message
    assert str(schema) in message
    assert signature.kwargs["context"]["json_schema"] == schema
    assert signature.data["output_config"] == {
        "effort": "low",
        "format": {
            "type": "json_schema",
            "schema": schema,
        },
    }


def test_prepare_extract_raises_without_anthropic_api_key() -> None:
    config = create_config("anthropic", {"api_key": None})
    resource = MockAnthropicPromptResource(config=config, llm=ANTHROPIC_DEFAULT_TAG)
    configure_storage(resource)

    with pytest.raises(DGHttpNoAuthentication, match="Missing anthropic api_key configuration"):
        resource.prepare_extract("hello_world.tpl", context={"name": "DataGrowth"})


# ==============================
# handle_errors
# ==============================


def test_handle_errors_sets_max_tokens_exceeded_status(resource: MockAnthropicPromptResource,
                                                       mock_anthropic_content) -> None:
    mock_anthropic_content({
        "stop_reason": "max_tokens",
        "content": [{"type": "text", "text": "truncated output"}],
    })
    resource.status = 200
    resource.result = Result(content_type="application/json", body="{}", errors=None)

    resource.handle_errors()

    assert resource.status == resource.ErrorCodes.MAX_TOKENS_EXCEEDED.value
    assert resource.result is not None
    assert resource.result.errors == "Anthropic response exceeded maximum output tokens."


def test_handle_errors_sets_content_filter_status(resource: MockAnthropicPromptResource,
                                                  mock_anthropic_content) -> None:
    mock_anthropic_content({
        "stop_reason": "refusal",
        "content": [],
    })
    resource.status = 200
    resource.result = Result(content_type="application/json", body="{}", errors=None)

    resource.handle_errors()

    assert resource.status == resource.ErrorCodes.CONTENT_FILTER.value
    assert resource.result is not None
    assert resource.result.errors == "Anthropic models declined to respond to the prompt."


def test_handle_errors_keeps_successful_response(resource: MockAnthropicPromptResource, mock_anthropic_content) -> None:
    mock_anthropic_content({
        "stop_reason": "end_turn",
        "content": [{"type": "text", "text": "DataGrowth"}],
    })
    resource.status = 200
    resource.result = Result(content_type="application/json", body="{}", errors=None)

    resource.handle_errors()

    assert resource.status == 200
    assert resource.result is not None
    assert resource.result.errors is None


# ==============================
# extract
# ==============================


def test_extract_returns_template_not_found_error_resource(resource: MockAnthropicPromptResource) -> None:
    configure_storage(resource)

    extracted = resource.extract("missing.tpl")

    assert extracted.status == resource.ErrorCodes.TEMPLATE_DOES_NOT_EXIST.value
    assert extracted.result is not None
    assert extracted.result.errors is not None
    assert "missing.tpl" in extracted.result.errors


def test_extract_returns_template_render_error_resource(resource: MockAnthropicPromptResource) -> None:
    configure_storage(resource)
    extracted = resource.extract("broken.tpl", context={"name": "DataGrowth"})

    assert extracted.status == resource.ErrorCodes.TEMPLATE_RENDER_ERROR.value
    assert extracted.result is not None
    assert extracted.result.errors is not None
    assert "broken.tpl" in extracted.result.errors


def test_extract_returns_max_tokens_estimate_exceeded_error_resource() -> None:
    token_limited_tag = Tag(category="llm", value=f"anthropic/test-max-inputs-{uuid4().hex}")
    token_limited_llm = LLMModel(
        identifier=ANTHROPIC_DEFAULT_MODEL.identifier,
        vendor=LLMVendors.ANTHROPIC,
        max_inputs=3,
        max_outputs=128_000,
        options=[("max_tokens", int), ("effort", str)],
    )
    DATAGROWTH_REGISTRY.register_llm(token_limited_tag, token_limited_llm)
    try:
        resource = MockAnthropicPromptResource(llm=token_limited_tag)
        configure_storage(resource)
        extracted = resource.extract("long.tpl")

        assert extracted.status == resource.ErrorCodes.MAX_TOKENS_ESTIMATE_EXCEEDED.value
        assert extracted.result is not None
        assert extracted.result.errors is not None
        assert "too many tokens" in extracted.result.errors
    finally:
        DATAGROWTH_REGISTRY.unregister_llm(token_limited_tag)


@pytest.mark.snapshots
def test_extract_hello_world_template(resource: MockAnthropicPromptResource) -> None:
    configure_storage(resource)
    if resource.storage is not None and resource.storage.config.snapshots:
        resource.config = create_config("anthropic", {})
    extracted = resource.extract("hello_world.tpl", context={"name": "DataGrowth"}, options={"effort": "low"})
    extracted.close()

    if resource.storage is not None and resource.storage.config.snapshots:
        pytest.skip("Snapshots mode enabled: assertions disabled for snapshot recording.")

    assert isinstance(extracted, MockAnthropicPromptResource)
    assert extracted.signature is not None
    assert extracted.result is not None
    assert extracted.result.created_at <= datetime.now(timezone.utc)
    assert extracted.status == 200
    assert resource.extractor is not None
    assert resource.extractor.config.timeout == 1200
    content_type, data = extracted.content
    assert content_type == "text/plain"
    assert data == "DataGrowth"


@pytest.mark.snapshots
def test_extract_json_response_template(resource: MockAnthropicPromptResource) -> None:
    configure_storage(resource)
    if resource.storage is not None and resource.storage.config.snapshots:
        resource.config = create_config("anthropic", {})
    extracted = resource.extract(
        "json_response.json.tpl",
        output=JsonOutput,
        context={"name": "DataGrowth"},
        options={"effort": "low"},
    )
    extracted.close()

    if resource.storage is not None and resource.storage.config.snapshots:
        pytest.skip("Snapshots mode enabled: assertions disabled for snapshot recording.")

    assert isinstance(extracted, MockAnthropicPromptResource)
    assert extracted.signature is not None
    assert extracted.result is not None
    assert extracted.result.created_at <= datetime.now(timezone.utc)
    assert extracted.status == 200
    content_type, data = extracted.content
    assert content_type == "application/json"
    assert data == JsonOutput(answer="Hi!")
