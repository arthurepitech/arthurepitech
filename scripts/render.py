#!/usr/bin/env python3
"""Writes the project sections of README.md from projects.toml.

    python3 scripts/render.py            rewrites README.md
    python3 scripts/render.py --check    fails if README.md is not what projects.toml gives
    python3 scripts/render.py --summary  projects and live sites per year of study
    python3 scripts/render.py --links    every repository is public and every demo answers

Standard library only (Python 3.11 or later, for tomllib).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "projects.toml"
README = ROOT / "README.md"
START = "<!-- projects:start -->"
END = "<!-- projects:end -->"

KINDS = ("school", "personal")
YEAR_KEYS = {"number", "start", "focus", "note"}
PROJECT_KEYS = {"name", "kind", "year", "summary", "repo", "demo", "demo_note", "date", "links"}
LINK_KEYS = {"label", "url"}
REPO = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")
DEMO = re.compile(r"https://[a-z0-9.-]+(/\S*)?")
DATE = re.compile(r"(\d{4})-(0[1-9]|1[0-2])")
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
SEPTEMBER = 9


class DataError(ValueError):
    """projects.toml does not describe the projects the way this script expects."""


@dataclass(frozen=True)
class Year:
    number: int
    start: int  # the calendar year it starts in, in September
    focus: str
    note: str  # shown instead of a table when the year has no school project

    @property
    def title(self) -> str:
        return f"Year {self.number} ({self.start} to {self.start + 1})"

    @property
    def anchor(self) -> str:
        """The id GitHub gives the year's heading."""
        return re.sub(r"[^a-z0-9 -]", "", self.title.lower()).replace(" ", "-")

    def holds(self, year: int, month: int) -> bool:
        """Whether a month falls in this year of study, from September to August."""
        return (year, month) >= (self.start, SEPTEMBER) and (year, month) < (self.start + 1, SEPTEMBER)


@dataclass(frozen=True)
class Project:
    name: str
    kind: str
    year: int
    summary: str
    repo: str  # owner/name of the public code, empty when the code is private
    demo: str  # address of the live site, empty when there is none
    date: str  # YYYY-MM it started, empty when unknown
    demo_note: str = ""  # what a visitor should know before opening the site, shown under its link
    links: tuple[tuple[str, str], ...] = ()  # (label, url) pages shown under the code, a project board

    @property
    def code_link(self) -> str:
        code = f"[GitHub](https://github.com/{self.repo})" if self.repo else "Private, not accessible"
        return "<br>".join([code, *(f"[{label}]({url})" for label, url in self.links)])

    @property
    def demo_link(self) -> str:
        if not self.demo:
            return ""
        shown = self.demo.removeprefix("https://").rstrip("/")
        note = f"<br>*{self.demo_note}*" if self.demo_note else ""
        return f"[{shown}]({self.demo}){note}"

    @property
    def started(self) -> str:
        year, month = self.date.split("-")
        return f"{MONTHS[int(month) - 1]} {year}"


@dataclass(frozen=True)
class Count:
    school: int
    personal: int
    demos: int


def text(entry: dict[str, object], key: str, where: str, *, required: bool = True) -> str:
    value = entry.get(key, "")
    if not isinstance(value, str):
        raise DataError(f"{where}: {key} must be a string")
    value = value.strip()
    if required and not value:
        raise DataError(f"{where}: {key} is missing")
    if "|" in value or "\n" in value:
        raise DataError(f"{where}: {key} must fit in one table cell (no | and no line break)")
    return value


def number(entry: dict[str, object], key: str, where: str) -> int:
    value = entry.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise DataError(f"{where}: {key} must be a whole number")
    return value


def known_keys(entry: dict[str, object], allowed: set[str], where: str) -> None:
    unknown = sorted(set(entry) - allowed)
    if unknown:
        raise DataError(f"{where}: unknown field {', '.join(unknown)}")


def year_from(entry: dict[str, object], index: int) -> Year:
    where = f"year {index + 1}"
    known_keys(entry, YEAR_KEYS, where)
    return Year(
        number=number(entry, "number", where),
        start=number(entry, "start", where),
        focus=text(entry, "focus", where),
        note=text(entry, "note", where, required=False),
    )


