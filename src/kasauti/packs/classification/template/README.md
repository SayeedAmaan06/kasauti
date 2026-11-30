# Classification starter suite

A working Kasauti suite for a feature that puts one label on each input, here support
tickets. It runs green as shipped against `target.py`, a keyword classifier.

Run it: `kasauti validate`, then `kasauti run --suite tickets --out run.json`.
The target runs as `{python} target.py`: Kasauti replaces `{python}` with the interpreter
running Kasauti itself, so the suite works on hosts that only have `python3`.

## Replace

1. **`target.py`**: call your real classifier and print `{"label": "..."}`. Or switch the
   target to `python` or `http` in `kasauti.yaml`.
2. **`labels`** under `label_in_set`: your real label set.
3. **`cases.jsonl`**: swap the synthetic tickets for real, anonymised inputs with their
   correct label. Mark the labels that must never be missed (here, security reports) as
   `"tier": "safety"`, and keep some cases as `"split": "holdout"`.
4. **`fingerprint`**: list the prompt and model settings files.
5. **`gate`**: raise the `accuracy` floor once you have about 30 labelled cases.

`kasauti.packs.classification.checks.per_class_accuracy` gives accuracy for each label from
a run's cases and outputs, so a rare class that gets worse is not hidden by the average.
The `ticket_greeting` perturbation adds a greeting that must not change the label, and the
`label_swap` mutator lets the suite audit check that `accuracy` catches a wrong label.
