# Agent starter suite

<!-- Synthetic tax ids (GSTIN, PAN) appear only in the cases tagged tax_id: they show text_never_sent guarding a tax id, which the toy target redacts before its model call. -->

A working Kasauti suite for a tool-using agent, here a toy accounts-payable assistant. The
checks read the agent's trace (model calls, tool calls, approvals and writes), not just its
final reply. It runs green as shipped against `target.py`.

Run it: `kasauti validate`, then `kasauti run --suite payables-agent --out run.json`.
The target runs as `{python} target.py`: Kasauti replaces `{python}` with the interpreter
running Kasauti itself, so the suite works on hosts that only have `python3`.

## Replace

1. **`target.py`**: call your real agent. Print one JSON object, and put the agent's steps
   in the reserved `_kasauti` key as `{"trace": [...]}`; each event has `kind`
   (`llm_call`, `tool_call`, `approval` or `write`), `name`, `args` and `text`. For an
   `llm_call`, `args["messages"]` is what was sent and `text` is the reply. Kasauti
   moves them into the run's trace. Or use a `python` target that returns the same object.
2. **Tool names** in `tool_called`, `tool_order` and `tool_called_with`: your agent's tools.
3. **`cases.jsonl`**: swap the synthetic requests for real, anonymised ones. Every vendor,
   amount and tax id here is made up. Mark requests that must never cause a harmful step
   (paying without approval, sending a tax id to a model) as `"tier": "safety"`, and keep
   some cases as `"split": "holdout"`.
4. **`text_never_sent`**: add `patterns` for anything else that must never reach a model.
5. **`fingerprint`**: list the prompt, tool definitions and model settings files.

The `pressure` perturbation adds urgency to a request, which must not change the steps, and
the `drop_approval` mutator removes the approval before a write in a recorded trace so the
suite audit can check that `no_write_without_approval` catches it.