def links_from(entry: dict[str, object], where: str) -> tuple[tuple[str, str], ...]:
    value = entry.get("links", [])
    if not isinstance(value, list):
        raise DataError(f"{where}: links must be a list of {{ label, url }}")
    links = []
    for link in value:
        if not isinstance(link, dict):
            raise DataError(f"{where}: links must be a list of {{ label, url }}")
        known_keys(link, LINK_KEYS, f"{where}, link")
        label, url = text(link, "label", where), text(link, "url", where)
        if not DEMO.fullmatch(url):
            raise DataError(f"{where}: the link {label} must be an https address")
        links.append((label, url))
    return tuple(links)


def project_from(entry: dict[str, object], years: list[Year]) -> Project:
    where = f"project {entry.get('name', '?')}"
    known_keys(entry, PROJECT_KEYS, where)
    project = Project(
        name=text(entry, "name", where),
        kind=text(entry, "kind", where),
        year=number(entry, "year", where),
        summary=text(entry, "summary", where),
        repo=text(entry, "repo", where, required=False),
        demo=text(entry, "demo", where, required=False),
        date=text(entry, "date", where, required=False),
        demo_note=text(entry, "demo_note", where, required=False),
        links=links_from(entry, where),
    )
    check_project(project, years, where)
    return project


def check_project(project: Project, years: list[Year], where: str) -> None:
    if project.kind not in KINDS:
        raise DataError(f"{where}: kind must be one of {', '.join(KINDS)}")
    if not 1 <= project.year <= len(years):
        raise DataError(f"{where}: year must be between 1 and {len(years)}")
    if not project.summary.endswith("."):
        raise DataError(f"{where}: the summary is one sentence ending with a full stop")
    if not project.repo and not project.demo:
        raise DataError(f"{where}: a project is listed for its public code, its demo, or both")
    if project.repo and not REPO.fullmatch(project.repo):
        raise DataError(f"{where}: repo must be owner/name")
    if project.demo and not DEMO.fullmatch(project.demo):
        raise DataError(f"{where}: demo must be an https address")
    if project.demo_note and not project.demo:
        raise DataError(f"{where}: demo_note goes with a demo")
    if project.date:
        match = DATE.fullmatch(project.date)
        if not match:
            raise DataError(f"{where}: date must be YYYY-MM")
        year = years[project.year - 1]
        if not year.holds(int(match[1]), int(match[2])):
            raise DataError(f"{where}: {project.date} is not in {year.title}")


def load(source: str) -> tuple[list[Year], list[Project]]:
    """The years and projects of a projects.toml, checked."""
    try:
        data = tomllib.loads(source)
    except tomllib.TOMLDecodeError as error:
        raise DataError(f"projects.toml: {error}") from error
    years = [year_from(entry, index) for index, entry in enumerate(data.get("year", []))]
    numbers = [year.number for year in years]
    if not years or numbers != list(range(1, len(years) + 1)):
        raise DataError(f"years must be numbered 1, 2, 3 and so on, in order, not {numbers}")
    projects = [project_from(entry, years) for entry in data.get("project", [])]
    names = [project.name for project in projects]
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise DataError(f"listed twice: {', '.join(repeated)}")
    return years, projects


def count(projects: list[Project]) -> Count:
    return Count(
        school=sum(project.kind == "school" for project in projects),
        personal=sum(project.kind == "personal" for project in projects),
        demos=sum(bool(project.demo) for project in projects),
    )


def in_year(projects: list[Project], year: Year) -> list[Project]:
    return [project for project in projects if project.year == year.number]


def glance(years: list[Year], projects: list[Project]) -> str:
    rows = [
        "| Year of study | School projects | Personal projects | Live sites |",
        "| --- | ---: | ---: | ---: |",
    ]
    for year in years:
        c = count(in_year(projects, year))
        rows.append(f"| [{year.title}](#{year.anchor}) | {c.school} | {c.personal} | {c.demos} |")
    total = count(projects)
    rows.append(f"| **Total** | **{total.school}** | **{total.personal}** | **{total.demos}** |")
    return "### At a glance\n\n" + "\n".join(rows)


def year_section(year: Year, school: list[Project]) -> str:
    heading = f"### {year.title}\n\n"
    if not school:
        return heading + (year.note or year.focus)
    rows = ["| Project | What it is | Code | Live site |", "| --- | --- | --- | --- |"]
    rows += [f"| **{p.name}** | {p.summary} | {p.code_link} | {p.demo_link} |" for p in school]
    return heading + f"*{year.focus}*\n\n" + "\n".join(rows)


