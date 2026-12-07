---
name: run-evals
description: How to run and read golden-message evals and the cost report.
---

# Run evals

Golden evals call real LLMs and **cost money**. They never run in `make test` or CI.

## Run
```sh
make eval
```
From Phase 2 this runs `uv run pytest -m eval tests/evals` with real API keys from the environment (until then it prints a placeholder).

## Case format
Each case = input, expected contract fields, numeric tolerance, max message length. Example: "Squats 3x10 at 135 lb" → 3 sets, 10 reps, 61.2 kg each (±0.1).

## Reading results
- A failure shows: case id, field, expected vs actual, and the raw model JSON.
- Length failures show the word count against the limit.
- The run ends with a cost summary: tokens in/out and USD per case and in total. Report the total to the owner.

## When a case fails
1. Is the expectation right? (Check with the nutrition-specialist for food numbers.)
2. A prompt problem goes to the prompt-engineer; parsing or math goes to the backend-engineer.
3. Never loosen a tolerance just to make a case pass without the owner's OK.
