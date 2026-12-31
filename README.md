# redact-my-pdf

Find and remove sensitive information from native and scanned PDFs. Processing runs locally. Built-in rules cover common US tax and contact details. Add personal rules for names, addresses, and identifiers.

> [!WARNING]
> **Keep previews private. Blackout previews retain original data.** Keep it private along with the source PDF and your rules. Review every page of the final PDF before sharing.

## Quick start

Use [uv](https://docs.astral.sh/uv/getting-started/installation/) and Python 3.11 or newer. Run these commands from the repository root. `uv run` installs the locked dependencies automatically. Check the CLI with `uv run redact --help`.

For scans, install Tesseract with English language data once. On macOS run `brew install tesseract`. On Ubuntu run `sudo apt install tesseract-ocr tesseract-ocr-eng`. If discovery fails, set `TESSDATA_PREFIX` to the directory containing `eng.traineddata`. Native text pages do not require Tesseract.

### 1. Prepare your rules

```sh
cp example.toml personal.toml
```

Replace the sample values in `personal.toml` with your own. To use only the built-in detectors, skip this step and omit `--rules personal.toml` from both commands.

### 2. Preview the matches

```sh
uv run redact blackout --preview input.pdf --rules personal.toml
```

Open `output/preview/input.pdf` and check the outlined regions for missed names, exposed digits, and amounts marked by mistake. If you change the rules, generate another preview. Use `--overwrite` to refresh an existing preview.

### 3. Apply the redactions

```sh
uv run redact blackout input.pdf --rules personal.toml
```

Use the **original PDF** and the same rules you reviewed. Each command recalculates matches and ignores edits to the preview. Check both the rendered pages and the text you can extract from `output/input.pdf`.

### Replace personal details with selectable labels

```sh
uv run redact pseudonymize input.pdf --rules personal.toml --preview
uv run redact pseudonymize input.pdf --rules personal.toml
```

Set a unique `pseudonym` on every person. Choose short, unrelated names starting with a letter. Keep the same file across runs. Preview draws red outlines around the proposed replacements. The final PDF omits those outlines.

| Match | Example replacement |
| --- | --- |
| Full name, alias or initial plus surname | `Alpha-FullName` |
| Individual name fields | `Alpha-First`, `Alpha-Middle`, `Alpha-Last` |
| Configured birth date or SSN | `Alpha-DOB`, `Alpha-SSN` |
| Surname matching multiple people | `Shared-Last` |

Shared labels indicate ambiguity and do not identify a unique household. Use the following optional section for exact phrases, including shared accounts or addresses.

```toml
[[replacement]]
label = "Home"
values = ["123 Maple St", "123 Maple Street"]
```

Unmapped matches remain blacked out. Labels that cannot fit are blacked out with a warning. Check the preview for missed matches and verify the text in your downstream reader. Inserted text can appear later in extraction order than its visual position. Consistent tokens allow linking across documents. Treat pseudonymized files as sensitive.

**CLI migration** — Replace the old `preview` command with `blackout --preview` and `apply` with `blackout`.

### Output options

| Mode | Default for `docs/input.pdf` |
| --- | --- |
| `blackout --preview` | `./output/preview/input.pdf` (sensitive) |
| `blackout` | `./output/input.pdf` |
| `pseudonymize --preview` | `./output/preview/pseudonymize/input.pdf` |
| `pseudonymize` | `./output/pseudonymize/input.pdf` |

Paths are relative to your working directory. Missing directories are created automatically. Use `-o` or `--output` to choose a path. The original positional output argument still works. Existing files require `--overwrite`, and the source is protected.

```sh
uv run redact blackout input.pdf -o clean.pdf --rules personal.toml --overwrite
```

### Preview a folder

```sh
for file in ./input/*.pdf; do
  uv run redact blackout --preview "$file" --rules personal.toml --overwrite
done
```

After reviewing the previews, remove `--preview` to redact the originals into `output/`. Each file is scanned independently.

## How the PDF is rebuilt

The CLI classifies each page separately. It runs OCR before looking for matches across the document, so a phone number on a scan can help identify the same number on a native page.

```mermaid
flowchart TD
    A[Flatten form fields] --> B{Page has text and low image coverage?}
    B -->|Yes| C[Keep native text and layout]
    B -->|No| D[Render RGB pixels at 300 dpi]
    D --> E{Entirely white?}
    E -->|Yes| F[Create empty page]
    E -->|No| G[Local English OCR on rendered pixels]
    G -->|No usable text| H[Stop without writing output]
    G -->|Text found| I[Collect rules and find matches]
    C --> I
    I --> J{Page type}
    J -->|Native| K[Apply PDF redactions]
    J -->|Scan| L[Erase matched pixels with white]
    L --> M{Does another OCR pass find more matches?}
    M -->|First retry| L
    M -->|Still present after retry| H
    M -->|No| T[Remove matched OCR text and discard the first raster]
    T --> U[Embed only the erased raster]
    U --> N[Draw black boxes]
    N --> O[Add selectable labels in pseudonymize mode]
    K --> O
    O --> P[Assemble new PDF in page order]
    F --> P
    P --> V{Erased scan pixels verified?}
    V -->|No| H
    V -->|Yes or native| Q{Remaining matches, missing labels or changed dollar amounts?}
    Q -->|Yes| H
    Q -->|No| R[Write verified output]
```

**Why run OCR again?** Removing text can change how Tesseract reads unrelated fields. The first local OCR pass provides searchable text. Later passes look for missed sensitive fields without replacing untouched text. If another match appears, the tool erases it and checks once more. Persistent matches or erasing nonwhite pixels inside a detected dollar amount block output.

The tool strips the matched text and removes the entire first raster before embedding the cleaned pixels. Removing a visible black box exposes white pixels. A scan with no initial matches keeps the first rebuilt page. Blackout previews contain sensitive content and show only first-pass matches. Review the final output for additional redactions.

**When OCR runs.** Pages without text and pages with summed image coverage of at least 60% are rendered locally. Existing hidden OCR text on these pages is discarded. Smaller embedded images may escape detection. The tool warns about them. If the first OCR pass cannot read a nonblank page, processing stops.

**Review every scanned page.** OCR can misread names, numbers, handwriting and signatures. For known nine-digit IDs the scanner also checks a single O/0 or I/l/|/1 confusion in a word. The output checks reuse the same rules and cannot prove that OCR recognized everything. Check amounts against the original scan, especially when using extracted text for analysis.

## Customize matching

Use a TOML file for reusable rules and a text file for one-off phrases. You can combine them.

### Personal rules

Keep the document-wide lists above the first `[[person]]` section. Repeat that section for each person.

```toml
phrases = ["Private Client Services"]

addresses = ["123 Maple Street", "Apt. 123", "Springfield", "62701", "IL 62701"]

identifiers = ["001234567890", "AB-123456"]
phones = ["415-555-0123"]

[[person]]
pseudonym = "Alpha"
ssn = "123-45-6789"
first = "Samantha"
middle = "Jane"
last = "Mercer"
dob = "1985-03-07"
aliases = ["Sam Mercer", "SJM"]
initials = true
split_fields = true
standalone = false
```

| Rule | What it matches |
| --- | --- |
| `phrases` | Phrases with case and spacing variations on one line |
| `addresses` | `123 Some Ave` matches `123 Some Avenue` and `123 Some` before a comma or line end. `Apt. 123` matches `Apt 123` |
| `phones` | Explicit US numbers, including digits-only and toll-free numbers |
| `dob` | Optional YYYY-MM-DD date per person, also matched in numeric US formats with or without labels |
| `split_fields` | Enabled by default. Matches the first or last name alone on a PDF text line, including separate fields |
| `identifiers` | Full account numbers and other IDs, including letters and leading zeros. Spaces, periods and hyphens are optional |
| `first`, `middle`, `last` | Variants such as `Samantha Mercer`, `Samantha J. Mercer`, and `Mercer, Samantha` |
| `aliases` | Additional spellings, nicknames, or acronyms you list explicitly |
| `initials` | Enables `S. Mercer` and `S Mercer` by default |
| `standalone` | Set to `true` to match first or last names alone. Leave off for common words like `May` |

### Matching tips

- **Recipient’s TIN** — When the heading is readable, the scanner covers the area below it or a detected inline value, even if OCR garbles the mask. Look for `Recipient TIN field` in the log and check the entire box in the preview. Unrecognized digits stay blacked out. Unreadable headings and unusual layouts can still be missed.
- **Masked SSNs** — Keep the full SSN under each person. A five-character mask followed by four digits, or a suffix with an explicit SSN label, can map to `Alpha-SSN`. Shared suffixes get `Shared-SSN`. Unknown masks are blacked out. Never add the bare last four as an identifier.
- **Address ownership** — Top-level `addresses` produce `Address`. Put an `addresses` list inside a person section for `Alpha-Address`. The same match for multiple people produces `Shared-Address`. Each component is matched separately. Very narrow fields may still be blacked out.

- **IRS Form 8879** — The scanner uses printed labels to cover signature lines and PIN boxes, including signatures in fonts that do not decode as names. It also covers the ERO signature and EFIN/PIN on recognized layouts. Pseudonymization uses role labels such as `Taxpayer-Signature` and `Spouse-PIN` when text is detected. Empty or unreadable fields may be blacked out. Check the preview for every signature, PIN and adjacent date, especially on vendor-specific layouts. Missing or unreadable form headings can prevent detection entirely.

- **Split SSNs on Form 1040** — Enter the complete number as a quoted `ssn` under each `[[person]]`, including any leading zeros. The scanner checks adjacent 3–2–4 groups on the same row against known numbers, even when the field label is unreadable. It also checks nine-digit `identifiers`. Unknown split numbers require a nearby readable SSN or Social Security number label and are blacked out. Never list the three fragments separately. Inspect both taxpayer and spouse fields in the preview.

- **Phones** — A formatted US number anywhere in the PDF also matches its digits-only version on every page. Unrecognized ten-digit strings stay visible. US toll-free numbers such as `1-800-829-4477` are excluded unless explicitly requested.
- **Addresses** — Enter street, city and ZIP separately for split fields. Include `"IL 62701"` to cover the state beside the ZIP. Adding `"IL"` alone will also match unrelated state references. Check the preview for isolated state fields.
- **Dates** — Automatic detection looks for a numeric US date on the same line as DOB, date of birth or birth date. Use `dob` under `[[person]]` for unlabeled dates. This matches every occurrence of that date.
- **Existing configurations** — Legacy `birth_dates` and `account_numbers` lists still work. Add new lists above the first `[[person]]`. Set `split_fields = false` inside a person section to disable isolated-name matching.

### One-off phrases

Append `--terms extra.txt` to **both** commands. Put one phrase per line in `extra.txt`. Blank lines and lines beginning with `#` are ignored.

```text
# Only for this document
North Harbor Trust
Client reference AZ-204
```

## What to verify

Before writing a final PDF, the CLI reopens the serialized output and scans the extracted text again. On rebuilt scans with matches it also extracts the underlying image without overlays and checks that every padded redaction region contains only white pixels. A failed check blocks output. This checks detected regions, not every possible leak. It cannot certify that OCR found all PII or that every native PDF object is free of sensitive data. Blackout previews retain original information.


- **Automatic matches.** Check US tax IDs, masked numbers, phone numbers, email addresses, and labeled bank details and birth dates. Other numbers can resemble IDs.
- **Financial values.** The tool stops if counts of extracted dollar amounts change on a page. Some tax forms decode ordinary text as `$14` in unusually tall boxes. Horizontal matches over three times as tall as they are wide are excluded from this check only. Review unusually compressed figures, unlabeled amounts and table alignment yourself.
- **Images and layout.** See [how scanned pages are handled](#how-the-pdf-is-rebuilt). Images on mixed pages, outlined lettering, and text split across lines can escape detection.
- **Hidden data.** The tool flattens form fields and copies pages into a new PDF without links, annotations, or widgets. It reuses the original detectors and cannot guarantee complete metadata or sensitive data removal.

## Run the tests

The regression tests generate synthetic PDFs locally.

```sh
uv run --locked python -m unittest -v
```

### Add a regression case

[regression_cases.toml](regression_cases.toml) records matching exceptions as executable examples. For each bug, add a named case with **synthetic values only**. Each string in `pages` represents one PDF page. The corresponding string in `expected` lists all words that should remain after redaction. Include a nearby value that must survive. The test compares extracted words in order, ignoring whitespace.

```toml
[[case]]
name = "Accounts | keep a similar reference"
rules = {identifiers = ["0000123456"]}
pages = ["0000123456\n0000123457"]
expected = ["0000123457"]
```

Run the test command above before and after the fix. Use [test_veil.py](test_veil.py) for positioned digits, interactive widgets, metadata and CLI behavior. Never commit a real return or personal rules.
