---
name: write-task-prompt
description: Template for a task prompt file in /prompts/tasks and how to add golden evals for it.
---

# Write a task prompt

Prompts are assembled at runtime as `master.md` + module file + task file + a compact DB context block.

## File: `prompts/tasks/<task>.md`

```markdown
# <task name>

## Purpose
One sentence.

## Inputs
- The context fields this task receives (from the DB context block).

## Output contract
`<ContractName>` (app/contracts/...). Return only this JSON.

## Length limit
e.g. one line / one sentence / 40–60 words / under 300 words.

## Good example 1
Input: ...
Output: ```json {...} ```

## Good example 2
...

## Bad example (and why)
Output: ... ← too long / two questions / restates the user / preachy.
```

## Rules
- English only in the prompt; output language = `user.language`.
- Hard length limits; one recommendation or one question max; personalize with the user's own targets.
- The LLM estimates identity and grams; it does NOT do arithmetic on totals or targets.

## Golden evals
Add cases to `tests/evals/` (see the `run-evals` skill): input, expected contract fields, tolerance, max length. Mark them `@pytest.mark.eval`.
