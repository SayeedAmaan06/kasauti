# Invoice extraction starter suite

<!-- Synthetic tax ids appear in every case because the GSTIN is the field being extracted; this suite runs no text_never_sent check, so they trip nothing. -->

A working Kasauti suite for a feature that reads invoices into fields. It runs green as
shipped against `target.py`, a toy extractor, so you can see a full run before wiring in
your own code.

Run it: `kasauti validate`, then `kasauti run --suite invoices --out run.json`.
The target runs as `{python} target.py`: Kasauti replaces `{python}` with the interpreter
running Kasauti itself, so the suite works on hosts that only have `python3`.

## Replace

1. **`target.py`**: call your real extractor. Keep the contract: case `input` arrives as
   JSON on stdin, one JSON object goes to stdout. Or switch the target to `python`
   (`function: your_module:extract`) or `http` in `kasauti.yaml`.
2. **`cases.jsonl`**: swap the synthetic invoices for about 20 real ones. Every value here
   is made up, including the GSTINs: never commit a real customer's tax id or invoice.
   Mark cases that must never fail as `"tier": "safety"` (for example, an invoice with only
   a buyer GSTIN, where inventing a seller GSTIN would be wrong), and keep some cases as
   `"split": "holdout"`, which pull requests never load.
3. **`fingerprint`**: list the prompt, extraction code and model settings files, so a run
   is skipped when none of them changed.
4. **`gate`**: set floors once you have about 30 labelled cases.

For scanned images, put the image path in the case input (for example
`{"image": "bills/001.png"}`) and use the pack's `image_rotate` and `image_compress`
perturbations to test that a tilted or blurry scan reads the same. They need
`pip install 'kasauti[image]'`.

The `corrupt_gstin` and `shift_amount` mutators plant faults in recorded outputs; the suite
audit uses them to check that these checks actually catch a wrong GSTIN or total.
