"""Tests of scripts/render.py: the checks of projects.toml, the Markdown it writes, the link check."""

import json
import subprocess
import sys
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import render  # scripts/ is not a package: imported from its folder

YEARS = """
[[year]]
number = 1
start = 2022
focus = "C."

[[year]]
number = 2
start = 2023
focus = "Abroad."
note = "Exchange year."
"""

PROJECT = """
[[project]]
name = "my_printf"
kind = "school"
year = 1
repo = "arthurepitech/my_printf"
demo = "https://printf.example.org"
summary = "printf in C."
"""


def data(*projects: str, years: str = YEARS) -> str:
    return years + "".join(projects)


def project(**fields: object) -> str:
    values = {"name": "p", "kind": "school", "year": 1, "repo": "o/p", "summary": "P."}
    values.update(fields)
    body = "".join(f"{key} = {json.dumps(value)}\n" for key, value in values.items() if value is not None)
    return "\n[[project]]\n" + body


class Load(unittest.TestCase):
    def test_a_valid_file_loads(self) -> None:
        years, projects = render.load(data(PROJECT))
        self.assertEqual([year.number for year in years], [1, 2])
        self.assertEqual(projects[0].demo, "https://printf.example.org")

    def refused(self, source: str, message: str) -> None:
        with self.assertRaisesRegex(render.DataError, message):
            render.load(source)

    def test_years_numbered_in_order(self) -> None:
        self.refused(YEARS.replace("number = 2", "number = 3"), "numbered 1, 2, 3")
        self.refused(PROJECT, "numbered 1, 2, 3")

    def test_unknown_field(self) -> None:
        self.refused(data(project(team=4)), "unknown field team")

    def test_kind_year_and_summary(self) -> None:
        self.refused(data(project(kind="club")), "kind must be one of")
        self.refused(data(project(year=3)), "year must be between 1 and 2")
        self.refused(data(project(year="1")), "year must be a whole number")
        self.refused(data(project(summary="No full stop")), "full stop")
        self.refused(data(project(summary="A | B.")), "one table cell")

    def test_a_project_needs_code_or_a_site(self) -> None:
        self.refused(data(project(repo=None)), "public code, its demo, or both")
        render.load(data(project(repo=None, demo="https://site.example.org")))

    def test_repo_and_demo_forms(self) -> None:
        self.refused(data(project(repo="https://github.com/o/p")), "owner/name")
        self.refused(data(project(demo="http://site.example.org")), "https address")

    def test_a_date_falls_in_its_year_of_study(self) -> None:
        render.load(data(project(date="2022-09")))
        render.load(data(project(date="2023-08")))
        self.refused(data(project(date="2022-08")), "not in Year 1")
        self.refused(data(project(date="2023-09")), "not in Year 1")
        self.refused(data(project(date="2023-13")), "YYYY-MM")

    def test_links_are_labelled_https_addresses(self) -> None:
        def board(url: str) -> str:
            return data(project()) + f'links = [{{ label = "Board", url = "{url}" }}]\n'

        render.load(board("https://github.com/orgs/o/projects/1"))
        self.refused(board("http://example.org"), "the link Board must be an https address")
        self.refused(data(project()) + 'links = "https://example.org"\n', "links must be a list")
        self.refused(
            data(project()) + 'links = [{ label = "B", url = "https://e.org", kind = "x" }]\n',
            "unknown field kind",
        )

    def test_a_note_needs_a_site(self) -> None:
        self.refused(data(project(demo_note="Rough design.")), "demo_note goes with a demo")

    def test_a_project_listed_twice(self) -> None:
        self.refused(data(project(), project()), "listed twice: p")

    def test_a_broken_file(self) -> None:
        self.refused("[[year]\n", "projects.toml")


