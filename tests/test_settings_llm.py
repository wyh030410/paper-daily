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
