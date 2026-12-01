"""Read and classify the Gradle JUnit results shared by CI and Telegram."""

import re
import xml.etree.ElementTree as ET
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path


UI_SCENARIOS = {
    "tests.SearchTests.successfulSearchTest": "Успешный поиск на GitHub",
    "tests.SearchTests.repositorySearchTest": "Поиск и открытие конкретного репозитория",
    "tests.SearchTests.emptySearchResultsTest": "Проверка пустой выдачи поиска",
}
EXPECTED_CASES = {(full_name.rsplit(".", 1)[0], name) for full_name, name in UI_SCENARIOS.items()}

ASSERTION_TYPES = {
    "com.codeborne.selenide.ex.ConditionNotMetError",
    "com.codeborne.selenide.ex.ElementNotFound",
    "com.codeborne.selenide.ex.ElementShould",
    "com.codeborne.selenide.ex.ElementShouldNot",
    "com.codeborne.selenide.ex.ListSizeMismatch",
    "org.opentest4j.AssertionFailedError",
    "java.lang.AssertionError",
}
# Selenide can attach ordinary lookup failures to an assertion after polling.
ASSERTION_CAUSES = ASSERTION_TYPES | {
    "java.lang.IndexOutOfBoundsException",
    "org.openqa.selenium.NoSuchElementException",
    "org.openqa.selenium.StaleElementReferenceException",
}
WEBDRIVER_TYPES = {
    "org.openqa.selenium.SessionNotCreatedException",
    "org.openqa.selenium.NoSuchSessionException",
    "org.openqa.selenium.TimeoutException",
    "org.openqa.selenium.remote.UnreachableBrowserException",
    "org.openqa.selenium.WebDriverException",
}
# The Java stack trace has qualified names. Selenide's message may repeat a short name.
JAVA_CAUSE = re.compile(r"^[ \t]*Caused by: ([\w$]+(?:\.[\w$]+)+)(?=[:\s]|$)", re.MULTILINE)
FAILURE_PRIORITY = ("webdriver", "execution", "assertion")
COUNT_KEYS = {"passed": "passed", "assertion": "failed", "webdriver": "errors",
              "execution": "errors", "skipped": "skipped"}


def primary_cause(outcomes: Collection[str | None]) -> str | None:
    return next((cause for cause in FAILURE_PRIORITY if cause in outcomes), None)


@dataclass(frozen=True)
class TestCase:
    classname: str | None
    name: str | None
    outcome: str
    skipped: bool


@dataclass
class JUnitResults:
    cases: list[TestCase]
    publishable_files: list[Path]
    invalid_files: dict[Path, str]
    empty_files: list[Path]

    @property
    def cause(self) -> str | None:
        return primary_cause({case.outcome for case in self.cases})

    @property
    def counts(self) -> dict[str, int]:
        counts = {"tests": len(self.cases), "passed": 0, "failed": 0, "errors": 0, "skipped": 0}
        for case in self.cases:
            counts[COUNT_KEYS[case.outcome]] += 1
        return counts

    @property
    def complete_ui_suite(self) -> bool:
        identities = {(case.classname, case.name) for case in self.cases}
        return (not self.invalid_files and not self.empty_files
                and len(self.cases) == len(EXPECTED_CASES) and identities == EXPECTED_CASES)


def testcase_cause(case: ET.Element) -> str | None:
    causes = set()
    for failure in case:
        if failure.tag not in ("failure", "error"):
            continue
        failure_type = failure.get("type", "")
        nested_types = set(JAVA_CAUSE.findall(failure.text or ""))
        if failure_type in WEBDRIVER_TYPES or nested_types & WEBDRIVER_TYPES:
            causes.add("webdriver")
        elif failure_type in ASSERTION_TYPES and nested_types <= ASSERTION_CAUSES:
            causes.add("assertion")
        else:
            causes.add("execution")
    return primary_cause(causes)


def read_junit_files(paths: Iterable[Path]) -> JUnitResults:
    results = JUnitResults([], [], {}, [])
    for path in paths:
        try:
            root = ET.parse(path).getroot()
        except (OSError, ET.ParseError, ValueError):
            results.invalid_files[path] = "Не удалось прочитать JUnit XML"
            continue
        if root.tag not in ("testsuite", "testsuites"):
            results.invalid_files[path] = "Неизвестный формат JUnit XML"
            continue
        cases = []
        for case in root.iter("testcase"):
            skipped = case.find("skipped") is not None
            outcome = testcase_cause(case) or ("skipped" if skipped else "passed")
            cases.append(TestCase(case.get("classname"), case.get("name"), outcome, skipped))
        if cases:
            results.publishable_files.append(path)
            results.cases.extend(cases)
        else:
            results.empty_files.append(path)
    return results
