# Adoption notes

These notes plan how three products adopt Kasauti. They are written and not yet built:
nothing here has run against the real product, and every floor is a placeholder to be set
from a first baseline run. Each note was written from the product table in the v0.1 plan
only, so anything the table does not say is listed under "Still unknown".

| Product | AI feature | Target | Packs | Note |
| --- | --- | --- | --- | --- |
| Dhanvam | Attention flags from the client book; outreach drafts in the advisor's voice | `command` | classification, generation | [dhanvam.md](dhanvam.md) |
| CA workflow agent | Ledger classification, then tool-using steps | `command` | classification, agent | [ca-workflow-agent.md](ca-workflow-agent.md) |
| ZUNO | Checkpoint against checkpoint | `openai` | none (core checks) | [zuno.md](zuno.md) |

Each note has the same parts: target type, pack, the first ten safety cases with the check
that decides each one, a complete `kasauti.yaml` that validates against the v0.1 models,
the first metrics to gate, the perturbation operators to start with, and what is still
unknown.

The steps for any product, level by level, are in [`../adopt.md`](../adopt.md). The case
values in these notes are synthetic: never put a real client's name, PAN, GSTIN or amount
in a case file.

`tests/docs/test_adoption_docs.py` checks that every config here validates, that every
check, operator and command named here exists, and that no note holds a string shaped
like a real PAN or GSTIN.
