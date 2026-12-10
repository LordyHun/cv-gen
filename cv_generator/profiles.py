"""Load structured JSON CV records and resolve a manual role selection."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ITEM_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
EDUCATION_SECTIONS = {"degrees", "certifications", "languages"}
EDUCATION_FIELDS = {
    "degrees": (("degree", "institution"), ("location", "year")),
    "certifications": (("name",), ("details",)),
    "languages": (("language", "proficiency"), ()),
}


class ProfileError(Exception):
    """A role profile, candidate record, or job record is invalid."""


@dataclass(frozen=True)
class ContentItem:
    """A highlight or experience bullet with matcher-friendly metadata."""

    item_id: str
    subtitle: str | None
    text: str
    tags: tuple[str, ...]
    variants: dict[str, str]

    def text_for(self, variant: str) -> str:
        """Return wording for the requested profile, falling back to the base wording."""
        return self.variants.get(variant, self.text)


@dataclass(frozen=True)
class JobRecord:
    """One job record and its reusable content."""

    job_id: str
    metadata: dict[str, Any]
    highlights: dict[str, ContentItem]
    bullet_points: dict[str, ContentItem]


@dataclass(frozen=True)
class HighlightSelection:
    """A reference to a candidate-level or job-level highlight."""

    source: str
    item_id: str
    job_id: str | None = None


@dataclass(frozen=True)
class JobSelection:
    """The selected bullet points and positioned highlights for one job on a page."""

    job_id: str
    bullet_point_ids: tuple[str, ...]
    highlight_bullet_positions: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True)
class PageSelection:
    """Ordered content group used to build a role-specific CV section."""

    number: int
    section_title: str | None
    highlights: tuple[HighlightSelection, ...]
    jobs: tuple[JobSelection, ...]
    education_sections: tuple[str, ...]


@dataclass(frozen=True)
class RoleProfile:
    """A resolved profile ready for rendering, whether selected manually or automatically."""

    role: str
    variant: str
    profile_path: Path | None
    main_path: Path | None
    stylesheet_path: Path | None
    candidate: dict[str, Any]
    candidate_highlights: dict[str, ContentItem]
    jobs: dict[str, JobRecord]
    pages: tuple[PageSelection, ...]


def _load_json(path: Path, description: str) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ProfileError(f"{description} not found: {path}") from exc
    except (OSError, UnicodeError) as exc:
        raise ProfileError(f"Could not read {description} {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ProfileError(f"Invalid JSON in {description} {path}: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise ProfileError(f"Invalid {description} {path}: expected a JSON object")
    return data


def _required_string(value: Any, description: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProfileError(f"Invalid {description}: expected a non-empty string")
    return value.strip()


def _relative_path(value: Any, parent: Path, description: str) -> Path:
    value = _required_string(value, description)
    path = Path(value)
    return path if path.is_absolute() else parent / path


def _string_list(value: Any, description: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ProfileError(f"Invalid {description}: expected a list of non-empty strings")
    return [item.strip() for item in value]


def _load_content_items(
    value: Any,
    description: str,
    *,
    allow_variants: bool = True,
    require_subtitle: bool = False,
) -> dict[str, ContentItem]:
    if not isinstance(value, list):
        raise ProfileError(f"Invalid {description}: expected a list")
    items: dict[str, ContentItem] = {}
    for index, raw_item in enumerate(value, start=1):
        if not isinstance(raw_item, dict):
            raise ProfileError(f"Invalid item {index} in {description}: expected an object")
        item_id = raw_item.get("id")
        if not isinstance(item_id, str) or ITEM_ID_PATTERN.fullmatch(item_id) is None:
            raise ProfileError(f"Invalid item ID in {description}: {item_id!r}")
        if item_id in items:
            raise ProfileError(f"Duplicate item ID '{item_id}' in {description}")
        raw_subtitle = raw_item.get("subtitle")
        subtitle = None
        if require_subtitle or raw_subtitle is not None:
            subtitle = _required_string(raw_subtitle, f"subtitle for item '{item_id}' in {description}")
        text = _required_string(raw_item.get("text"), f"text for item '{item_id}' in {description}")
        tags = tuple(_string_list(raw_item.get("tags", []), f"tags for item '{item_id}' in {description}"))
        raw_variants = raw_item.get("variants", {})
        if not allow_variants and "variants" in raw_item:
            raise ProfileError(f"Wording variants are not supported for {description}")
        if not isinstance(raw_variants, dict) or any(not isinstance(name, str) for name in raw_variants):
            raise ProfileError(f"Invalid wording variants for item '{item_id}' in {description}")
        variants = {
            name: _required_string(text_variant, f"variant '{name}' for item '{item_id}' in {description}")
            for name, text_variant in raw_variants.items()
        }
        items[item_id] = ContentItem(item_id, subtitle, text, tags, variants)
    return items


def _validate_skills(value: Any, description: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ProfileError(f"Invalid {description}: expected a list")
    skills: list[dict[str, Any]] = []
    for index, group in enumerate(value, start=1):
        if not isinstance(group, dict):
            raise ProfileError(f"Invalid skill group {index} in {description}: expected an object")
        area = _required_string(group.get("area"), f"area for skill group {index} in {description}")
        items = _string_list(group.get("items"), f"items for skill group '{area}' in {description}")
        skills.append({"area": area, "items": items})
    return skills


def _validate_candidate(data: dict[str, Any], path: Path | str) -> tuple[dict[str, Any], dict[str, ContentItem]]:
    candidate = data.get("candidate")
    if not isinstance(candidate, dict):
        raise ProfileError(f"Invalid main candidate file {path}: 'candidate' must be an object")

    for key in ("name", "phone", "email", "headline", "summary"):
        candidate[key] = _required_string(candidate.get(key), f"'{key}' in main candidate file {path}")

    address = candidate.get("address")
    if isinstance(address, dict):
        if not address or any(not isinstance(value, str) for value in address.values()):
            raise ProfileError(f"Invalid 'address' in main candidate file {path}")
    elif not isinstance(address, str) or not address.strip():
        raise ProfileError(f"Invalid 'address' in main candidate file {path}")

    links = candidate.get("links", [])
    if not isinstance(links, list):
        raise ProfileError(f"Invalid 'links' in main candidate file {path}: expected a list")
    for index, link in enumerate(links, start=1):
        if not isinstance(link, dict):
            raise ProfileError(f"Invalid link {index} in main candidate file {path}: expected an object")
        _required_string(link.get("label"), f"label for link {index} in main candidate file {path}")
        _required_string(link.get("url"), f"URL for link {index} in main candidate file {path}")

    for field in ("headline", "summary"):
        variants = candidate.get(f"{field}_variants", {})
        if not isinstance(variants, dict) or any(not isinstance(name, str) for name in variants):
            raise ProfileError(f"Invalid '{field}_variants' in main candidate file {path}")
        candidate[f"{field}_variants"] = {
            name: _required_string(text, f"'{field}' variant '{name}' in main candidate file {path}")
            for name, text in variants.items()
        }

    compact_earlier_experience = candidate.get("compact_earlier_experience")
    if compact_earlier_experience is not None:
        if not isinstance(compact_earlier_experience, dict):
            raise ProfileError(f"Invalid 'compact_earlier_experience' in main candidate file {path}")
        raw_text_variants = compact_earlier_experience.get("text_variants", {})
        if not isinstance(raw_text_variants, dict) or any(not isinstance(name, str) for name in raw_text_variants):
            raise ProfileError(f"Invalid compact experience text variants in main candidate file {path}")
        candidate["compact_earlier_experience"] = {
            "title": _required_string(
                compact_earlier_experience.get("title"),
                f"compact experience title in main candidate file {path}",
            ),
            "text": _required_string(
                compact_earlier_experience.get("text"),
                f"compact experience text in main candidate file {path}",
            ),
            "text_variants": {
                name: _required_string(
                    text,
                    f"compact experience text variant '{name}' in main candidate file {path}",
                )
                for name, text in raw_text_variants.items()
            },
        }

    if candidate.get("availability"):
        candidate["availability"] = _required_string(
            candidate["availability"], f"'availability' in main candidate file {path}"
        )

    candidate["skills"] = _validate_skills(candidate.get("skills"), f"'skills' in main candidate file {path}")
    skill_variants = candidate.get("skills_variants", {})
    if not isinstance(skill_variants, dict) or any(not isinstance(name, str) for name in skill_variants):
        raise ProfileError(f"Invalid 'skills_variants' in main candidate file {path}")
    candidate["skills_variants"] = {
        name: _validate_skills(skills, f"skills variant '{name}' in main candidate file {path}")
        for name, skills in skill_variants.items()
    }

    education = candidate.get("education")
    if not isinstance(education, dict):
        raise ProfileError(f"Invalid 'education' in main candidate file {path}: expected an object")
    validated_education = dict(education)
    for section in EDUCATION_SECTIONS:
        entries = education.get(section, [])
        if not isinstance(entries, list):
            raise ProfileError(f"Invalid education section '{section}' in main candidate file {path}")
        validated_entries = []
        for index, entry in enumerate(entries, start=1):
            description = f"entry {index} in education section '{section}' in main candidate file {path}"
            if not isinstance(entry, dict):
                raise ProfileError(f"Invalid {description}: expected an object")

            validated_entry = dict(entry)
            required_fields, optional_fields = EDUCATION_FIELDS[section]
            for field in required_fields:
                validated_entry[field] = _required_string(validated_entry.get(field), f"'{field}' in {description}")
            for field in optional_fields:
                value = validated_entry.get(field)
                if value is not None:
                    if not isinstance(value, str):
                        raise ProfileError(f"Invalid '{field}' in {description}: expected a string")
                    validated_entry[field] = value.strip()
            validated_entries.append(validated_entry)
        validated_education[section] = validated_entries
    candidate["education"] = validated_education

    highlights = _load_content_items(
        candidate.get("highlights", []), f"candidate highlights in {path}", require_subtitle=True
    )
    return candidate, highlights


def _validate_job_details(value: Any, description: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ProfileError(f"Invalid {description}: expected an object")
    details = dict(value)
    for key in ("position", "company", "location"):
        details[key] = _required_string(details.get(key), f"'{key}' in {description}")
    duration = details.get("duration")
    if not isinstance(duration, dict):
        raise ProfileError(f"Invalid 'duration' in {description}: expected an object")
    details["duration"] = {
        "start": _required_string(duration.get("start"), f"start date in {description}"),
        "end": _required_string(duration.get("end"), f"end date in {description}"),
    }
    if details.get("note"):
        details["note"] = _required_string(details["note"], f"'note' in {description}")
    details["technologies"] = _string_list(details.get("technologies"), f"technologies in {description}")
    return details


def _load_jobs(directory: Path) -> dict[str, JobRecord]:
    if not directory.is_dir():
        raise ProfileError(f"Jobs directory not found: {directory}")
    paths = sorted(directory.glob("*.json"))
    if not paths:
        raise ProfileError(f"No job JSON files found in {directory}")

    jobs: dict[str, JobRecord] = {}
    for path in paths:
        data = _load_json(path, "job record")
        job_id = path.stem
        if ITEM_ID_PATTERN.fullmatch(job_id) is None:
            raise ProfileError(f"Invalid job filename in job record {path}")
        if job_id in jobs:
            raise ProfileError(f"Duplicate job ID '{job_id}' in {directory}")
        jobs[job_id] = _job_record(job_id, data, f"job record {path}")
    return jobs


def _job_record(job_id: str, data: dict[str, Any], description: str) -> JobRecord:
    if "variants" in data:
        raise ProfileError(f"Job variants are not supported in {description}")
    metadata = _validate_job_details(data, description)
    highlights = _load_content_items(
        data.get("highlights", []),
        f"highlights for job '{job_id}'",
        allow_variants=False,
        require_subtitle=True,
    )
    bullet_points = _load_content_items(
        data.get("bullet_points", []), f"bullet points for job '{job_id}'", allow_variants=False
    )
    return JobRecord(job_id, metadata, highlights, bullet_points)


def load_role_profile(path: Path) -> RoleProfile:
    """Load JSON candidate and job records, then validate the ordered role selection."""
    profile = _load_json(path, "role profile")
    main_path = _relative_path(profile.get("main"), path.parent, f"main path in role profile {path}")
    main_data = _load_json(main_path, "main candidate file")
    candidate, candidate_highlights = _validate_candidate(main_data, main_path)

    jobs_directory = _relative_path(
        profile.get("jobs_directory"), path.parent, f"jobs_directory in role profile {path}"
    )
    jobs = _load_jobs(jobs_directory)

    stylesheet_value = profile.get("stylesheet")
    stylesheet_path = (
        _relative_path(stylesheet_value, path.parent, f"stylesheet path in {path}")
        if stylesheet_value is not None
        else None
    )
    if stylesheet_path is not None and not stylesheet_path.is_file():
        raise ProfileError(f"Stylesheet not found: {stylesheet_path}")
    return _resolve_role(profile, path, candidate, candidate_highlights, jobs, path, main_path, stylesheet_path)


def role_profile_from_data(
    role: dict[str, Any],
    main: dict[str, Any],
    jobs: dict[str, dict[str, Any]],
    stylesheet_path: Path | None = None,
) -> RoleProfile:
    """Validate records held in memory, such as rows from a database, as one role profile.

    ``role`` and ``main`` have the shapes of a role file and ``main.json``, and ``jobs`` maps each
    job ID to the contents of its job file. The role's ``main``, ``jobs_directory`` and
    ``stylesheet`` paths are ignored; pass a stylesheet path instead.
    """
    if not isinstance(role, dict):
        raise ProfileError("Invalid role profile data: expected an object")
    if not isinstance(main, dict):
        raise ProfileError("Invalid main candidate data: expected an object")
    candidate, candidate_highlights = _validate_candidate(main, "data")
    if not isinstance(jobs, dict):
        raise ProfileError("Invalid job records: expected an object keyed by job ID")
    job_records: dict[str, JobRecord] = {}
    for job_id, data in jobs.items():
        if not isinstance(job_id, str) or ITEM_ID_PATTERN.fullmatch(job_id) is None:
            raise ProfileError(f"Invalid job ID {job_id!r}")
        if not isinstance(data, dict):
            raise ProfileError(f"Invalid job record '{job_id}': expected an object")
        job_records[job_id] = _job_record(job_id, data, f"job record '{job_id}'")
    if stylesheet_path is not None and not stylesheet_path.is_file():
        raise ProfileError(f"Stylesheet not found: {stylesheet_path}")
    return _resolve_role(role, "data", candidate, candidate_highlights, job_records, None, None, stylesheet_path)


def _resolve_role(
    profile: dict[str, Any],
    path: Path | str,
    candidate: dict[str, Any],
    candidate_highlights: dict[str, ContentItem],
    jobs: dict[str, JobRecord],
    profile_path: Path | None,
    main_path: Path | None,
    stylesheet_path: Path | None,
) -> RoleProfile:
    role = _required_string(profile.get("role"), f"'role' in role profile {path}")
    variant = _required_string(profile.get("variant", "default"), f"'variant' in role profile {path}")
    raw_pages = profile.get("pages")
    if not isinstance(raw_pages, list) or not raw_pages:
        raise ProfileError(f"Invalid role profile {path}: 'pages' must be a non-empty list")
    pages: list[PageSelection] = []
    for expected_number, raw_page in enumerate(raw_pages, start=1):
        if not isinstance(raw_page, dict) or raw_page.get("number") != expected_number:
            raise ProfileError(
                f"Invalid page {expected_number} in role profile {path}: pages must be numbered in order"
            )

        highlights: list[HighlightSelection] = []
        raw_highlights = raw_page.get("highlights", [])
        if not isinstance(raw_highlights, list):
            raise ProfileError(f"Invalid highlights on page {expected_number} in role profile {path}")
        for raw_highlight in raw_highlights:
            if not isinstance(raw_highlight, dict):
                raise ProfileError(f"Invalid highlight reference on page {expected_number} in role profile {path}")
            source = raw_highlight.get("source")
            item_id = raw_highlight.get("id")
            if not isinstance(item_id, str) or not item_id:
                raise ProfileError(f"Invalid highlight ID on page {expected_number} in role profile {path}")
            if source == "candidate":
                if item_id not in candidate_highlights:
                    raise ProfileError(f"Unknown candidate highlight ID {item_id!r} in role profile {path}")
                highlights.append(HighlightSelection("candidate", item_id))
            elif source == "job":
                job_id = raw_highlight.get("job_id")
                if not isinstance(job_id, str) or not job_id:
                    raise ProfileError(f"Invalid job ID for highlight on page {expected_number} in role profile {path}")
                if job_id not in jobs:
                    raise ProfileError(f"Unknown job ID {job_id!r} in role profile {path}")
                if item_id not in jobs[job_id].highlights:
                    raise ProfileError(f"Unknown highlight ID {item_id!r} for job '{job_id}' in role profile {path}")
                highlights.append(HighlightSelection("job", item_id, job_id))
            else:
                raise ProfileError(f"Invalid highlight source {source!r} in role profile {path}")

        raw_jobs = raw_page.get("jobs", [])
        if not isinstance(raw_jobs, list):
            raise ProfileError(f"Invalid jobs on page {expected_number} in role profile {path}")
        job_selections: list[JobSelection] = []
        for raw_job in raw_jobs:
            if not isinstance(raw_job, dict):
                raise ProfileError(f"Invalid job selection on page {expected_number} in role profile {path}")
            job_id = raw_job.get("id")
            if not isinstance(job_id, str) or not job_id:
                raise ProfileError(f"Invalid job ID on page {expected_number} in role profile {path}")
            if job_id not in jobs:
                raise ProfileError(f"Unknown job ID {job_id!r} in role profile {path}")
            bullet_ids = raw_job.get("bullet_points")
            if not isinstance(bullet_ids, list) or any(not isinstance(item_id, str) for item_id in bullet_ids):
                raise ProfileError(f"Invalid bullet_points for job '{job_id}' in role profile {path}")
            for item_id in bullet_ids:
                if item_id not in jobs[job_id].bullet_points:
                    raise ProfileError(f"Unknown bullet point ID {item_id!r} for job '{job_id}' in role profile {path}")
            if len(bullet_ids) != len(set(bullet_ids)):
                raise ProfileError(f"Duplicate bullet point ID for job '{job_id}' in role profile {path}")
            raw_positions = raw_job.get("highlight_bullet_positions", {})
            if not isinstance(raw_positions, dict):
                raise ProfileError(f"Invalid highlight_bullet_positions for job '{job_id}' in role profile {path}")
            highlight_positions: list[tuple[str, int]] = []
            for item_id, position in raw_positions.items():
                if not isinstance(item_id, str) or item_id not in jobs[job_id].highlights:
                    raise ProfileError(f"Unknown highlight ID {item_id!r} for job '{job_id}' in role profile {path}")
                if not isinstance(position, int) or isinstance(position, bool) or position < 1:
                    raise ProfileError(
                        f"Invalid bullet position for highlight '{item_id}' in job '{job_id}' in role profile {path}"
                    )
                highlight_positions.append((item_id, position))
            job_selections.append(JobSelection(job_id, tuple(bullet_ids), tuple(highlight_positions)))

        section_title = None
        if expected_number > 1:
            section_title = _required_string(
                raw_page.get("section_title"), f"'section_title' for page {expected_number} in role profile {path}"
            )
        raw_education = raw_page.get("education_sections", [])
        if not isinstance(raw_education, list) or any(
            not isinstance(section, str) or section not in EDUCATION_SECTIONS for section in raw_education
        ):
            raise ProfileError(f"Invalid education_sections on page {expected_number} in role profile {path}")
        if expected_number == 1:
            if job_selections:
                raise ProfileError(f"Jobs cannot be selected on page 1 in role profile {path}")
            if raw_page.get("section_title") is not None:
                raise ProfileError(f"'section_title' is not supported on page 1 in role profile {path}")
        elif highlights:
            raise ProfileError(f"Highlights can only be selected on page 1 in role profile {path}")
        pages.append(
            PageSelection(
                expected_number,
                section_title,
                tuple(highlights),
                tuple(job_selections),
                tuple(raw_education),
            )
        )

    return RoleProfile(
        role, variant, profile_path, main_path, stylesheet_path, candidate, candidate_highlights, jobs, tuple(pages)
    )


def _candidate_variant(candidate: dict[str, Any], field: str, variant: str) -> Any:
    variants = candidate.get(f"{field}_variants", {})
    return variants.get(variant, candidate[field])


def _address_text(address: Any) -> str:
    if isinstance(address, str):
        return address.strip()
    preferred_order = ("street", "city", "region", "postal_code", "country")
    values = [
        address[key].strip() for key in preferred_order if isinstance(address.get(key), str) and address[key].strip()
    ]
    values.extend(value.strip() for key, value in address.items() if key not in preferred_order and value.strip())
    return ", ".join(values)


def _format_skills(skills: list[dict[str, Any]]) -> str:
    rows = ["| Area | Skills |", "| :--- | :--- |"]
    rows.extend(f"| {group['area']} | {', '.join(group['items'])} |" for group in skills)
    return "\n".join(rows)


def _render_job(
    job: JobRecord,
    selection: JobSelection,
    variant: str,
    used_highlights: set[tuple[str, str]],
) -> str:
    details = job.metadata
    heading = f"### {details['position']} | {details['company']}"
    if details["location"]:
        heading += f" — {details['location']}"
    duration = details["duration"]
    technologies = ", ".join(details["technologies"])
    metadata = f"_{duration['start']} – {duration['end']}_"
    if details.get("note"):
        metadata += f" ({details['note']})"
    if technologies:
        metadata += f" · **Technology:** {technologies}"
    lines = ['<section class="job-entry" markdown="1">', "", heading, "", metadata]
    # Place every positioned highlight before leaving out those page 1 shows, so that positions count
    # the same whether or not page 1 shows a highlight, and the remaining bullets keep their order.
    placed: list[tuple[str | None, str]] = [
        (None, job.bullet_points[item_id].text_for(variant)) for item_id in selection.bullet_point_ids
    ]
    for item_id, position in sorted(selection.highlight_bullet_positions, key=lambda item: item[1]):
        insertion_index = min(position - 1, len(placed))
        placed.insert(insertion_index, (item_id, job.highlights[item_id].text_for(variant)))
    bullets = [text for item_id, text in placed if item_id is None or (job.job_id, item_id) not in used_highlights]
    if bullets:
        lines.append("")
        lines.extend(f"- {text}" for text in bullets)
    lines.extend(["", "</section>"])
    return "\n".join(lines)


def _render_achievement(item: ContentItem, variant: str) -> str:
    """Render an achievement with its heading and evidence in separate semantic elements."""
    assert item.subtitle is not None
    return "\n".join(
        [
            '<section class="portfolio-achievement" markdown="1">',
            "",
            f"### {item.subtitle}",
            "",
            item.text_for(variant),
            "",
            "</section>",
        ]
    )


def _render_education(candidate: dict[str, Any], sections: tuple[str, ...]) -> str:
    education = candidate["education"]
    lines = ["## Education & Certificates"]
    for section in sections:
        if section == "degrees":
            for degree in education.get("degrees", []):
                details = degree["institution"]
                if degree.get("location"):
                    details += f", {degree['location']}"
                if degree.get("year"):
                    details += f" · {degree['year']}"
                lines.append(f"- **{degree['degree']}** — {details}")
        elif section == "certifications":
            for certification in education.get("certifications", []):
                details = f" — {certification['details']}" if certification.get("details") else ""
                lines.append(f"- **{certification['name']}**{details}")
        elif section == "languages":
            languages = education.get("languages", [])
            if languages:
                values = ", ".join(f"{item['language']} ({item['proficiency']})" for item in languages)
                lines.append(f"- **Languages:** {values}")
    return "\n".join(lines) if len(lines) > 1 else ""


def _render_compact_earlier_experience(candidate: dict[str, Any], variant: str) -> str:
    """Render the shared compact summary in place of detailed earlier jobs."""
    summary = candidate["compact_earlier_experience"]
    text = summary["text_variants"].get(variant, summary["text"])
    return "\n".join(
        [
            '<section class="compact-earlier-experience" markdown="1">',
            "",
            f"### {summary['title']}",
            "",
            text,
            "",
            "</section>",
        ]
    )


def assemble_profile_markdown(profile: RoleProfile, compact: bool = False) -> str:
    """Render selected JSON records as Markdown for the shared PDF pipeline."""
    candidate = profile.candidate
    earlier_pages = [
        page
        for page in profile.pages[1:]
        if page.section_title is not None and page.section_title.casefold() == "earlier experience"
    ]
    compact_target_page_number = None
    compact_education_sections: tuple[str, ...] = ()
    if compact:
        if "compact_earlier_experience" not in candidate:
            raise ProfileError("Compact rendering requires 'compact_earlier_experience' in the main candidate file")
        if not earlier_pages:
            raise ProfileError("Compact rendering requires an 'Earlier Experience' section in the role profile")
        compact_target_page_number = earlier_pages[0].number - 1
        if not any(page.number == compact_target_page_number for page in profile.pages[1:]):
            raise ProfileError("Compact rendering requires an experience section before 'Earlier Experience'")
        compact_education_sections = tuple(
            dict.fromkeys(section for page in earlier_pages for section in page.education_sections)
        )
    name = candidate["name"]
    headline = _candidate_variant(candidate, "headline", profile.variant)
    contact_parts = [_address_text(candidate["address"]), candidate["phone"]]
    email = candidate.get("email")
    if email:
        contact_parts.append(f"[{email}](mailto:{email})")
    contact_parts.extend(f"[{link['label']}]({link['url']})" for link in candidate.get("links", []))

    first_page = [
        f"# {name}",
        f"**{headline}**",
        " · ".join(contact_parts),
        '<div class="profile-intro" markdown="1">',
        "",
        _candidate_variant(candidate, "summary", profile.variant),
        candidate.get("availability", ""),
        "",
        "</div>",
    ]
    first_page_content = "\n\n".join(part for part in first_page if part)
    page_one = profile.pages[0]
    used_highlights = {
        (selection.job_id, selection.item_id)
        for selection in page_one.highlights
        if selection.source == "job" and selection.job_id is not None
    }
    if page_one.highlights:
        highlight_lines = ["## Highlights"]
        for selection in page_one.highlights:
            if selection.source == "candidate":
                item = profile.candidate_highlights[selection.item_id]
            else:
                assert selection.job_id is not None
                item = profile.jobs[selection.job_id].highlights[selection.item_id]
            highlight_lines.append(_render_achievement(item, profile.variant))
        first_page_content += "\n\n" + "\n\n".join(highlight_lines)

    skills = _format_skills(_candidate_variant(candidate, "skills", profile.variant))
    first_page_content += "\n\n## Technical Skills\n\n" + skills
    education = _render_education(candidate, page_one.education_sections) if page_one.education_sections else ""
    if education:
        first_page_content += "\n\n" + education

    page_contents = [first_page_content]
    for page in profile.pages[1:]:
        if compact and page in earlier_pages:
            continue

        sections = []
        if page.number == 2:
            sections.append(f"<!-- pagebreak expected-page={page.number} -->")
        elif page.number == 3:
            sections.append('<section class="earlier-experience" markdown="1">')
            sections.append("")
        compact_target = compact and page.number == compact_target_page_number
        if compact_target:
            sections.append('<section class="compact-experience" markdown="1">')
            sections.append("")
        sections.append(f"## {page.section_title}")
        sections.extend(
            _render_job(profile.jobs[selection.job_id], selection, profile.variant, used_highlights)
            for selection in page.jobs
        )
        if compact_target:
            sections.append(_render_compact_earlier_experience(candidate, profile.variant))
        education_sections = tuple(
            dict.fromkeys((*page.education_sections, *(compact_education_sections if compact_target else ())))
        )
        education = _render_education(candidate, education_sections) if education_sections else ""
        if education:
            sections.append(education)
        if compact_target:
            sections.extend(["", "</section>"])
        if page.number == 3:
            sections.extend(["", "</section>"])
        page_contents.append("\n\n".join(sections))
    return "\n\n".join(page_contents).strip() + "\n"