class Render(unittest.TestCase):
    def setUp(self) -> None:
        self.years, _ = render.load(YEARS)

    def make(self, **fields: object) -> render.Project:
        values = {
            "name": "p",
            "kind": "school",
            "year": 1,
            "summary": "P.",
            "repo": "",
            "demo": "",
            "date": "",
        }
        values.update(fields)
        return render.Project(**values)  # type: ignore[arg-type]  # the fields of a test project

    def test_counts_per_year_and_in_total(self) -> None:
        projects = [
            self.make(name="a", repo="o/a", demo="https://a.example.org"),
            self.make(name="b", repo="o/b"),
            self.make(name="c", kind="personal", year=2, demo="https://c.example.org", date="2024-01"),
        ]
        table = render.glance(self.years, projects)
        self.assertIn("| [Year 1 (2022 to 2023)](#year-1-2022-to-2023) | 2 | 0 | 1 |", table)
        self.assertIn("| [Year 2 (2023 to 2024)](#year-2-2023-to-2024) | 0 | 1 | 1 |", table)
        self.assertIn("| **Total** | **2** | **1** | **2** |", table)

    def test_public_and_private_code(self) -> None:
        public = self.make(repo="o/p", demo="https://p.example.org/")
        private = self.make(demo="https://q.example.org")
        self.assertEqual(public.code_link, "[GitHub](https://github.com/o/p)")
        self.assertEqual(public.demo_link, "[p.example.org](https://p.example.org/)")
        self.assertEqual(private.code_link, "Private, not accessible")
        self.assertEqual(self.make(repo="o/p").demo_link, "")

    def test_links_under_the_code(self) -> None:
        board = self.make(repo="o/p", links=(("Project board", "https://github.com/orgs/o/projects/1"),))
        self.assertEqual(
            board.code_link,
            "[GitHub](https://github.com/o/p)<br>[Project board](https://github.com/orgs/o/projects/1)",
        )

    def test_a_note_under_the_site(self) -> None:
        noted = self.make(demo="https://p.example.org", demo_note="The design was not the goal.")
        self.assertEqual(
            noted.demo_link, "[p.example.org](https://p.example.org)<br>*The design was not the goal.*"
        )

    def test_a_year_without_school_project_shows_its_note(self) -> None:
        section = render.year_section(self.years[1], [])
        self.assertEqual(section, "### Year 2 (2023 to 2024)\n\nExchange year.")

    def test_a_year_with_projects_shows_its_focus_and_table(self) -> None:
        section = render.year_section(self.years[0], [self.make(repo="o/p")])
        self.assertIn("*C.*", section)
        self.assertIn("| **p** | P. | [GitHub](https://github.com/o/p) |  |", section)

    def test_personal_projects_newest_first(self) -> None:
        section = render.personal_section(
            [
                self.make(name="old", kind="personal", demo="https://o.example.org", date="2022-10"),
                self.make(name="new", kind="personal", demo="https://n.example.org", date="2023-02"),
            ]
        )
        self.assertLess(section.index("**new** | February 2023"), section.index("**old** | October 2022"))

    def test_summary_points_at_an_empty_year(self) -> None:
        text = render.summary(self.years, [self.make(repo="o/p")])
        self.assertIn("Year 1 (2022 to 2023): 1 school, 0 personal, 0 live sites\n", text)
        one = render.summary(self.years, [self.make(repo="o/p", demo="https://p.example.org")])
        self.assertIn("Year 1 (2022 to 2023): 1 school, 0 personal, 1 live site\n", one)
        self.assertIn("Year 2 (2023 to 2024): 0 school, 0 personal, 0 live sites  <- nothing online", text)


class Readme(unittest.TestCase):
    def test_the_block_goes_between_the_markers(self) -> None:
        readme = f"intro\n{render.START}\nold\n{render.END}\nend\n"
        self.assertEqual(
            render.replace_block(readme, "new"), f"intro\n{render.START}\nnew\n{render.END}\nend\n"
        )

    def test_markers_once_each_in_order(self) -> None:
        for broken in (
            "no markers",
            f"{render.END}\n{render.START}",
            f"{render.START}{render.START}{render.END}",
        ):
            with self.assertRaises(render.DataError):
                render.replace_block(broken, "x")

    def test_the_readme_is_up_to_date(self) -> None:
        years, projects = render.load(render.DATA.read_text(encoding="utf-8"))
        current = render.README.read_text(encoding="utf-8")
        self.assertEqual(
            current,
            render.replace_block(current, render.render(years, projects)),
            "run python3 scripts/render.py",
        )


class Links(unittest.TestCase):
    def test_private_repositories_and_failing_sites_are_reported(self) -> None:
        answers = {
            "https://api.github.com/repos/o/public": (200, b'{"private": false}'),
            "https://api.github.com/repos/o/hidden": (200, b'{"private": true}'),
            "https://api.github.com/repos/o/gone": (404, b""),
            "https://up.example.org": (200, b""),
            "https://down.example.org": (502, b""),
            "https://gone.example.org": (404, b""),
        }
        projects = [
            render.Project("a", "school", 1, "A.", "o/public", "https://up.example.org", ""),
            render.Project("b", "school", 1, "B.", "o/hidden", "", ""),
            render.Project("c", "school", 1, "C.", "o/gone", "https://down.example.org", ""),
            render.Project(
                "d", "school", 1, "D.", "o/public", "", "", links=(("Board", "https://gone.example.org"),)
            ),
        ]
        problems = render.link_problems(projects, lambda url, headers: answers[url])
        self.assertEqual(
            problems,
            [
                "b: o/hidden is not a public repository (200)",
                "c: o/gone is not a public repository (404)",
                "c: https://down.example.org answered 502",
                "d: https://gone.example.org answered 404",
            ],
        )

    def test_a_site_that_does_not_answer_is_reported(self) -> None:
        def get(url: str, headers: dict[str, str]) -> tuple[int, bytes]:
            if url.startswith("https://api.github.com/"):
                return 200, b'{"private": false}'
            raise urllib.error.URLError("no address")

        projects = [render.Project("a", "school", 1, "A.", "o/a", "https://a.example.org", "")]
        self.assertEqual(
            render.link_problems(projects, get), ["a: https://a.example.org unreachable (no address)"]
        )


class CommandLine(unittest.TestCase):
    """The script as CI runs it, on the real projects.toml and README.md."""

    def run_script(self, *args: str) -> subprocess.CompletedProcess[str]:
        script = Path(__file__).resolve().parent.parent / "scripts" / "render.py"
        return subprocess.run(
            [sys.executable, str(script), *args], capture_output=True, text=True, check=False
        )

    def test_check_passes_on_the_committed_readme(self) -> None:
        self.assertEqual(self.run_script("--check").returncode, 0)

    def test_summary_lists_every_year(self) -> None:
        result = self.run_script("--summary")
        self.assertEqual(result.returncode, 0)
        self.assertRegex(result.stdout, r"(?m)^Year 1 \(2022 to 2023\): \d+ school")
        self.assertRegex(result.stdout, r"(?m)^Total: \d+ school, \d+ personal, \d+ live sites$")


if __name__ == "__main__":
    unittest.main()
