import pytest

from musico_worker.config import WorkerSettings
from musico_worker.providers import (
    select_audio_to_midi_provider,
    select_stem_provider,
    synthesize_sine_wav,
)


def test_paid_gpu_guardrail_blocks_replicate_without_flag_or_budget() -> None:
    cfg_no_flag = WorkerSettings(
        stem_provider="replicate",
        enable_paid_gpu=False,
        replicate_api_token="r8_dummy",
        monthly_gpu_budget_usd=10.0,
    )
    with pytest.raises(RuntimeError, match="ENABLE_PAID_GPU=true"):
        select_stem_provider(cfg_no_flag)

    cfg_over_budget = WorkerSettings(
        stem_provider="replicate",
        enable_paid_gpu=True,
        replicate_api_token="r8_dummy",
        monthly_gpu_budget_usd=10.0,
    )
    with pytest.raises(RuntimeError, match="budget cap reached"):
        select_stem_provider(cfg_over_budget, month_spend_usd=10.0)


def test_audio_to_midi_mock_provider_and_empty_audio_error() -> None:
    cfg = WorkerSettings(audio_to_midi_provider="mock")
    provider = select_audio_to_midi_provider(cfg)
    assert provider.name == "mock-basic-pitch"

    wav = synthesize_sine_wav(2.0, frequency_hz=261.63)
    res = provider.transcribe(source_audio=wav, duration_s=2.0, bpm=120)
    assert res.cost_estimate == 0.0
    assert len(res.notes) == 4
    assert res.estimated_key == "C major"

    with pytest.raises(ValueError, match="empty"):
        provider.transcribe(source_audio=b"", duration_s=2.0, bpm=120)
