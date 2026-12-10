import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cv_generator.cli import (
    BUNDLED_STYLESHEETS,
    InputError,
    generate_profile_pdf,
    generate_role_pdf,
    render_role_pdf,
)
from cv_generator.profiles import ProfileError, assemble_profile_markdown, load_role_profile, role_profile_from_data

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_PROFILE = ROOT / "examples" / "role_profile" / "roles" / "general.json"


def write_fixture(root: Path, summary: str = "A concise professional summary.") -> Path:
    """Create a small JSON candidate, two jobs, and a three-section role profile."""
    jobs_directory = root / "jobs"
    jobs_directory.mkdir(parents=True, exist_ok=True)
    candidate = {
        "candidate": {
            "name": "Alex Example",
            "address": {"city": "Berlin", "country": "Germany"},
            "phone": "+49 30 555 0100",
            "email": "alex@example.com",
            "links": [],
            "headline": "Backend Engineer | Python",
            "summary": summary,
            "skills": [{"area": "Languages", "items": ["Python", "SQL"]}],
            "highlights": [],
            "education": {
                "degrees": [{"degree": "BSc Computer Science", "institution": "Example University", "year": "2012"}],
                "certifications": [],
                "languages": [],
            },
        },
    }
    job_one = {
        "position": "Backend Engineer",
        "company": "Example Media",
        "duration": {"start": "2022", "end": "2024"},
        "location": "Remote",
        "technologies": ["Python", "FastAPI"],
        "highlights": [],
        "bullet_points": [
            {"id": "search-service", "text": "Built a multilingual search service.", "tags": ["search", "python"]}
        ],
    }
    job_two = {
        "position": "Software Engineer",
        "company": "Example Studio",
        "duration": {"start": "2018", "end": "2021"},
        "location": "Berlin",
        "technologies": ["Python"],
        "highlights": [],
        "bullet_points": [{"id": "platform-work", "text": "Built a reliable product platform.", "tags": ["platforms"]}],
    }
    for path, data in (
        (root / "main.json", candidate),
        (jobs_directory / "recent-job.json", job_one),
        (jobs_directory / "older-job.json", job_two),
    ):
        path.write_text(json.dumps(data), encoding="utf-8")
    profile = root / "role.json"
    profile.write_text(
        json.dumps(
            {
                "role": "Backend Engineer",
                "variant": "general",
                "main": "main.json",
                "jobs_directory": "jobs",
                "pages": [
                    {"number": 1},
                    {
                        "number": 2,
                        "section_title": "Professional Experience",
                        "jobs": [{"id": "recent-job", "bullet_points": ["search-service"]}],
                    },
                    {
                        "number": 3,
                        "section_title": "Previous Experience",
                        "jobs": [{"id": "older-job", "bullet_points": ["platform-work"]}],
                        "education_sections": ["degrees"],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    return profile


class RoleProfileTests(unittest.TestCase):
    def test_example_assembles_portfolio_before_skills_and_experience(self):
        """Place role-selected achievements first and let earlier experience flow naturally."""
        profile = load_role_profile(EXAMPLE_PROFILE)
        source = assemble_profile_markdown(profile)

        self.assertLess(source.index("# Alex Morgan"), source.index("Backend engineer with 12 years"))
        self.assertLess(source.index("## Highlights"), source.index("## Technical Skills"))
        self.assertLess(source.index("## Technical Skills"), source.index("## Professional Experience"))
        self.assertLess(source.index("## Professional Experience"), source.index("## Earlier Experience"))
        achievement_title = "### Multilingual archive search — Northstar Media"
        achievement_text = "Made a large reporting archive searchable across languages"
        self.assertLess(source.index(achievement_title), source.index(achievement_text))
        self.assertNotIn(f"- **{achievement_title[4:]}**", source)
        self.assertIn('<section class="earlier-experience" markdown="1">', source)
        self.assertIn("Built a multilingual search service", source)
        self.assertEqual(source.count("<!-- pagebreak expected-page="), 1)
        self.assertEqual(len(profile.pages), 3)

    def test_generates_profile_pdf_with_natural_experience_flow(self):
        """Render the example profile with only its portfolio-to-experience page boundary."""
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "role.pdf"
            warnings = generate_role_pdf(load_role_profile(EXAMPLE_PROFILE), output)

            self.assertEqual(warnings, [])
            self.assertTrue(output.is_file())
            self.assertTrue(output.read_bytes().startswith(b"%PDF-"))

    def test_warns_when_portfolio_content_pushes_experience_past_page_two(self):
        """Warn when a long portfolio delays the intended transition to experience."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            profile = write_fixture(root, "A long profile paragraph. " * 500)

            warnings = generate_profile_pdf(profile, root / "cv.pdf")

            self.assertTrue(any("expected at the start of page 2" in warning for warning in warnings))

    def test_rejects_invalid_profile_json(self):
        """Return a clear input error when a role profile is malformed JSON."""
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "broken.json"
            path.write_text("{", encoding="utf-8")

            with self.assertRaisesRegex(InputError, "Invalid JSON in role profile"):
                generate_profile_pdf(path, Path(temp_dir) / "cv.pdf")

    def test_rejects_unknown_job_id(self):
        """Report role selections that refer to an unavailable job record."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            profile = write_fixture(root)
            data = json.loads(profile.read_text(encoding="utf-8"))
            data["pages"][1]["jobs"][0]["id"] = "missing-job"
            profile.write_text(json.dumps(data), encoding="utf-8")

            with self.assertRaisesRegex(InputError, "Unknown job ID 'missing-job'"):
                generate_profile_pdf(profile, root / "cv.pdf")

    def test_rejects_unknown_bullet_point_id(self):
        """Report role selections that refer to an unavailable job bullet."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            profile = write_fixture(root)
            data = json.loads(profile.read_text(encoding="utf-8"))
            data["pages"][1]["jobs"][0]["bullet_points"] = ["missing-bullet"]
            profile.write_text(json.dumps(data), encoding="utf-8")

            with self.assertRaisesRegex(InputError, "Unknown bullet point ID 'missing-bullet'"):
                generate_profile_pdf(profile, root / "cv.pdf")

    def test_rejects_non_string_candidate_highlight_id(self):
        """Reject unhashable candidate highlight IDs with a profile error."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            profile = write_fixture(root)
            main_path = root / "main.json"
            main = json.loads(main_path.read_text(encoding="utf-8"))
            main["candidate"]["highlights"] = [
                {"id": "role-highlight", "subtitle": "A result", "text": "Delivered a measurable result."}
            ]
            main_path.write_text(json.dumps(main), encoding="utf-8")
            data = json.loads(profile.read_text(encoding="utf-8"))
            data["pages"][0]["highlights"] = [{"source": "candidate", "id": []}]
            profile.write_text(json.dumps(data), encoding="utf-8")

            with self.assertRaisesRegex(InputError, "Invalid highlight ID"):
                generate_profile_pdf(profile, root / "cv.pdf")

    def test_rejects_non_string_job_highlight_job_id(self):
        """Reject an unhashable job ID in a highlight selection cleanly."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            profile = write_fixture(root)
            job_path = root / "jobs" / "recent-job.json"
            job = json.loads(job_path.read_text(encoding="utf-8"))
            job["highlights"] = [
                {"id": "reliability", "subtitle": "Reliability", "text": "Improved service reliability."}
            ]
            job_path.write_text(json.dumps(job), encoding="utf-8")
            data = json.loads(profile.read_text(encoding="utf-8"))
            data["pages"][0]["highlights"] = [{"source": "job", "job_id": [], "id": "reliability"}]
            profile.write_text(json.dumps(data), encoding="utf-8")

            with self.assertRaisesRegex(InputError, "Invalid job ID for highlight"):
                generate_profile_pdf(profile, root / "cv.pdf")

    def test_rejects_non_string_job_selection_id(self):
        """Reject an unhashable job selection ID with a profile error."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            profile = write_fixture(root)
            data = json.loads(profile.read_text(encoding="utf-8"))
            data["pages"][1]["jobs"][0]["id"] = []
            profile.write_text(json.dumps(data), encoding="utf-8")

            with self.assertRaisesRegex(InputError, "Invalid job ID on page 2"):
                generate_profile_pdf(profile, root / "cv.pdf")

    def test_rejects_non_string_education_section(self):
        """Reject an unhashable education section value without leaking TypeError."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            profile = write_fixture(root)
            data = json.loads(profile.read_text(encoding="utf-8"))
            data["pages"][2]["education_sections"] = [{}]
            profile.write_text(json.dumps(data), encoding="utf-8")

            with self.assertRaisesRegex(InputError, "Invalid education_sections on page 3"):
                generate_profile_pdf(profile, root / "cv.pdf")

    def test_shows_optional_details_and_only_selected_bullets(self):
        """Show availability and job notes, and leave out unselected highlights."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            profile = write_fixture(root)
            main = json.loads((root / "main.json").read_text(encoding="utf-8"))
            main["candidate"]["availability"] = "Open to contract roles"
            (root / "main.json").write_text(json.dumps(main), encoding="utf-8")
            job_path = root / "jobs" / "recent-job.json"
            job = json.loads(job_path.read_text(encoding="utf-8"))
            job["note"] = "project completed"
            job["highlights"] = [{"id": "unused", "subtitle": "Unused", "text": "An unselected highlight."}]
            job_path.write_text(json.dumps(job), encoding="utf-8")

            source = assemble_profile_markdown(load_role_profile(profile))

            self.assertLess(source.index("Open to contract roles"), source.index("## Technical Skills"))
            self.assertIn("_2022 – 2024_ (project completed)", source)
            self.assertNotIn("An unselected highlight.", source)

            main["candidate"]["availability"] = ""
            (root / "main.json").write_text(json.dumps(main), encoding="utf-8")
            job["note"] = ""
            job_path.write_text(json.dumps(job), encoding="utf-8")
            self.assertIn("_2022 – 2024_ ·", assemble_profile_markdown(load_role_profile(profile)))

    def test_highlight_bullet_positions_keep_their_order_when_page_one_shows_one(self):
        """A positioned highlight left out because page 1 shows it does not shift the bullets after it."""
        with tempfile.TemporaryDirectory() as temp_dir:
            role, main, jobs = fixture_data(Path(temp_dir))
            job = jobs["recent-job"]
            job["highlights"] = [
                {"id": "first", "subtitle": "First", "text": "First positioned highlight."},
                {"id": "second", "subtitle": "Second", "text": "Second positioned highlight."},
            ]
            job["bullet_points"].append({"id": "api-work", "text": "Built a public API.", "tags": []})
            selection = role["pages"][1]["jobs"][0]
            selection["bullet_points"] = ["search-service", "api-work"]
            selection["highlight_bullet_positions"] = {"first": 1, "second": 2}
            expected = [
                "First positioned highlight.",
                "Second positioned highlight.",
                "Built a multilingual search service.",
                "Built a public API.",
            ]

            def experience_bullets() -> list[str]:
                source = assemble_profile_markdown(role_profile_from_data(role, main, jobs))
                experience = source[source.index("## Professional Experience") :]
                return sorted((text for text in expected if text in experience), key=experience.index)

            self.assertEqual(experience_bullets(), expected)

            role["pages"][0]["highlights"] = [{"source": "job", "job_id": "recent-job", "id": "first"}]
            self.assertEqual(experience_bullets(), expected[1:])

    def test_compact_example_replaces_earlier_jobs_with_summary(self):
        """Summarize earlier jobs while keeping their education section."""
        source = assemble_profile_markdown(load_role_profile(EXAMPLE_PROFILE), compact=True)

        self.assertIn("### Earlier Experience", source)
        self.assertIn("Software Engineer at Bright Studio (2017–2019)", source)
        self.assertNotIn("## Earlier Experience\n\n<section", source)
        self.assertNotIn("improved its performance under heavy workloads", source)
        self.assertLess(source.index("### Earlier Experience"), source.index("BSc in Computer Science"))

    def test_compact_requires_earlier_experience_summary(self):
        """Report a clear error when the candidate has no compact summary."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)

            with self.assertRaisesRegex(InputError, "requires 'compact_earlier_experience'"):
                generate_profile_pdf(write_fixture(root), root / "cv.pdf", compact=True)

    def test_cli_compact_adds_suffix_to_default_output(self):
        """Keep the compact PDF separate from the full PDF by default."""
        with tempfile.TemporaryDirectory() as temp_dir:
            example = Path(temp_dir) / "examples" / "role_profile"
            shutil.copytree(EXAMPLE_PROFILE.parents[1], example)
            profile = example / "roles" / "general.json"
            data = json.loads(profile.read_text(encoding="utf-8"))
            del data["stylesheet"]
            profile.write_text(json.dumps(data), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-m", "cv_generator.cli", "--profile", str(profile), "--compact"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(profile.with_name("general-compact.pdf").is_file())
            self.assertFalse(profile.with_suffix(".pdf").exists())

    def test_cli_compact_requires_profile(self):
        """Reject compact mode for a plain Markdown CV."""
        result = subprocess.run(
            [sys.executable, "-m", "cv_generator.cli", "examples/sample_cv.md", "--compact"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 2)
        self.assertIn("--compact requires --profile", result.stderr)

    def test_cli_defaults_profile_output_to_profile_stem(self):
        """Use the profile filename for the default generated PDF path."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            profile = write_fixture(root)
            result = subprocess.run(
                [sys.executable, "-m", "cv_generator.cli", "--profile", str(profile)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(profile.with_suffix(".pdf").is_file())


def fixture_data(root: Path) -> tuple[dict, dict, dict[str, dict]]:
    """Return the fixture's role, main and job records as data, as a database would hold them."""
    role = json.loads(write_fixture(root).read_text(encoding="utf-8"))
    main = json.loads((root / "main.json").read_text(encoding="utf-8"))
    jobs = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in (root / "jobs").glob("*.json")}
    return role, main, jobs


class ProfileDataTests(unittest.TestCase):
    def test_data_profile_assembles_like_the_files(self):
        """Records held in memory give the same Markdown as the same records in files."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            role, main, jobs = fixture_data(root)

            from_data = role_profile_from_data(role, main, jobs)

            self.assertEqual(
                assemble_profile_markdown(from_data), assemble_profile_markdown(load_role_profile(root / "role.json"))
            )
            self.assertIsNone(from_data.main_path)

    def test_data_profile_rejects_unknown_bullet_point(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            role, main, jobs = fixture_data(Path(temp_dir))
            role["pages"][1]["jobs"][0]["bullet_points"] = ["missing"]

            with self.assertRaisesRegex(ProfileError, "Unknown bullet point ID 'missing'"):
                role_profile_from_data(role, main, jobs)

    def test_data_profile_rejects_invalid_job_id_and_candidate(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            role, main, jobs = fixture_data(Path(temp_dir))

            with self.assertRaisesRegex(ProfileError, "Invalid job ID"):
                role_profile_from_data(role, main, {"../escape": jobs["recent-job"]})
            del main["candidate"]["headline"]
            with self.assertRaisesRegex(ProfileError, "'headline' in main candidate file data"):
                role_profile_from_data(role, main, jobs)

    def test_renders_pdf_bytes_with_a_bundled_stylesheet(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            role, main, jobs = fixture_data(Path(temp_dir))
            profile = role_profile_from_data(role, main, jobs, BUNDLED_STYLESHEETS["portfolio-green"])

            pdf, warnings = render_role_pdf(profile)

            self.assertTrue(pdf.startswith(b"%PDF"))
            self.assertEqual(warnings, [])
            self.assertEqual(set(BUNDLED_STYLESHEETS), {"portfolio", "portfolio-green"})

    def test_in_memory_rendering_loads_no_outside_resources(self):
        """An image or file reference in profile text is refused, not read."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            secret = root / "secret.svg"
            secret.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>', encoding="utf-8")
            role, main, jobs = fixture_data(root)
            jobs["recent-job"]["bullet_points"][0][
                "text"
            ] = f'Built it. <img src="{secret.as_uri()}"> ![x](https://example.com/x.png)'

            with self.assertLogs("weasyprint", "ERROR") as logs:
                pdf, _ = render_role_pdf(role_profile_from_data(role, main, jobs))

            self.assertTrue(pdf.startswith(b"%PDF"))
            refused = "\n".join(logs.output)
            self.assertIn("External resources are not loaded: " + secret.as_uri(), refused)
            self.assertIn("External resources are not loaded: https://example.com/x.png", refused)


if __name__ == "__main__":
    unittest.main()
