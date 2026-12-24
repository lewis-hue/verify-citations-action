# Verify Citations Action

A zero-dependency GitHub Action that scans `.bib` and `.md` files in LaTeX papers, dissertations, and academic repositories on every pull request, flagging unresolved (hallucinated or mistyped) DOIs and retracted publications against **Crossref** and **OpenAlex**.

Need a browser-based check without setting up CI? Use the free web tool at **[THE EYE Citation Verifier](https://app.anagumai.com/free-tools/citation-verifier)**. For full literature reviews with clickable page-level PDF citation receipts across up to 500-page document vaults, see **[THE EYE by Anagum AI](https://app.anagumai.com)**.

## What It Checks

- Extracts DOIs from BibTeX (`doi = {...}`), Markdown links (`https://doi.org/...`), and inline `doi:` references across `.bib` and `.md` files.
- Queries both the **Crossref** REST API and the **OpenAlex** REST API to verify that each DOI resolves to a real scholarly record.
- Detects retraction flags reported in Crossref (`update-to` / `is-retracted-by`) and OpenAlex (`is_retracted`).
- Emits inline pull-request annotations (`::error` / `::warning`) pointing to the exact file and line number, plus a Markdown table in the GitHub Actions Job Summary.
- Exits with status `1` when unresolved or retracted DOIs are found (configurable via inputs).

## Quick Start

Add `.github/workflows/verify-citations.yml` to your LaTeX, BibTeX, Quarto, or Markdown manuscript repository:

```yaml
name: Verify Citations

on:
  pull_request:
    paths:
      - "**/*.bib"
      - "**/*.md"
  push:
    branches: [main]

jobs:
  verify-citations:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Verify DOIs against Crossref and OpenAlex
        uses: lewis-hue/verify-citations-action@main
        with:
          paths: "references.bib manuscript/"
          mailto: "researcher@university.edu"
```

## Inputs

| Input | Default | Description |
| --- | --- | --- |
| `paths` | `.` | Space-separated files or directories to scan. |
| `extensions` | `.bib,.md` | Comma-separated file extensions to include. |
| `mailto` | `""` | Optional email passed in the `User-Agent` header for Crossref and OpenAlex polite pools. |
| `fail-on-retracted` | `true` | Fail the check when a DOI resolves to a retracted paper. |
| `fail-on-unverified` | `true` | Fail the check when a DOI cannot be found in Crossref or OpenAlex. |
| `delay` | `0.15` | Delay in seconds between unique DOI API lookups. |
| `report-json` | `""` | Optional file path to save a JSON verification report artifact. |

## Outputs

| Output | Description |
| --- | --- |
| `total-dois` | Total unique DOIs checked. |
| `verified-dois` | Unique DOIs verified in Crossref or OpenAlex without retraction flags. |
| `unverified-dois` | Unique DOIs that failed resolution. |
| `retracted-dois` | Unique DOIs flagged as retracted. |

## Running Locally

Because `verify_bib.py` uses only the Python 3.9+ standard library, you can also run it directly from your terminal before pushing a thesis or paper revision:

```bash
python verify_bib.py --paths "references.bib notes/" --mailto you@university.edu --report-json citation-report.json
```

## Web Verifier & Full Research Workspace

- **Instant web check (free):** Paste a bibliography or DOI list into the [Citation Verifier](https://app.anagumai.com/free-tools/citation-verifier) for one-click Crossref and OpenAlex verification.
- **Page-level PDF verification:** Verify claims directly against source PDF passages and build structured evidence matrices in [THE EYE](https://app.anagumai.com).

## License

[MIT](./LICENSE)
