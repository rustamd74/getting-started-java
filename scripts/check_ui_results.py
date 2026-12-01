"""Validate UI test results and select input for Allure Report."""

import argparse
import json
import os
import shutil
import tempfile
from pathlib import Path

from junit_results import UI_SCENARIOS, read_junit_files

parser = argparse.ArgumentParser()
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--jenkins-exit", type=int)
mode.add_argument("--jenkins-recover", action="store_true")
args = parser.parse_args()
jenkins = args.jenkins_exit is not None or args.jenkins_recover
output_path = Path("build/ci/results" if jenkins else os.environ["GITHUB_OUTPUT"])
temp_dir = "build/ci" if jenkins else os.environ["RUNNER_TEMP"]

junit = sorted(Path("build/test-results/test").glob("TEST-*.xml"))
junit_results = read_junit_files(junit)
test_cause = junit_results.cause
for path, problem in junit_results.invalid_files.items():
    print(f"Непригодный JUnit XML {path.name}: {problem}")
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
        # The workflow uses this existing flag to archive the original XML files.
        print(f"junit={str(bool(junit)).lower()}", file=output)
    if results:
        report_input = allure_dir
        if invalid:
            report_input = Path(tempfile.mkdtemp(prefix="allure-valid-", dir=temp_dir))
            shutil.copytree(allure_dir, report_input, dirs_exist_ok=True,
                            ignore=lambda directory, names: invalid if Path(directory) == allure_dir else ())
        print(f"report_input={report_input}", file=output)

if jenkins:
    junit_manifest = Path("build/ci/junit-files")
    if junit_results.publishable_files:
        paths = ",".join(path.as_posix() for path in junit_results.publishable_files)
        junit_manifest.write_text(paths, encoding="utf-8")
    else:
        junit_manifest.unlink(missing_ok=True)
    cause_file = Path("build/ci/test-cause")
    if test_cause and not args.jenkins_recover:
        cause_file.write_text(test_cause, encoding="utf-8")
    else:
        cause_file.unlink(missing_ok=True)
    if args.jenkins_recover:
        raise SystemExit(0)

counts = junit_results.counts
print(f"JUnit: tests={counts['tests']}, "
      f"{{'failure': {counts['failed']}, 'error': {counts['errors']}, 'skipped': {counts['skipped']}}}")
if test_cause == "webdriver":
    raise SystemExit("Обнаружена инфраструктурная ошибка WebDriver.")
if test_cause == "execution":
    raise SystemExit("Обнаружена ошибка выполнения теста.")

if not junit:
    log = Path(temp_dir, "ui-tests-gradle.log")
    if (not jenkins and log.is_file()
            and "No tests were discovered" in log.read_text(encoding="utf-8", errors="replace")):
        raise SystemExit("Gradle не обнаружил тесты.")
    raise SystemExit("Отсутствуют результаты JUnit XML.")
if junit_results.invalid_files or junit_results.empty_files:
    raise SystemExit("Обнаружен непригодный или пустой JUnit XML.")
if not junit_results.complete_ui_suite or any(case.skipped for case in junit_results.cases):
    raise SystemExit("JUnit XML не содержит полный набор выполненных сценариев.")

if len(allure) != len(UI_SCENARIOS) or invalid:
    raise SystemExit("Неполный или некорректный набор результатов Allure.")
if len({result["uuid"] for result in results}) != len(UI_SCENARIOS):
    raise SystemExit("Обнаружены дубликаты UUID результатов Allure.")
failed_names = {case.name for case in junit_results.cases if case.outcome == "assertion"}
expected_statuses = {full_name: "failed" if name in failed_names else "passed"
                     for full_name, name in UI_SCENARIOS.items()}
if {result["fullName"]: result["status"] for result in results} != expected_statuses:
    raise SystemExit("Статусы или состав сценариев в JUnit и Allure не совпадают.")

if not jenkins:
    if failed_names:
        raise SystemExit("UI-тесты завершились с падениями тестовых проверок.")
    if os.environ["TEST_OUTCOME"] != "success":
        raise SystemExit("Gradle завершился с ошибкой при успешных результатах JUnit.")
    print("Все три UI-теста прошли.")
    raise SystemExit(0)

if bool(failed_names) != (args.jenkins_exit != 0):
    raise SystemExit("Код завершения Gradle не соответствует результатам тестов.")
if failed_names:
    log = Path("build/ci/ui-tests-gradle.log").read_text(encoding="utf-8", errors="replace")
    if (args.jenkins_exit != 1 or log.count("* What went wrong:") != 1
            or "Execution failed for task ':test'." not in log
            or "There were failing tests." not in log):
        raise SystemExit("Gradle не подтвердил, что единственная причина сбоя — падение тестов.")
print(f"Проверено сценариев: {counts['tests']}.")
raise SystemExit(10 if failed_names else 0)
