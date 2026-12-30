# redact-my-pdf

Local Python 3.11+ prototype for selectable-text PDFs. Keep rules and all PDFs private. The preview retains sensitive data. Review every page before sharing anything.

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m unittest
cp example.toml personal.toml
# Edit personal.toml before continuing
python veil.py preview input.pdf review.pdf --rules personal.toml
python veil.py apply input.pdf result.pdf --rules personal.toml
```

Use the same original and unchanged rules for both commands. Apply recomputes regions and ignores edits made in the preview. Use a new output path each time. Add --terms extra.txt to both commands for one phrase per line. Blank lines and lines starting with # are ignored.

Repeat [[person]] for each person. Use explicit full aliases for nicknames or acronyms. Initials enable first initial plus surname. Standalone adds isolated first and last names and may remove common words. Matching ignores case and normalizes spacing within each line. Addresses expand common US street suffixes. Numeric identifiers tolerate separators. Automatic patterns include US tax ID formats, masked IDs, phone, email, labeled bank numbers and DOB. Review ambiguous numbers and adjacent fields.

Apply flattens widgets, removes matched regions and copies pages into a fresh document without links, annotations or widgets. It reruns the same detectors and compares extracted dollar-prefixed amounts by page before writing. This cannot establish complete removal. No OCR, independent verification, exhaustive metadata scrub or guarantee of financial fidelity. Image-only and blank pages stop processing. Mixed images, outlines, split lines and unusual layouts can conceal missed text. Check rendered output and extracted text independently. Tests use synthetic documents only.
