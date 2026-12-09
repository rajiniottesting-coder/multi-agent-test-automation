# Tested models

Which models the agents have been proven on, by replaying the prompt
regression set (`scripts/prompt_regression.py`) on each model. A model not in
this table may work; it has not been shown to.

## How a model is tested

1. Start **Prompt regression** by hand (`prompt_regression.yml`) with
   `agents: agent1,agent2,agent3` and `model: <the model's name at the gateway>`.
   Every replay is a dry run: nothing is written to the tracker or the
   repository. The fallback is not used - a model that fails, fails.
2. Read the run's comment or summary: each replayed story is ✅ or ❌, with
   what failed.
3. Record the run here: the date, the run, and each agent's result. Set the
   model's price in `pricing.models` (config/config.yaml) before using it, so
   the ledger prices its calls right.

A model is **tested** for an agent when every replay of that agent holds.

## Results

| Model | Agent 1 (test cases) | Agent 2 (code) | Agent 3 (review) | Run | Date |
|---|---|---|---|---|---|

The rows are added by the evidence pull request of the run that tested them;
none is written without a run.
