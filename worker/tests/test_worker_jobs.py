import pytest

from musico_worker.config import WorkerSettings
from musico_worker.providers import select_stem_provider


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