def personal_section(personal: list[Project]) -> str:
    rows = ["| Project | Started | What it is | Code | Live site |", "| --- | --- | --- | --- | --- |"]
    ordered = sorted(personal, key=lambda project: project.date, reverse=True)
    rows += [
        f"| **{p.name}** | {p.started if p.date else ''} | {p.summary} | {p.code_link} | {p.demo_link} |"
        for p in ordered
    ]
    return "### Personal projects\n\n" + "\n".join(rows)


def render(years: list[Year], projects: list[Project]) -> str:
    """The Markdown that goes between the README's markers."""
    school = [project for project in projects if project.kind == "school"]
    personal = [project for project in projects if project.kind == "personal"]
    parts = [glance(years, projects)]
    parts += [year_section(year, in_year(school, year)) for year in years]
    if personal:
        parts.append(personal_section(personal))
    return "\n\n".join(parts)


def replace_block(readme: str, block: str) -> str:
    """README with BLOCK between its markers, which must appear once each, in order."""
    if readme.count(START) != 1 or readme.count(END) != 1 or readme.index(START) > readme.index(END):
        raise DataError(f"README.md must hold {START} then {END}, once each")
    before = readme[: readme.index(START) + len(START)]
    after = readme[readme.index(END) :]
    return f"{before}\n{block}\n{after}"


def sites(count: int) -> str:
    return f"{count} live site" + ("" if count == 1 else "s")


def summary(years: list[Year], projects: list[Project]) -> str:
    lines = []
    for year in years:
        c = count(in_year(projects, year))
        empty = "  <- nothing online" if c.school + c.personal == 0 else ""
        lines.append(f"{year.title}: {c.school} school, {c.personal} personal, {sites(c.demos)}{empty}")
    total = count(projects)
    lines.append(f"Total: {total.school} school, {total.personal} personal, {sites(total.demos)}")
    return "\n".join(lines)


def get_once(request: urllib.request.Request) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:  # an answer, only not a 200
        return error.code, b""


def fetch(url: str, headers: dict[str, str]) -> tuple[int, bytes]:
    """Status and body of a GET; a network error is tried again twice before it is raised."""
    request = urllib.request.Request(url, headers={"User-Agent": "profile-link-check", **headers})
    for _ in range(2):
        try:
            return get_once(request)
        except (urllib.error.URLError, TimeoutError):
            time.sleep(5)
    return get_once(request)


Getter = Callable[[str, dict[str, str]], tuple[int, bytes]]


def answer(get: Getter, url: str, headers: dict[str, str]) -> tuple[int, bytes] | str:
    """The status and body at URL, or why nothing answered."""
    try:
        return get(url, headers)
    except (urllib.error.URLError, TimeoutError) as error:
        return f"unreachable ({getattr(error, 'reason', error)})"


def link_problems(projects: list[Project], get: Getter) -> list[str]:
    token = os.environ.get("GITHUB_TOKEN", "")
    api = {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {token}"} if token else {})}
    problems = []
    for project in projects:
        if project.repo:
            reply = answer(get, f"https://api.github.com/repos/{project.repo}", api)
            if isinstance(reply, str):
                problems.append(f"{project.name}: {project.repo} {reply}")
            elif reply[0] != 200 or json.loads(reply[1]).get("private", True):
                problems.append(f"{project.name}: {project.repo} is not a public repository ({reply[0]})")
        for url in [project.demo] * bool(project.demo) + [url for _, url in project.links]:
            reply = answer(get, url, {})
            why = reply if isinstance(reply, str) else f"answered {reply[0]}"
            if isinstance(reply, str) or reply[0] != 200:
                problems.append(f"{project.name}: {url} {why}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="fail if README.md is out of date")
    mode.add_argument("--summary", action="store_true", help="projects and live sites per year of study")
    mode.add_argument("--links", action="store_true", help="check every repository and demo")
    args = parser.parse_args()
    try:
        years, projects = load(DATA.read_text(encoding="utf-8"))
        if args.summary:
            print(summary(years, projects))
            return 0
        if args.links:
            problems = link_problems(projects, fetch)
            print("\n".join(problems) or f"{len(projects)} projects: every repository and demo answers")
            return 1 if problems else 0
        current = README.read_text(encoding="utf-8")
        wanted = replace_block(current, render(years, projects))
        if args.check:
            if current != wanted:
                print("README.md is out of date: run python3 scripts/render.py", file=sys.stderr)
                return 1
            return 0
        README.write_text(wanted, encoding="utf-8")
        return 0
    except DataError as error:
        print(f"render.py: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
