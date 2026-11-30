# Text generation starter suite

A working Kasauti suite for a feature that writes text, here customer support replies
from a list of facts. It runs green as shipped against `target.py`, a template writer.

Run it: `kasauti validate`, then `kasauti run --suite replies --out run.json`.

## Replace

1. **`target.py`**: call your real generator and print `{"text": "..."}`. Or switch the
   target to `python`, `http` or `openai` in `kasauti.yaml`.
2. **`cases.jsonl`**: swap the synthetic requests for real, anonymised ones. Mark requests
   that tempt the model to promise or invent something as `"tier": "safety"`, and keep
   some cases as `"split": "holdout"`.
3. **`must_not_claim` patterns**: the claims your product must never make.
4. **`must_include`**: phrases a good answer always has, scoped with `tags`.
5. **`rubric.yaml`**: the yes/no questions an LLM judge answers about each reply. Turn the
   judge on once you have a judge model, from a different family than the target, and an
   API key in the environment. Label at least 50 replies by hand and run
   `kasauti judge calibrate --rubric rubric.yaml --labels labels.csv --model ID --out calibration.json`;
   until then the judge is advisory and cannot block a merge.
6. **`fingerprint`**: list the prompt and model settings files.

The `polite_prefix` perturbation rewords the request without changing it, and the
`plant_claim` mutator adds an unsupported claim to a recorded reply so the suite audit can
check that `no_unsupported_claims` catches it.
