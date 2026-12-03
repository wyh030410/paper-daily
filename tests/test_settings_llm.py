"""LLM provider selection (no network): OpenAI-compatible endpoint vs DeepSeek."""

import pytest

from config.settings import Settings, build_llm


def _settings(**kw) -> Settings:
    return Settings(categories=["cs.AI"], keyword_groups={}, **kw)


def test_compat_endpoint_takes_precedence():
    llm = build_llm(
        _settings(
            llm_base_url="https://relay.example.com/v1",
            llm_api_key="sk-test",
            llm_model="some-model",
            deepseek_api_key="sk-deepseek",
        )
    )
    assert type(llm).__name__ == "_CompatChat"
    assert llm.model_name == "some-model"
    assert str(llm.openai_api_base) == "https://relay.example.com/v1"
    assert llm.temperature is None  # not sent unless LLM_TEMPERATURE is set


def test_compat_endpoint_requires_key_and_model():
    with pytest.raises(ValueError, match="LLM_API_KEY"):
        build_llm(_settings(llm_base_url="https://relay.example.com/v1"))
    with pytest.raises(ValueError, match="LLM_MODEL"):
        build_llm(
            _settings(llm_base_url="https://relay.example.com/v1", llm_api_key="k")
        )


def test_falls_back_to_deepseek():
    llm = build_llm(_settings(deepseek_api_key="sk-deepseek"))
    assert type(llm).__name__ == "ChatDeepSeek"


def test_no_provider_configured_is_a_clear_error():
    with pytest.raises(ValueError, match="未配置 LLM"):
        build_llm(_settings())


def test_plain_method_wraps_reply_text_without_tools():
    """Default "plain" method: no tools / tool_choice, reply text -> schema."""
    from langchain_core.messages import AIMessage
    from pydantic import BaseModel

    from config.settings import _message_text

    class Out(BaseModel):
        core_contribution: str

    llm = build_llm(
        _settings(
            llm_base_url="https://relay.example.com/v1",
            llm_api_key="sk-test",
            llm_model="some-model",
        )
    )
    chain = llm.with_structured_output(Out)
    # first step is the bare model (no bound tools), last step wraps the text
    assert chain.first is llm
    assert chain.last.invoke(AIMessage(content="  贡献。 ")) == Out(core_contribution="贡献。")

    blocks = [{"type": "thinking", "thinking": "..."}, {"type": "text", "text": "要点"}]
    assert _message_text(AIMessage(content=blocks)) == "要点"
    with pytest.raises(ValueError):
        _message_text(AIMessage(content=""))
