import json
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


SCRIPT = Path(__file__).with_name("check_ui_results.py").resolve()
SCENARIOS = {
    "successfulSearchTest": "Успешный поиск на GitHub",
    "repositorySearchTest": "Поиск и открытие конкретного репозитория",
    "emptySearchResultsTest": "Проверка пустой выдачи поиска",
}


class CheckUiResultsTest(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.ci = self.root / "build/ci"
        self.allure = self.root / "build/allure-results"
        self.junit = self.root / "build/test-results/test/TEST-SearchTests.xml"
        for directory in (self.ci, self.allure, self.junit.parent):
            directory.mkdir(parents=True)
        suite = ET.Element("testsuite")
        self.cases = []
        self.results = []
        for index, (method, name) in enumerate(SCENARIOS.items()):
            self.cases.append(ET.SubElement(suite, "testcase", classname="tests.SearchTests", name=name))
            path = self.allure / f"{index}-result.json"
            path.write_text(json.dumps({
                "uuid": str(index), "fullName": f"tests.SearchTests.{method}", "status": "passed",
            }), encoding="utf-8")
            self.results.append(path)
        self.suite = ET.ElementTree(suite)
        self.suite.write(self.junit, encoding="utf-8")
        self.log = self.ci / "ui-tests-gradle.log"
        self.log.touch()

    def change_result(self, index, **fields):
        path = self.results[index]
        result = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps(result | fields), encoding="utf-8")

    def fail_test(self, failure_type, status):
        ET.SubElement(self.cases[0], "failure", type=failure_type)
        self.suite.write(self.junit, encoding="utf-8")
        self.change_result(0, status=status)
        self.log.write_text(
            "* What went wrong:\nExecution failed for task ':test'.\n> There were failing tests.\n",
            encoding="utf-8",
        )

    def check_gate(self, expected, *, jenkins=True, gradle=0, recover=False, diagnostic=None):
        args = ["--jenkins-recover"] if recover else ["--jenkins-exit", str(gradle)] if jenkins else []
        output = self.ci / ("results" if jenkins else "github-output")
        output.unlink(missing_ok=True)
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *args], cwd=self.root, capture_output=True,
            env=dict(os.environ, PYTHONUTF8="1", RUNNER_TEMP=str(self.ci), GITHUB_OUTPUT=str(output),
                     TEST_OUTCOME="failure" if gradle else "success"),
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        if diagnostic:
            self.assertIn(diagnostic, result.stderr)
        return dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())

    def test_success_in_both_modes(self):
        self.assertIn("report_input", self.check_gate(0))
        self.assertEqual(self.check_gate(0, jenkins=False)["junit"], "true")

    def test_assertion(self):
        for error in ("ElementShould", "ConditionNotMetError", "ListSizeMismatch", "ElementNotFound"):
            with self.subTest(error=error):
                self.cases[0][:] = []
                self.fail_test(f"com.codeborne.selenide.ex.{error}", "failed")
                self.check_gate(10, gradle=1)
                self.assertEqual((self.ci / "test-cause").read_text(), "assertion")
                self.check_gate(1, jenkins=False, gradle=1, diagnostic="падениями тестовых проверок")

    def test_webdriver_failure(self):
        self.fail_test("org.openqa.selenium.SessionNotCreatedException", "broken")
        self.check_gate(1, gradle=1)
        self.assertEqual((self.ci / "test-cause").read_text(), "webdriver")
        self.check_gate(1, jenkins=False, gradle=1, diagnostic="ошибка WebDriver")

    def test_multiple_failure_records_preserve_error_priority(self):
        for error_type, cause, diagnostic in (
            ("org.openqa.selenium.SessionNotCreatedException", "webdriver", "ошибка WebDriver"),
            ("example.UnknownException", "execution", "ошибка выполнения теста"),
        ):
            for reverse in (False, True):
                with self.subTest(error_type=error_type, reverse=reverse):
                    self.cases[0][:] = []
                    self.fail_test("com.codeborne.selenide.ex.ElementShould", "failed")
                    ET.SubElement(self.cases[0], "error", type=error_type)
                    if reverse:
                        self.cases[0][:] = list(reversed(self.cases[0]))
                    self.suite.write(self.junit, encoding="utf-8")
                    self.check_gate(1, gradle=1, diagnostic=diagnostic)
                    self.assertEqual((self.ci / "test-cause").read_text(), cause)
                    self.check_gate(1, jenkins=False, gradle=1, diagnostic=diagnostic)

    def test_wrapped_causes_preserve_failure_kind(self):
        for wrapper, nested, cause in (
            ("ConditionNotMetError", "org.openqa.selenium.NoSuchSessionException", "webdriver"),
            ("ConditionNotMetError", "org.openqa.selenium.TimeoutException", "webdriver"),
            ("ConditionNotMetError", "java.lang.IllegalStateException", "execution"),
            ("ListSizeMismatch", "org.openqa.selenium.TimeoutException", "webdriver"),
            ("ElementNotFound", "org.openqa.selenium.TimeoutException", "webdriver"),
            ("ElementNotFound", "org.openqa.selenium.InvalidSelectorException", "execution"),
            ("ElementNotFound", "java.lang.IllegalStateException", "execution"),
            ("ElementNotFound", "example.UnknownRuntimeException", "execution"),
            ("ElementNotFound", "org.openqa.selenium.NoSuchElementException", "assertion"),
            ("ElementNotFound", "org.openqa.selenium.StaleElementReferenceException", "assertion"),
            ("ElementNotFound", "java.lang.IndexOutOfBoundsException", "assertion"),
        ):
            with self.subTest(wrapper=wrapper, nested=nested):
                self.cases[0][:] = []
                self.fail_test(f"com.codeborne.selenide.ex.{wrapper}", "failed")
                short_name = nested.rsplit(".", 1)[-1]
                self.cases[0].find("failure").text = (
                    f"Caused by: {short_name}: detail\n\tat test.example(Test.java:1)\nCaused by: {nested}: detail"
                )
                self.suite.write(self.junit, encoding="utf-8")
                diagnostic = {"assertion": "падениями тестовых проверок", "webdriver": "ошибка WebDriver",
                              "execution": "ошибка выполнения теста"}[cause]
                self.check_gate(10 if cause == "assertion" else 1, gradle=1)
                self.assertEqual((self.ci / "test-cause").read_text(), cause)
                self.check_gate(1, jenkins=False, gradle=1, diagnostic=diagnostic)

    def test_no_results(self):
        self.junit.unlink()
        for path in self.results:
            path.unlink()
        self.assertNotIn("report_input", self.check_gate(1))
        self.assertEqual(self.check_gate(1, jenkins=False), {"junit": "false"})
        self.assertEqual(self.check_gate(0, recover=True), {})
        self.assertFalse((self.ci / "junit-files").exists())

    def test_partial_results(self):
        self.suite.getroot().remove(self.cases[0])
        self.suite.write(self.junit, encoding="utf-8")
        self.check_gate(1, diagnostic="не содержит полный набор")
        self.check_gate(1, jenkins=False, diagnostic="не содержит полный набор")
        self.assertIn("report_input", self.check_gate(0, recover=True))
        self.assertTrue((self.ci / "junit-files").exists())

    def test_wrong_root_and_additional_empty_junit_are_rejected(self):
        side_file = self.junit.with_name("TEST-other.xml")
        for content in ('<other><testcase/></other>', '<testsuite tests="0"/>'):
            with self.subTest(content=content):
                side_file.write_text(content, encoding="utf-8")
                self.check_gate(1, diagnostic="непригодный или пустой JUnit XML")
                output = self.check_gate(1, jenkins=False, diagnostic="непригодный или пустой JUnit XML")
                self.assertEqual(output["junit"], "true")
                self.assertEqual((self.ci / "junit-files").read_text(), "build/test-results/test/TEST-SearchTests.xml")

    def test_empty_junit_fails_gate_but_is_kept_for_diagnostics(self):
        empty_xml = b'<testsuite tests="0"/>'
        self.junit.write_bytes(empty_xml)
        self.check_gate(1, diagnostic="непригодный или пустой JUnit XML")
        self.assertFalse((self.ci / "junit-files").exists())
        output = self.check_gate(1, jenkins=False, diagnostic="непригодный или пустой JUnit XML")
        self.assertEqual(output["junit"], "true")
        self.assertEqual(self.junit.read_bytes(), empty_xml)

    def test_skipped_test_is_not_a_complete_execution(self):
        ET.SubElement(self.cases[0], "skipped")
        self.suite.write(self.junit, encoding="utf-8")
        self.change_result(0, status="skipped")
        self.check_gate(1, diagnostic="не содержит полный набор")
        self.check_gate(1, jenkins=False, diagnostic="не содержит полный набор")

        self.fail_test("java.lang.AssertionError", "failed")
        self.check_gate(1, gradle=1, diagnostic="не содержит полный набор")
        self.check_gate(1, jenkins=False, gradle=1, diagnostic="не содержит полный набор")

    def test_corrupt_results_are_excluded_from_publication(self):
        self.results[0].write_text("{", encoding="utf-8")
        broken_junit = self.junit.with_name("TEST-broken.xml")
        broken_junit.write_text("<", encoding="utf-8")
        attachment = self.allure / "example-attachment.txt"
        attachment.write_text("diagnostic attachment", encoding="utf-8")
        self.log.write_text("original Gradle log", encoding="utf-8")
        originals = {path: path.read_bytes() for path in
                     [*self.results, self.junit, broken_junit, attachment, self.log]}
        for jenkins in (True, False):
            with self.subTest(jenkins=jenkins):
                output = self.check_gate(1, jenkins=jenkins)
                report_input = self.root / output["report_input"]
                self.assertEqual(len(list(report_input.glob("*-result.json"))), 2)
                self.assertEqual((report_input / attachment.name).read_bytes(), originals[attachment])
                if not jenkins:
                    self.assertEqual(output["junit"], "true")
        self.assertIn("report_input", self.check_gate(0, recover=True))
        self.assertEqual((self.ci / "junit-files").read_text(), "build/test-results/test/TEST-SearchTests.xml")
        self.assertEqual({path: path.read_bytes() for path in originals}, originals)

    def test_recover_clears_previous_derived_files_when_junit_disappears(self):
        self.fail_test("java.lang.AssertionError", "failed")
        self.check_gate(10, gradle=1)
        self.junit.unlink()
        self.check_gate(0, recover=True)
        self.assertFalse((self.ci / "junit-files").exists())
        self.assertFalse((self.ci / "test-cause").exists())

    def test_duplicate_allure_uuid(self):
        self.change_result(1, uuid="0")
        self.check_gate(1)
        self.check_gate(1, jenkins=False)

    def test_mismatched_status_after_assertion(self):
        self.fail_test("org.opentest4j.AssertionFailedError", "passed")
        self.check_gate(1, gradle=1)
        self.assertEqual((self.ci / "test-cause").read_text(), "assertion")
        self.check_gate(1, jenkins=False, gradle=1)

    def test_gradle_failure_with_successful_results(self):
        self.check_gate(1, gradle=1)
        self.check_gate(1, jenkins=False, gradle=1)

    def test_gradle_failure_in_addition_to_assertion(self):
        self.fail_test("java.lang.AssertionError", "failed")
        with self.log.open("a", encoding="utf-8") as log:
            log.write("* What went wrong:\nAn additional Gradle failure.\n")
        self.check_gate(1, gradle=1)


if __name__ == "__main__":
    unittest.main()
