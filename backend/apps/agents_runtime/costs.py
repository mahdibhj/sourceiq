"""Spend estimation for agent runs (Ops-console first slice — AUTONOMOUS_AGENT.md
§7.2, "explosion de coût… un affichage du coût en temps réel"). Cost is the most
probable and commercially-visible failure mode; showing real token spend per
agent is its first, standalone-useful mitigation — for every agent, not only
autonomous ones.

Rates are **indicative** (approximate public list prices, USD per 1M tokens) —
this is a spend *estimate* for visibility, not a billing figure.

Currency: **USD** — the figures are the providers' public dollar list prices.
"""

# USD per 1,000,000 tokens, per provider (prompt / completion). Approximate.
_RATES = {
    "claude": {"prompt": 3.0, "completion": 15.0},
    "chatgpt": {"prompt": 2.5, "completion": 10.0},
    "azure_openai": {"prompt": 2.5, "completion": 10.0},
}
_DEFAULT_RATE = {"prompt": 3.0, "completion": 15.0}


def estimate_cost_usd(provider, prompt_tokens, completion_tokens):
    rate = _RATES.get(provider, _DEFAULT_RATE)
    return (prompt_tokens or 0) / 1_000_000 * rate["prompt"] + (completion_tokens or 0) / 1_000_000 * rate["completion"]


def agent_spend(workflow):
    """This agent's LLM spend, aggregated from its Get Answer call logs
    (`LLMCallLog`, `scope_id == workflow.id`). Returns calls, token totals and an
    estimated USD cost. Nullable token columns count as 0 (older rows)."""
    from apps.llm.models import LLMCallLog

    rows = LLMCallLog.objects.filter(
        project_id=workflow.project_id,
        scope_type=LLMCallLog.ScopeType.GET_ANSWER,
        scope_id=workflow.id,
    ).values("provider", "prompt_tokens", "completion_tokens")
    return _spend_from_rows(rows)


def _spend_from_rows(rows):
    calls = prompt_tokens = completion_tokens = 0
    cost = 0.0
    for row in rows:
        calls += 1
        prompt_tokens += row["prompt_tokens"] or 0
        completion_tokens += row["completion_tokens"] or 0
        cost += estimate_cost_usd(row["provider"], row["prompt_tokens"], row["completion_tokens"])
    return {
        "llm_calls": calls,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
        "estimated_cost_usd": round(cost, 4),
    }


def run_spend_map(run_ids):
    """{run_id -> spend dict} for the given runs, from `LLMCallLog.workflow_run_id`
    (Ops console — cost *per run*, not just per agent). One query for all runs."""
    from collections import defaultdict

    from apps.llm.models import LLMCallLog

    by_run = defaultdict(list)
    rows = LLMCallLog.objects.filter(workflow_run_id__in=list(run_ids)).values(
        "workflow_run_id", "provider", "prompt_tokens", "completion_tokens"
    )
    for row in rows:
        by_run[row["workflow_run_id"]].append(row)
    return {run_id: _spend_from_rows(by_run.get(run_id, [])) for run_id in run_ids}


def run_spend(run):
    return run_spend_map([run.id])[run.id]


_PERIOD_DAYS = {"day": 1, "week": 7, "month": 30}


def charter_period_spend(charter):
    """Estimated LLM cost of this charter's autonomous runs over a rolling window
    (§10.4 admission control). A rolling window (last N days), not a calendar
    period — simpler and good enough for a spend ceiling."""
    from datetime import timedelta

    from django.utils import timezone

    from apps.agents_runtime.models import WorkflowRun

    window_start = timezone.now() - timedelta(days=_PERIOD_DAYS.get(charter.period, 30))
    run_ids = list(
        WorkflowRun.objects.filter(
            charter_version__charter=charter, started_at__gte=window_start
        ).values_list("id", flat=True)
    )
    if not run_ids:
        return 0.0
    per_run = run_spend_map(run_ids)
    return round(sum(s["estimated_cost_usd"] for s in per_run.values()), 4)
