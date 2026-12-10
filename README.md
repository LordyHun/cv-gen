# CV Generator

Generate a polished PDF CV from a Markdown file using Python.

## Install

Python 3.14 or newer is required. Install the project and its dependencies in a virtual environment:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

WeasyPrint may need system libraries on some operating systems. See the [WeasyPrint installation guide](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html#installation) if installation reports missing dependencies.

## Use

```sh
cv-generator path/to/cv.md
```

This writes `path/to/cv.pdf`. Choose another destination with `--output`, and provide a custom stylesheet with `--css`:

```sh
cv-generator path/to/cv.md --output build/resume.pdf --css my-style.css
```

The stylesheet is applied on top of the bundled print styles, so it can override colors, fonts, spacing, and layout. Relative file references in the Markdown and CSS are resolved from their respective input files.

An example CV and matching stylesheet based on the sample layout are in `examples/`:

```sh
cv-generator examples/sample_cv.md --css examples/sample_cv.css --output build/sample-cv.pdf
```

## How it works

```mermaid
flowchart TD
    A["CLI arguments<br/>Markdown path, optional CSS and output"]
    B["Read Markdown"]
    C["Python-Markdown converts it to HTML<br/>Page-break comments become marker elements"]
    D{"Custom CSS supplied?"}
    E["Read and validate custom CSS"]
    F["Apply bundled CSS<br/>and custom CSS if supplied"]
    G["WeasyPrint lays out the HTML into pages"]
    H["Check page-break marker positions and collect warnings"]
    I["Write PDF to the output path"]
    J{"Any page-break warnings?"}
    K["Print layout warnings"]
    L["Print generated output path"]

    A --> B --> C --> G
    A --> D
    D -->|Yes| E --> F
    D -->|No| F
    F --> G --> H --> I --> J
    J -->|Yes| K --> L
    J -->|No| L
```

## Use as a library

Programs that keep CV records elsewhere, such as in a database, can validate and render them without files:

```python
from cv_generator.cli import BUNDLED_STYLESHEETS, render_role_pdf
from cv_generator.profiles import role_profile_from_data

profile = role_profile_from_data(role, main, jobs, BUNDLED_STYLESHEETS["portfolio-green"])
pdf_bytes, warnings = render_role_pdf(profile, compact=True)
```

`role` and `main` have the shapes of a role file and `main.json`, and `jobs` maps each job ID to the contents of its job file. The role's `main`, `jobs_directory` and `stylesheet` paths are ignored. Invalid records raise `ProfileError` with the same messages as the files would. `render_role_pdf` loads no images or other resources named in the text, local or remote, so profile text can't make it read files or fetch URLs.

## Security

Only render Markdown, role-profile and content JSON, and CSS that you trust. Text from profile JSON is converted to Markdown, where embedded HTML and CSS resources can cause WeasyPrint to read local files or fetch network URLs while generating the PDF. This CLI is intended for trusted input and is not hardened for untrusted documents. See the [WeasyPrint security guidance](https://doc.courtbouillon.org/weasyprint/latest/first_steps.html#security).

## Development checks

Install the development tools with:

```sh
python -m pip install -e '.[dev]'
```

Format the Python code with Black and run the Ruff linter and mypy type checker:

```sh
black cv_generator tests
ruff check cv_generator tests
mypy
```

Run the automated PDF and CLI checks with coverage reporting:

```sh
coverage run -m unittest discover -s tests -v
coverage report -m
```

## Markdown

Use regular Markdown. Headings become section headings; paragraphs, lists, emphasis, and links are preserved. No fixed section names or CV-specific schema are required. For example:

```markdown
# Alex Example

alex@example.com · Budapest

## Experience

### Software Engineer — Example Co.

2022–Present

- Built [the product](https://example.com) used by thousands of people.
- Improved service reliability.
```

Insert a page break on its own line with `<!-- pagebreak -->`:

```markdown
## Professional Experience

...

<!-- pagebreak -->

## Education

...
```

By default, a page-break marker only requires the following content to begin at a page boundary. To also require a specific page and warn if preceding content overflows, add the expected page number to the marker:

```markdown
<!-- pagebreak expected-page=2 -->
```

The generator checks that the marker begins at the expected page and at a page boundary. It warns if the expected page is missed or if CSS prevents the break.

## Modular role profiles

For CVs tailored to different roles, keep the candidate's details in one `main.json` file and each job in its own JSON file. Job records hold the title, company, duration, technologies, achievement highlights, and tagged experience bullets. Each highlight has a `subtitle` and `text`; the first-page Highlights section displays both. Keep highlights focused on distinct outcomes rather than repeating the detailed bullets. A role profile selects and orders relevant highlights and bullets for each page. Only selected content appears. To show a job highlight as an experience bullet instead, set `highlight_bullet_positions` in that role's job selection; map each highlight ID to its one-based bullet position. A highlight that the first page already shows is left out of the bullets, and the other bullets keep the order these positions give them.

The tracked example uses fictional content:

```sh
cv-generator --profile examples/role_profile/roles/general.json --output build/backend-cv.pdf
```

The profile path is used for the default output filename when `--output` is omitted. The role profile resolves `main.json`, the jobs directory, and the stylesheet relative to itself. Links in text fields use Markdown link syntax, such as `[LinkedIn](https://example.com)`. The profile stylesheet is used unless `--css` is supplied. The first-page portfolio is separated from experience with a page break; later experience sections and complete job entries flow naturally across pages. The renderer warns if the portfolio overflows into page two.

To render with the green portfolio palette, pass the bundled stylesheet:

```sh
cv-generator --profile examples/role_profile/roles/general.json \
  --css cv_generator/styles/portfolio-green.css \
  --output build/backend-cv-green.pdf
```

This keeps the profile content and page selections the same while using the green accent and pale green skills table.

These optional fields add context:

- `availability`, inside `candidate` in `main.json`, appears as a paragraph after the summary.
- `note` in a job file appears after the job's dates.

For a shorter profile-based CV, add `--compact`. This replaces the detailed Earlier Experience entries with the
candidate's `compact_earlier_experience` summary from `main.json`, and tightens the Professional Experience layout
so the summary follows that section on the same page. The default output name receives a `-compact` suffix; an
explicit `--output` path is still respected. The option requires a role profile with a section titled
`Earlier Experience` after another experience section.

```sh
cv-generator --profile examples/role_profile/roles/general.json --compact \
  --output build/backend-cv-compact.pdf
```

The `pages` list contains stable job and bullet IDs in display order. Candidate records can keep profile-specific summaries and skills, while each job has one canonical set of details and bullet wording. A future JD matcher can score those tagged records and create the same resolved role selection; the current workflow uses explicit, manually curated JSON profiles.

Your own reusable source can follow the same shape:

```text
cv-source/
├── main.json
├── jobs/
│   ├── company-a.json
│   └── company-b.json
├── roles/
│   ├── backend.json
│   └── ai-platform.json
```

`main.json` holds identity and contact fields, summary and skills variants, general highlights, and education. Each file in `jobs/` holds one job's shared metadata, achievement highlights, and canonical experience bullets; its filename supplies the job ID used by role profiles. Highlight records use separate subtitle and text fields. Role profiles select and order content IDs for a target role, including the achievements shown in the first-page portfolio.

The default stylesheet is `cv_generator/styles/default.css` in the installed package. Copy it to customize the full layout, or pass a small CSS file to override selected rules.

## Attribution and disclaimer

The code in this repository was generated by OpenAI Codex.

I have - to a degree - verified the source code for correctness, but was mostly concentrated on getting the output of the script being aligned with how I imagined it, rather than putting in any effort to provide an "optimal" solution.
