## paperwork-agent (Step 1 scaffold)

Vision: a personal "bureaucracy agent" that ingests PDFs, makes them searchable, extracts trustworthy facts with provenance, and aggregates them into profiles (one per folder/category) plus a separate identity profile. Local-first, provenance-first, deterministic. Folders under `data/` define categories. Originals are never moved or modified.

### Principles
- Folders = categories (one profile per top-level folder under `data/`)
- Identity profile is separate and later merges key fields across categories
- Provenance-first, deterministic, local-first
- No auto-sorting/moving of files inside `data/`
- Evolve in small steps (this is Step 1 scaffold only)

### What this step does
Provides a minimal CLI and stubs. Running `paperwork update` will:
- Iterate PDFs under `data/**`
- Detect new/changed files against a tiny local index (simple stub)
- Call a pluggable OCR step (stub) to write a searchable copy into `derived/`
- Run text extraction (stub) and write placeholder outputs under `derived/`
- Create placeholder per-document summaries and per-folder profiles, plus an empty identity profile shell
- Append a JSON event per processed file into `derived/events.jsonl`

No real OCR, extraction, or summarization logic yet. Originals are untouched.

### Requirements
- Python 3.9+

### Install (local editable)
No external dependencies. You can run the CLI script directly.

### Install the CLI
From the repo root, install in editable mode so the `paperwork` command is on your `PATH`:
```bash
pip install -e .
```

### How to run
After installation you can invoke the tool directly:
```bash
paperwork update
```
The legacy launcher `./bin/paperwork` still works if you prefer to run without installation.

Re-run all documents (ignoring change detection) with:
```bash
paperwork update --all
```
You can also set the environment variable `PAPERWORK_FORCE_ALL=1` to make the flag the default.

### Config
`config.json` at the repo root:
```json
{
  "data_dir": "data",
  "derived_dir": "derived",
  "ocr_provider": "stub",
  "text_provider": "stub"
}
```

### Exclusion management CLI
Dynamic exclusion rules live in `config/exclusions.yaml`. Manage them via:
- `paperwork exclude suggest "..."` – converse in natural language, preview the impact, then append approved rules.
- `paperwork exclude apply --from-file rules.yaml` – validate, simulate, and append rules from disk (use `--force` to override guardrails).
- `paperwork exclude list` – inspect active rules.
- `paperwork exclude test <path>` – show which rule would exclude a path.

Suggested rules log an `exclusions_applied` event and stay out of the runtime hot path; the update pipeline remains deterministic. Each proposal now reports per-rule match checks (glob/regex hits, sample matches) before you approve.

### Sensitive data “safe”
The `paperwork safe` commands manage your personal sensitive facts:
- `paperwork safe add` – interactive wizard (or use flags like `--key`, `--value`, `--source doc.pdf:1`).
- `paperwork safe list` – view current and archived facts.
- `paperwork safe update` – adjust metadata (rename keys, close validity windows, attach sources, or append a new canonical value).
- `paperwork safe remove` – delete current or all versions of a fact (interactive if no key is supplied).
- `paperwork safe scan <path>` – run the redactor over a text file to see which masks would be applied.

Facts are stored in `derived/sensitive/safe.json`. The redactor loads this file plus optional `config/suppressors.yaml` to replace sensitive values with placeholders before any LLM call. Use `paperwork update --privacy off` to bypass redaction (defaults to on).

### What gets produced under `derived/`
- `derived/index.json`: tiny index for change detection (path, size, mtime)
- `derived/events.jsonl`: one JSON event per processed file
- `derived/ocr/<relative>.pdf`: stub "searchable" copy per original PDF
- `derived/text/<relative>.txt`: stub extracted text
- `derived/summaries/<relative>.json`: placeholder per-document summary
- `derived/profiles/<category>.json`: per-folder profile placeholders
- `derived/profiles/identity.json`: empty identity profile shell

### Out of scope (for this step)
- Real OCR wiring, real extraction, real summarization, approval flows, Q&A, form-fill, background daemons, cloud connectors

### Development notes
- The CLI and modules are intentionally simple and boring; no hidden state outside the repo
- Paths are human-readable; nothing inside `data/` is touched

### Optional real providers (install locally)
- OCR: ocrmypdf
  - Install on macOS (Homebrew):
    ```bash
    brew install ocrmypdf
    ```
  - Then set in `config.json`: `"ocr_provider": "ocrmypdf"`

- Text extraction: pdftotext (Poppler)
  - Install on macOS (Homebrew):
    ```bash
    brew install poppler
    ```
  - Then set in `config.json`: `"text_provider": "pdftotext"`

If tools are missing, the system falls back to stubs and logs outputs as before.

### Summaries (LLM-based)
- Add your OpenAI API key in environment (e.g., `.env` loaded by your shell):
  ```bash
  export OPENAI_API_KEY=... # ensure available in the shell running the CLI
  export OPENAI_MODEL=gpt-4o-mini
  ```
- The CLI also auto-loads a `.env` in the repo root with simple KEY=VALUE lines (no quotes). Existing env vars take precedence.
- The update pipeline sends full OCR text to the model to generate `summary.context` (notes + dynamic facts).
- Strict envelope is validated; provenance fields are required in dynamic facts.
- Prompt lives at `prompts/summaries_prompt.txt`.
