import io
import json
import os
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import telegram_notify as notify


class JUnitCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_cli_reads_multiple_xml_files(self):
        self.write("one.xml", '<testsuite tests="1"><testcase/></testsuite>')
        self.write("two.xml", '<testsuite tests="1"><testcase><failure/></testcase></testsuite>')
        env = {
            "TELEGRAM_BOT_TOKEN": "mock-token", "TELEGRAM_CHAT_ID": "mock-chat",
            "UI_JOB_RESULT": "failure", "DEPLOY_JOB_RESULT": "skipped",
        }
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
            notify, "send_message", return_value=(True, "sent")
        ) as send:
            self.assertEqual(notify.main(["--junit-dir", str(self.root)]), 0)
        message = send.call_args.args[2]
        self.assertIn("Тестов: 2", message)
        self.assertIn("Падения: 1", message)

    def test_cli_missing_directory_has_no_statistics(self):
        missing = self.root / "missing"
        env = {"TELEGRAM_BOT_TOKEN": "mock-token", "TELEGRAM_CHAT_ID": "mock-chat",
               "UI_JOB_RESULT": "failure", "TESTS_OUTCOME": "failure"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
            notify, "send_message", return_value=(True, "sent")
        ) as send:
            self.assertEqual(notify.main(["--junit-dir", str(missing)]), 0)
        message = send.call_args.args[2]
        self.assertIn("Каталог JUnit XML отсутствует", message)
        self.assertNotIn("Тестов:", message)

    def test_cli_reports_zero_cases(self):
        self.write("zero.xml", '<testsuite tests="0"/>')
        counts, error = notify.read_junit(self.root)
        self.assertIsNone(error)
        self.assertEqual(counts["tests"], 0)

    def test_counts_mixed_statuses_in_one_xml(self):
        self.write("mixed.xml", """<testsuite tests="4">
          <testcase/><testcase><failure/></testcase>
          <testcase><error/></testcase><testcase><skipped/></testcase>
        </testsuite>""")
        counts, error = notify.read_junit(self.root)
        self.assertIsNone(error)
        self.assertEqual(counts, {"tests": 4, "passed": 1, "failed": 1, "errors": 1, "skipped": 1})


class JUnitParserTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")

    def test_fifty_xml_documents_count_fifty_cases(self):
        for index in range(50):
            self.write(f"{index:02}.xml", '<testsuite tests="1"><testcase/></testsuite>')
        counts, error = notify.read_junit(self.root)
        self.assertIsNone(error)
        self.assertEqual(counts["tests"], 50)

    def test_root_testsuite_counts_own_and_nested_cases(self):
        self.write("nested.xml", '<testsuite tests="2"><testcase/><testsuite tests="1"><testcase/></testsuite></testsuite>')
        counts, error = notify.read_junit(self.root)
        self.assertIsNone(error)
        self.assertEqual(counts["tests"], 2)

    def test_nested_suites_under_testsuites(self):
        self.write("nested.xml", '<testsuites tests="9"><testsuite tests="4"><testsuite tests="1"><testcase/></testsuite><testcase/></testsuite></testsuites>')
        counts, error = notify.read_junit(self.root)
        self.assertIsNone(error)
        self.assertEqual(counts["tests"], 2)

    def test_missing_corrupt_and_empty_results_are_distinct(self):
        counts, error = notify.read_junit(self.root / "missing")
        self.assertIsNone(counts)
        self.assertEqual(error, "Каталог JUnit XML отсутствует")
        self.write("bad.xml", "<testsuite>")
        counts, error = notify.read_junit(self.root)
        self.assertIsNone(counts)
        self.assertEqual(error, "Не удалось прочитать JUnit XML")
        (self.root / "bad.xml").unlink()
        self.write("zero.xml", "<testsuite tests='0'/>")
        counts, error = notify.read_junit(self.root)
        self.assertIsNone(error)
        self.assertEqual(counts["tests"], 0)


