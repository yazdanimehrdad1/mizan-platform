"""Runtime agents: one LLM job each, one prompt file each, one output contract each.

Agents never touch the database or each other. The orchestrator builds their
context from the DB, runs them through `AgentRunner`, and stores what they return.
"""
