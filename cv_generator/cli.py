"""Command-line interface for generating PDF CVs."""

from __future__ import annotations

import argparse
import logging
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

import markdown
import tinycss2
from markdown.extensions import Extension
from markdown.preprocessors import Preprocessor
from weasyprint import CSS, HTML
from weasyprint import urls as weasyprint_urls
from weasyprint.document import Document

from cv_generator.profiles import ProfileError, RoleProfile, assemble_profile_markdown, load_role_profile

STYLES_DIR = Path(__file__).parent / "styles"
DEFAULT_CSS = STYLES_DIR / "default.css"
BUNDLED_STYLESHEETS = {path.stem: path for path in sorted(STYLES_DIR.glob("*.css")) if path != DEFAULT_CSS}


class InputError(Exception):
    """An input file could not be read or parsed."""


PAGEBREAK_PATTERN = re.compile(r"\s*<!--\s*pagebreak(?:\s+expected-page=([1-9]\d*))?\s*-->\s*", re.IGNORECASE)
PAGE_ORIGIN_ID = "cv-page-origin"


class PageBreakPreprocessor(Preprocessor):
    def __init__(self, md: markdown.Markdown, extension: "PageBreakExtension") -> None:
        """Keep the extension that collects page-break marker IDs."""
        super().__init__(md)
        self.extension = extension

    def run(self, lines: list[str]) -> list[str]:
        """Replace standalone page-break comments with marker elements."""
        output = []
        for line in lines:
            match = PAGEBREAK_PATTERN.fullmatch(line)
            if match is not None:
                marker_id = f"cv-page-break-{len(self.extension.marker_ids) + 1}"
                self.extension.marker_ids.append(marker_id)
                self.extension.expected_pages.append(int(match.group(1)) if match.group(1) else None)
                output.append(f'<div class="cv-page-break" id="{marker_id}"></div>')
            else:
                output.append(line)
        return output


class PageBreakExtension(Extension):
    def __init__(self) -> None:
        """Initialize storage for page-break marker IDs."""
        super().__init__()
        self.marker_ids: list[str] = []
        self.expected_pages: list[int | None] = []

    def extendMarkdown(self, md: markdown.Markdown) -> None:
        """Register the page-break preprocessor with Markdown."""
        md.preprocessors.register(PageBreakPreprocessor(md, self), "cv_pagebreak", 35)


def _page_break_warnings(document, marker_ids: list[str], expected_pages: list[int | None]) -> list[str]:
    """Report markers that missed their expected page or page boundary."""
    warnings = []
    for index, marker_id in enumerate(marker_ids, start=1):
        found = False
        for page_number, page in enumerate(document.pages, start=1):
            if marker_id not in page.anchors:
                continue
            found = True
            origin = page.anchors.get(PAGE_ORIGIN_ID)
            marker = page.anchors[marker_id]
            at_page_boundary = origin is not None and abs(marker[1] - origin[1]) <= 1
            expected_page = expected_pages[index - 1]
            if expected_page is not None and page_number > expected_page:
                warnings.append(
                    f"Page break {index} was expected at the start of page {expected_page} "
                    f"but rendered on page {page_number}"
                    f"{', partway down the page' if origin is not None and not at_page_boundary else ''}. "
                    "Content before the break overflowed the expected page."
                )
            elif expected_page is not None and page_number < expected_page:
                warnings.append(
                    f"Page break {index} was expected at the start of page {expected_page} "
                    f"but rendered on page {page_number}"
                    f"{', partway down the page' if origin is not None and not at_page_boundary else ''}. "
                    "Check the page-break placement and CSS rules."
                )
            elif not at_page_boundary:
                warnings.append(
                    f"Page break {index} was not honored at a page boundary "
                    f"(it rendered partway down page {page_number}). Check the CSS rules."
                )
            break
        if not found:
            warnings.append(f"Page break {index} could not be located in the rendered document.")
    return warnings


