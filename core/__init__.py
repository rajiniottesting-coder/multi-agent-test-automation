"""Shared infrastructure used by every agent.

    llm_client      provider-agnostic LLM calls
    schemas         Pydantic contracts at every LLM boundary
    app_context     config + app inventory loading
    usage_ledger    per-story token and cost accounting
    board_status    board column automation
    impact_graph    scenario -> step -> page method -> element -> Component graph (Agent 0)
"""

# Every log record of every agent and script is redacted (core.redaction):
# a run's log is public with the repository.
from core.redaction import redact_log_records as _redact_log_records

_redact_log_records()