class StatusTests(unittest.TestCase):
    def status(self, **values):
        env = {"UI_JOB_RESULT": "success", "DEPLOY_JOB_RESULT": "success"}
        env.update(values)
        return notify.determine_status(env, None, "results unavailable")

    def test_status_matrix(self):
        cases = [
            ({}, "успешно"),
            ({"COMPILE_OUTCOME": "failure"}, "ошибка компиляции"),
            ({"UI_JOB_RESULT": "failure", "COMPILE_OUTCOME": "skipped", "TESTS_OUTCOME": "skipped"}, "инфраструктурная ошибка до запуска тестов"),
            ({"UI_JOB_RESULT": "failure", "TESTS_OUTCOME": "failure"}, "ошибка выполнения тестов без результатов"),
            ({"UI_JOB_RESULT": "failure", "COMPILE_OUTCOME": "success", "TESTS_OUTCOME": "success", "REPORT_OUTCOME": "success"}, "ошибка CI после выполнения тестов"),
            ({"UI_JOB_RESULT": "failure", "COMPILE_OUTCOME": "success", "TESTS_OUTCOME": "success", "RESULTS_OUTCOME": "failure"}, "ошибка Quality Gate"),
            ({"UI_JOB_RESULT": "failure", "COMPILE_OUTCOME": "success", "TESTS_OUTCOME": "success", "RESULTS_OUTCOME": "success", "REPORT_OUTCOME": "failure"}, "ошибка генерации отчёта"),
            ({"UI_JOB_RESULT": "failure", "COMPILE_OUTCOME": "success", "TESTS_OUTCOME": "failure", "RESULTS_OUTCOME": "failure"}, "ошибка выполнения тестов без результатов"),
            ({"UI_JOB_RESULT": "failure", "COMPILE_OUTCOME": "success", "TESTS_OUTCOME": "failure", "RESULTS_OUTCOME": "success", "REPORT_OUTCOME": "failure"}, "ошибка выполнения тестов без результатов"),
            ({"UI_JOB_RESULT": "success", "DEPLOY_JOB_RESULT": "failure"}, "ошибка публикации"),
            ({"UI_JOB_RESULT": "success", "DEPLOY_JOB_RESULT": "failure", "JUNIT_DOWNLOAD_OUTCOME": "failure"}, "ошибка публикации"),
            ({"UI_JOB_RESULT": "failure", "COMPILE_OUTCOME": "success", "TESTS_OUTCOME": "success"}, "ошибка CI после выполнения тестов"),
            ({"UI_JOB_RESULT": "failure", "COMPILE_OUTCOME": "success", "TESTS_OUTCOME": "skipped"}, "инфраструктурная ошибка до запуска тестов"),
            ({"UI_JOB_RESULT": "failure", "COMPILE_OUTCOME": "", "TESTS_OUTCOME": ""}, "ошибка CI, этап выполнения не определён"),
            ({"UI_JOB_RESULT": "cancelled"}, "отменён"),
            ({"UI_JOB_RESULT": "unknown", "DEPLOY_JOB_RESULT": "skipped"}, "инфраструктурная ошибка до запуска тестов"),
        ]
        for overrides, expected in cases:
            with self.subTest(overrides=overrides):
                self.assertEqual(self.status(**overrides), expected)

    def test_failed_testcase_is_assertion_failure_only_when_junit_confirms(self):
        counts = {"tests": 1, "passed": 0, "failed": 1, "errors": 0, "skipped": 0}
        env = {"UI_JOB_RESULT": "failure", "TESTS_OUTCOME": "failure"}
        self.assertEqual(notify.determine_status(env, counts, None), "падение тестовой проверки")


class TelegramTests(unittest.TestCase):
    @mock.patch("telegram_notify.urllib.request.urlopen")
    def test_success_and_timeout_parameter(self, urlopen):
        response = mock.MagicMock(status=200)
        response.read.return_value = b'{"ok":true}'
        response.__enter__.return_value = response
        urlopen.return_value = response
        self.assertTrue(notify.send_message("mock-token", "mock-chat", "hi")[0])
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 10)

    @mock.patch("telegram_notify.urllib.request.urlopen", side_effect=TimeoutError("mock-token"))
    def test_timeout_is_safe(self, _):
        ok, diagnostic = notify.send_message("mock-token", "mock-chat", "hi")
        self.assertFalse(ok)
        self.assertNotIn("mock-token", diagnostic)

    @mock.patch("telegram_notify.urllib.request.urlopen", side_effect=urllib.error.HTTPError("private-url", 403, "secret-body", {}, io.BytesIO(b"secret-body")))
    def test_http_error_does_not_expose_response(self, _):
        ok, diagnostic = notify.send_message("mock-token", "mock-chat", "hi")
        self.assertFalse(ok)
        self.assertNotIn("private-url", diagnostic)
        self.assertNotIn("secret-body", diagnostic)

    @mock.patch("telegram_notify.urllib.request.urlopen")
    def test_http_200_ok_false_is_safe(self, urlopen):
        response = mock.MagicMock(status=200)
        response.read.return_value = b'{"ok":false,"description":"secret"}'
        response.__enter__.return_value = response
        urlopen.return_value = response
        ok, diagnostic = notify.send_message("mock-token", "mock-chat", "hi")
        self.assertFalse(ok)
        self.assertNotIn("secret", diagnostic)

    @mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "mock-token", "TELEGRAM_CHAT_ID": "mock-chat",
                                  "UI_JOB_RESULT": "failure", "TESTS_OUTCOME": "failure"}, clear=True)
    @mock.patch("telegram_notify.send_message", return_value=(False, "safe warning"))
    @mock.patch("builtins.print")
    def test_api_error_preserves_original_ci_failure(self, printed, _send):
        self.assertEqual(notify.main(["--junit-dir", "missing-junit"]), 0)
        self.assertIn("safe warning", printed.call_args.args[0])
        self.assertEqual(notify.determine_status(dict(os.environ), None, "missing"),
                         "ошибка выполнения тестов без результатов")

    @mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "mock-token", "TELEGRAM_CHAT_ID": "mock-chat",
                                  "UI_JOB_RESULT": "success", "DEPLOY_JOB_RESULT": "failure",
                                  "JUNIT_DOWNLOAD_OUTCOME": "failure"}, clear=True)
    @mock.patch("telegram_notify.send_message", return_value=(True, "sent"))
    @mock.patch("builtins.print")
    def test_download_error_is_warning_and_does_not_replace_ci_status(self, printed, send):
        self.assertEqual(notify.main(["--junit-dir", "missing-junit"]), 0)
        message = send.call_args.args[2]
        self.assertIn("Статус запуска: ошибка публикации", message)
        self.assertIn("Статистика тестов недоступна", message)
        self.assertTrue(any("warning" in str(call) for call in printed.call_args_list))

    def test_each_missing_secret_skips_send(self):
        for env in (
            {"TELEGRAM_BOT_TOKEN": "mock-token"},
            {"TELEGRAM_CHAT_ID": "mock-chat"},
        ):
            with self.subTest(missing=env), mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch("telegram_notify.send_message") as send, \
                    mock.patch("builtins.print") as printed:
                self.assertEqual(notify.main([]), 0)
                send.assert_not_called()
                diagnostic = printed.call_args.args[0]
                self.assertNotIn("mock-token", diagnostic)
                self.assertNotIn("mock-chat", diagnostic)


if __name__ == "__main__":
    unittest.main()