def _read_text(path: Path, description: str) -> str:
    """Read UTF-8 text and convert file or decoding errors to InputError."""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise InputError(f"{description} not found: {path}") from exc
    except (OSError, UnicodeError) as exc:
        raise InputError(f"Could not read {description} {path}: {exc}") from exc


def _check_css(path: Path) -> None:
    """Parse a stylesheet and raise InputError when it contains syntax errors."""
    source = _read_text(path, "CSS file")
    rules = tinycss2.parse_stylesheet(source, skip_comments=True, skip_whitespace=True)
    errors = [token for token in rules if token.type == "error"]
    nested_rule_at_rules = {"container", "document", "layer", "media", "supports"}
    for rule in rules:
        if rule.type == "qualified-rule":
            declarations = tinycss2.parse_declaration_list(rule.content, skip_comments=True, skip_whitespace=True)
            errors.extend(token for token in declarations if token.type == "error")
        elif rule.type == "at-rule" and rule.content is not None:
            if rule.lower_at_keyword in nested_rule_at_rules:
                nested_rules = tinycss2.parse_rule_list(rule.content, skip_comments=True, skip_whitespace=True)
                errors.extend(token for token in nested_rules if token.type == "error")
            else:
                declarations = tinycss2.parse_declaration_list(rule.content, skip_comments=True, skip_whitespace=True)
                errors.extend(token for token in declarations if token.type == "error")
    if errors:
        detail = "; ".join(error.message for error in errors)
        raise InputError(f"Invalid CSS in {path}: {detail}")


def generate_pdf(markdown_path: Path, output_path: Path, css_path: Path | None = None) -> list[str]:
    """Convert a Markdown CV to PDF and return any page-layout warnings."""
    source = _read_text(markdown_path, "Markdown input")
    return _generate_pdf_from_source(source, markdown_path.resolve().parent, output_path, css_path)


def generate_profile_pdf(
    profile_path: Path, output_path: Path, css_path: Path | None = None, compact: bool = False
) -> list[str]:
    """Resolve structured candidate and job JSON, render the role profile, and return layout warnings."""
    try:
        profile = load_role_profile(profile_path)
    except ProfileError as exc:
        raise InputError(str(exc)) from exc
    return generate_role_pdf(profile, output_path, css_path, compact)


def generate_role_pdf(
    profile: RoleProfile, output_path: Path, css_path: Path | None = None, compact: bool = False
) -> list[str]:
    """Render a resolved selection; manual or future automatic selectors can create the same RoleProfile type."""
    try:
        source = assemble_profile_markdown(profile, compact=compact)
    except (OSError, UnicodeError, ProfileError) as exc:
        raise InputError(f"Could not read content module for role '{profile.role}': {exc}") from exc
    stylesheet = css_path or profile.stylesheet_path
    base_url = profile.main_path.resolve().parent if profile.main_path is not None else STYLES_DIR
    return _generate_pdf_from_source(source, base_url, output_path, stylesheet)


def render_role_pdf(
    profile: RoleProfile, css_path: Path | None = None, compact: bool = False
) -> tuple[bytes, list[str]]:
    """Render a resolved selection in memory, for programs that store the PDF themselves.

    Nothing outside the document is read while rendering: images, links to local files and
    remote resources in profile text are refused, so text from elsewhere can't make the
    renderer read files or fetch URLs. Stylesheets are read from ``css_path`` and the
    profile's stylesheet path, as for ``generate_role_pdf``.
    """
    try:
        source = assemble_profile_markdown(profile, compact=compact)
    except ProfileError as exc:
        raise InputError(f"Could not assemble role '{profile.role}': {exc}") from exc
    document, warnings = _render_document(
        source, STYLES_DIR, css_path or profile.stylesheet_path, url_fetcher=_refusing_fetcher()
    )
    try:
        pdf = document.write_pdf()
    except Exception as exc:
        raise InputError(f"Could not generate PDF for role '{profile.role}': {exc}") from exc
    assert pdf is not None
    return pdf, warnings


def _refuse(url: str, *args: object, **kwargs: object) -> NoReturn:
    raise ValueError(f"External resources are not loaded: {url[:100]}")


