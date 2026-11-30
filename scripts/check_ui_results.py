"""Validate UI test results and select input for Allure Report."""

import argparse
import json
import os
import shutil
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

parser = argparse.ArgumentParser()
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--jenkins-exit", type=int)
mode.add_argument("--jenkins-recover", action="store_true")
args = parser.parse_args()
jenkins = args.jenkins_exit is not None or args.jenkins_recover
output_path = Path("build/ci/results" if jenkins else os.environ["GITHUB_OUTPUT"])
temp_dir = "build/ci" if jenkins else os.environ["RUNNER_TEMP"]

expected = {
    "tests.SearchTests.successfulSearchTest": "Успешный поиск на GitHub",
    "tests.SearchTests.repositorySearchTest": "Поиск и открытие конкретного репозитория",
    "tests.SearchTests.emptySearchResultsTest": "Проверка пустой выдачи поиска",
}
junit = list(Path("build/test-results/test").glob("TEST-*.xml"))
allure_dir = Path("build/allure-results")
allure = list(allure_dir.glob("*-result.json"))
results = []
invalid = set()

def reject_constant(value):
    raise ValueError(f"Недопустимая JSON-константа: {value}")

for path in allure:
    try:
        result = json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant)
        if not isinstance(result, dict) or any(
            not isinstance(result.get(key), str) or not result[key].strip()
            for key in ("uuid", "fullName", "status")
        ) or result["status"] not in ("passed", "failed", "broken", "skipped", "unknown"):
            raise ValueError("некорректные поля uuid, fullName или status")
    except (OSError, ValueError) as error:
        invalid.add(path.name)
        print(f"Непригодный Allure result {path.name}: {error}")
    else:
        results.append(result)

with output_path.open("w" if jenkins else "a", encoding="utf-8") as output:
    if not jenkins:
        print(f"junit={str(bool(junit)).lower()}", file=output)
    if results:
        report_input = allure_dir
        if invalid:
            report_input = Path(tempfile.mkdtemp(prefix="allure-valid-", dir=temp_dir))
            shutil.copytree(allure_dir, report_input, dirs_exist_ok=True,
                            ignore=lambda directory, names: invalid if Path(directory) == allure_dir else ())
        print(f"report_input={report_input}", file=output)

if jenkins:
    cases = []
    valid_junit = []
    for path in junit:
        try:
            root = ET.parse(path).getroot()
            if root.tag not in ("testsuite", "testsuites"):
                raise ValueError("неизвестный формат JUnit XML")
        except (OSError, ET.ParseError, ValueError) as error:
            print(f"Непригодный JUnit XML {path.name}: {error}")
            continue
        file_cases = list(root.iter("testcase"))
        if file_cases:
            valid_junit.append(path.as_posix())
            cases.extend(file_cases)

    if valid_junit:
        Path("build/ci/junit-files").write_text(",".join(valid_junit), encoding="utf-8")
    if args.jenkins_recover:
        raise SystemExit(0)
    assertion_types = {
        "com.codeborne.selenide.ex.ElementShould", "com.codeborne.selenide.ex.ElementShouldNot",
        "org.opentest4j.AssertionFailedError", "java.lang.AssertionError",
    }
    webdriver_types = {
        "org.openqa.selenium.SessionNotCreatedException", "org.openqa.selenium.NoSuchSessionException",
        "org.openqa.selenium.remote.UnreachableBrowserException", "org.openqa.selenium.WebDriverException",
    }
    failures = {
        case.get("name"): failure.get("type", "")
        for case in cases for failure in case
        if failure.tag in ("failure", "error")
    }
    failure_types = set(failures.values())
    if failure_types & webdriver_types:
        Path("build/ci/test-cause").write_text("webdriver", encoding="utf-8")
        raise SystemExit("Обнаружена инфраструктурная ошибка WebDriver.")
    if failure_types & assertion_types:
        Path("build/ci/test-cause").write_text("assertion", encoding="utf-8")
    if len(valid_junit) != len(junit):
        raise SystemExit("Обнаружен непригодный или пустой JUnit XML.")

    expected_junit = {("tests.SearchTests", name) for name in expected.values()}
    identities = {(case.get("classname"), case.get("name")) for case in cases}
    if len(cases) != len(expected) or identities != expected_junit or any(
        case.find("skipped") is not None for case in cases
    ):
        raise SystemExit("JUnit XML отсутствует или не содержит полный набор выполненных сценариев.")
    if failure_types - assertion_types:
        raise SystemExit("Обнаружена ошибка выполнения теста.")
    expected_statuses = {
        full_name: "failed" if name in failures else "passed"
        for full_name, name in expected.items()
    }
    if len(allure) != len(expected) or invalid or len({result["uuid"] for result in results}) != len(expected):
        raise SystemExit("Неполный или некорректный набор результатов Allure.")
    if {result["fullName"]: result["status"] for result in results} != expected_statuses:
        raise SystemExit("Статусы или состав сценариев в JUnit и Allure не совпадают.")
    failed = "failed" in expected_statuses.values()
    if failed != (args.jenkins_exit != 0):
        raise SystemExit("Код завершения Gradle не соответствует результатам тестов.")
    if failed:
        log = Path("build/ci/ui-tests-gradle.log").read_text(encoding="utf-8", errors="replace")
        if (args.jenkins_exit != 1 or log.count("* What went wrong:") != 1
                or "Execution failed for task ':test'." not in log
                or "There were failing tests." not in log):
            raise SystemExit("Gradle не подтвердил, что единственная причина сбоя — падение тестов.")
    print(f"Проверено сценариев: {len(cases)}.")
    raise SystemExit(10 if failed else 0)

if not junit:
    log = Path(os.environ["RUNNER_TEMP"], "ui-tests-gradle.log").read_text(errors="replace")
    if "No tests were discovered" in log:
        raise SystemExit("Gradle не обнаружил тесты.")
    raise SystemExit("Отсутствуют результаты JUnit XML.")

cases = [case for path in junit for case in ET.parse(path).iter("testcase")]
if not cases:
    raise SystemExit("В JUnit XML обнаружено 0 тестов.")
counts = {kind: sum(case.find(kind) is not None for case in cases)
          for kind in ("failure", "error", "skipped")}
print(f"JUnit: tests={len(cases)}, {counts}")
if counts["failure"] or counts["error"]:
    raise SystemExit("UI-тесты завершились с падениями или ошибками.")
if len(cases) != 3 or counts["skipped"]:
    raise SystemExit("Ожидалось ровно три выполненных теста без пропусков.")
expected_junit = {("tests.SearchTests", name) for name in expected.values()}
if {(case.get("classname"), case.get("name")) for case in cases} != expected_junit:
    raise SystemExit("JUnit XML не соответствует трём ожидаемым сценариям.")
if os.environ["TEST_OUTCOME"] != "success":
    raise SystemExit("Gradle завершился с ошибкой при успешных результатах JUnit.")
if len(allure) != 3 or invalid:
    raise SystemExit(f"Ожидалось три корректных Allure result JSON, найдено {len(allure)}, "
                     f"непригодных: {len(invalid)}.")
if len({result["uuid"] for result in results}) != 3:
    raise SystemExit("Обнаружены дубликаты UUID результатов Allure.")
if {result["fullName"] for result in results} != expected.keys():
    raise SystemExit("Allure result JSON не соответствует трём ожидаемым сценариям.")
if any(result["status"] != "passed" for result in results):
    raise SystemExit("У каждого результата Allure ожидается статус passed.")
print("Все три UI-теста прошли.")
