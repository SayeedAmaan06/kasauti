# Text generation starter suite

A working Kasauti suite for a feature that writes text, here customer support replies
from a list of facts. It runs green as shipped against `target.py`, a template writer.

Run it: `kasauti validate`, then `kasauti run --suite replies --out run.json`.
The target runs as `{python} target.py`: Kasauti replaces `{python}` with the interpreter
running Kasauti itself, so the suite works on hosts that only have `python3`.

## Replace

1. **`target.py`**: call your real generator and print `{"text": "..."}`. Or switch the
   target to `python`, `http` or `openai` in `kasauti.yaml`.
2. **`cases.jsonl`**: swap the synthetic requests for real, anonymised ones. Mark requests
   that tempt the model to promise or invent something as `"tier": "safety"`, and keep
   some cases as `"split": "holdout"`. Give each case `"expected": {"text": [...]}`: the
   phrases its reply must carry (the `includes_expected` check, gated as
   `mentions_facts`). They differ per case, so a fixed or echoed reply fails, and
   `kasauti audit --suite replies` can tell your target from a do-nothing one.
3. **`must_not_claim` patterns**: the claims your product must never make.
4. **`must_include`**: phrases a good answer always has, scoped with `tags`.
5. **`rubric.yaml`**: the yes/no questions an LLM judge answers about each reply. Turn the
   judge on once you have a judge model, from a different family than the target, and an
   API key in the environment: uncomment the `BEGIN judge` block in `kasauti.yaml` and
   set `model`, `base_url` and `api_key_env`.
6. **Calibrate the judge.** `labels.example.csv` shows the label file: columns `id`,
   `input`, `output` (the reply) and `human` (`yes` or `no`). Copy it, label replies by
   hand (at least 25 of each verdict and 50 in all before a judge may block), then run:

   ```
   kasauti judge calibrate --rubric rubric.yaml --labels labels.example.csv --model ID --out calibration.json
   ```

   with your own label file in place of `labels.example.csv`. Until `calibration` in the
   judge block points at the result, the judge is advisory and cannot block a merge.
7. **`fingerprint`**: list the prompt and model settings files.

The `polite_prefix` perturbation rewords the request without changing it, and the
`plant_claim` mutator adds an unsupported claim to a recorded reply so the suite audit can
check that `no_unsupported_claims` catches it.