if hasattr(weasyprint_urls, "URLFetcher"):  # WeasyPrint 66 and later take a fetcher object

    class _RefusingFetcher(weasyprint_urls.URLFetcher):
        fetch = staticmethod(_refuse)

    def _refusing_fetcher() -> Any:
        return _RefusingFetcher()

else:  # pragma: no cover - older WeasyPrint takes a function

    def _refusing_fetcher() -> Any:
        return _refuse


def _generate_pdf_from_source(
    source: str,
    base_url: Path,
    output_path: Path,
    css_path: Path | None,
) -> list[str]:
    """Render Markdown shared by the single-file and modular-profile workflows."""
    document, page_warnings = _render_document(source, base_url, css_path)
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        document.write_pdf(target=str(output_path))
    except Exception as exc:
        raise InputError(f"Could not generate PDF {output_path}: {exc}") from exc
    return page_warnings


def _render_document(
    source: str,
    base_url: Path,
    css_path: Path | None,
    url_fetcher: Callable[..., Any] | None = None,
) -> tuple[Document, list[str]]:
    """Lay out Markdown into pages and collect page-break warnings."""
    if css_path is not None:
        _check_css(css_path)

    pagebreak_extension = PageBreakExtension()
    md = markdown.Markdown(extensions=["extra", "sane_lists", pagebreak_extension])
    html_body = md.convert(source)
    html = (
        "<!doctype html>\n"
        '<html lang="en">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        "</head>\n<body>\n"
        f'<span id="{PAGE_ORIGIN_ID}" style="position: fixed !important; top: 0 !important; '
        'left: 0 !important; width: 0 !important; height: 0 !important; overflow: hidden !important"></span>\n'
        f"{html_body}\n"
        "</body>\n</html>"
    )

    try:
        stylesheets = [CSS(filename=str(DEFAULT_CSS))]
        if css_path is not None:
            stylesheets.append(CSS(filename=str(css_path)))
        document = HTML(string=html, base_url=str(base_url.resolve()), url_fetcher=url_fetcher).render(
            stylesheets=stylesheets
        )
        page_warnings = _page_break_warnings(
            document, pagebreak_extension.marker_ids, pagebreak_extension.expected_pages
        )
    except Exception as exc:
        raise InputError(f"Could not lay out the CV: {exc}") from exc
    return document, page_warnings


def _parser() -> argparse.ArgumentParser:
    """Build the command-line parser and define supported arguments."""
    parser = argparse.ArgumentParser(
        prog="cv-generator",
        description="Generate a polished PDF CV from Markdown or a structured JSON role profile.",
    )
    parser.add_argument("input", type=Path, nargs="?", help="Markdown CV file")
    parser.add_argument("--profile", type=Path, help="JSON role profile selecting candidate and job records")
    parser.add_argument("--css", type=Path, help="optional CSS stylesheet")
    parser.add_argument(
        "--compact",
        action="store_true",
        help="summarize earlier experience and compact spacing (profile input only)",
    )
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        help="PDF output path (default: input or profile filename with .pdf extension)",
    )
    return parser


def main() -> int:
    """Parse arguments, generate the PDF, and report errors or warnings."""
    parser = _parser()
    args = parser.parse_args()
    if (args.input is None) == (args.profile is None):
        parser.error("provide either a Markdown input file or --profile, but not both")
    if args.compact and args.profile is None:
        parser.error("--compact requires --profile")
    source_path = args.profile or args.input
    assert source_path is not None
    default_name = f"{source_path.stem}-compact.pdf" if args.compact else f"{source_path.stem}.pdf"
    output = args.output or source_path.with_name(default_name)
    try:
        if args.profile is not None:
            warnings = generate_profile_pdf(args.profile, output, args.css, args.compact)
        else:
            assert args.input is not None
            warnings = generate_pdf(args.input, output, args.css)
    except InputError as exc:
        logging.error("%s", exc)
        return 1
    for warning in warnings:
        logging.warning("%s", warning)
    print(f"Generated {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
