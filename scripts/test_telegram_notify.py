import io
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock
from PIL import Image, ImageChops

import telegram_notify as notify
import telegram_card as card


class JenkinsStatusTest(unittest.TestCase):
    def test_text_reports_final_status_and_essential_causes(self):
        cases = (
            ("FAILURE", {"JENKINS_TEST_CAUSE": "assertion", "RESULTS_OUTCOME": "failure"},
             ("ошибка Quality Gate", "падение тестовой проверки")),
            ("FAILURE", {"JENKINS_TEST_CAUSE": "assertion", "REPORT_OUTCOME": "failure"},
             ("ошибка генерации отчёта Allure", "падение тестовой проверки")),
            ("FAILURE", {"JUNIT_OUTCOME": "failure"}, ("ошибка публикации",)),
            ("FAILURE", {"ARCHIVE_OUTCOME": "failure"}, ("ошибка публикации",)),
            ("FAILURE", {"JENKINS_TEST_CAUSE": "webdriver", "RESULTS_OUTCOME": "failure"},
             ("инфраструктурная ошибка WebDriver",)),
            ("FAILURE", {"JENKINS_TEST_CAUSE": "execution", "RESULTS_OUTCOME": "failure"},
             ("ошибка выполнения тестов",)),
            ("UNSTABLE", {"JENKINS_TEST_CAUSE": "assertion"}, ("падение тестовой проверки",)),
            ("ABORTED", {"ARCHIVE_OUTCOME": "failure"}, ("отменён или остановлен по таймауту",)),
        )
        for status, outcomes, reasons in cases:
            with self.subTest(status=status, outcomes=outcomes):
                env = {"CI_SYSTEM": "Jenkins", "CI_BUILD_RESULT": status, "TESTS_OUTCOME": "failure",
                       "TELEGRAM_BOT_TOKEN": "mock-token", "TELEGRAM_CHAT_ID": "mock-chat", **outcomes}
                with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
                    notify, "build_card", None
                ), mock.patch.object(notify, "send_message", return_value=(True, "sent")) as send:
                    self.assertEqual(notify.main([]), 0)
                    message = send.call_args.args[2]
                    self.assertIn(f"Статус сборки: {status}", message)
                    for reason in reasons:
                        self.assertIn(reason, message)
                    if status == "ABORTED":
                        self.assertNotIn("ошибка публикации", message)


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
        self.write("two.xml", '<testsuite tests="1"><testcase><failure type="java.lang.AssertionError"/></testcase></testsuite>')
        env = {
            "TELEGRAM_BOT_TOKEN": "mock-token", "TELEGRAM_CHAT_ID": "mock-chat",
            "UI_JOB_RESULT": "failure", "DEPLOY_JOB_RESULT": "skipped",
        }
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
            notify, "send_message", return_value=(True, "sent")
        ) as send, mock.patch.object(notify, "build_card", side_effect=card.CardError("font unavailable")):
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
        ) as send, mock.patch.object(notify, "build_card", side_effect=card.CardError("font unavailable")):
            self.assertEqual(notify.main(["--junit-dir", str(missing)]), 0)
        message = send.call_args.args[2]
        self.assertIn("Каталог JUnit XML отсутствует", message)
        self.assertNotIn("Тестов:", message)

    def test_cli_reports_zero_cases(self):
        self.write("zero.xml", '<testsuite tests="0"/>')
        results, error = notify.read_junit(self.root)
        self.assertIsNone(error)
        self.assertEqual(results.counts["tests"], 0)

    def test_empty_ui_results_show_zero_tests_and_ci_failure_in_both_formats(self):
        self.write("TEST-SearchTests.xml", '<testsuite tests="0"/>')
        for system, tests_outcome, reason in (
            ("GitHub Actions", "success", "ошибка Quality Gate"),
            ("GitHub Actions", "failure", "ошибка выполнения тестов"),
            ("Jenkins", "success", "ошибка Quality Gate"),
        ):
            with self.subTest(system=system, tests_outcome=tests_outcome):
                env = {"TELEGRAM_BOT_TOKEN": "mock-token", "TELEGRAM_CHAT_ID": "mock-chat",
                       "CI_SYSTEM": system, "CI_BUILD_RESULT": "FAILURE" if system == "Jenkins" else "",
                       "UI_JOB_RESULT": "failure", "TESTS_OUTCOME": tests_outcome,
                       "RESULTS_OUTCOME": "failure", "DEPLOY_JOB_RESULT": "skipped"}
                args = ["--junit-dir", str(self.root)]
                with (
                    mock.patch.dict(os.environ, env, clear=True),
                    mock.patch.object(notify, "send_message", return_value=(True, "sent")) as send_text,
                    mock.patch.object(notify, "send_photo", return_value=(True, "sent")) as send_png,
                    mock.patch.object(card, "_draw_donut") as donut,
                    mock.patch.object(card.ImageDraw.ImageDraw, "text", autospec=True,
                                      side_effect=card.ImageDraw.ImageDraw.text) as draw_text,
                ):
                    self.assertEqual(notify.main(args), 0)
                    with mock.patch.object(notify, "build_card", None):
                        self.assertEqual(notify.main(args), 0)

                labels = [call.args[2] for call in draw_text.call_args_list]
                self.assertIn("BUILD FAILED", labels)
                self.assertIn("Выполнено 0 тестов", labels)
                self.assertNotIn("BUILD SUCCESSFUL", labels)
                donut.assert_not_called()
                send_png.assert_called_once()
                self.assertTrue(send_png.call_args.args[3].startswith(reason))
                self.assertIn(f"Статус запуска: {reason}", send_text.call_args.args[2])
                self.assertIn("Выполнено 0 тестов.", send_text.call_args.args[2])

    def test_counts_mixed_statuses_in_one_xml(self):
        self.write("mixed.xml", """<testsuite tests="4">
          <testcase/><testcase><failure type="java.lang.AssertionError"/></testcase>
          <testcase><error/></testcase><testcase><skipped/></testcase>
        </testsuite>""")
        results, error = notify.read_junit(self.root)
        self.assertIsNone(error)
        self.assertEqual(results.counts, {"tests": 4, "passed": 1, "failed": 1, "errors": 1, "skipped": 1})

    def test_partial_ui_run_does_not_show_partial_counts_as_statistics(self):
        self.write("TEST-SearchTests.xml", """<testsuite>
          <testcase classname="tests.SearchTests" name="Успешный поиск на GitHub"/>
        </testsuite>""")
        env = {"TELEGRAM_BOT_TOKEN": "mock-token", "TELEGRAM_CHAT_ID": "mock-chat",
               "UI_JOB_RESULT": "failure", "TESTS_OUTCOME": "failure", "RESULTS_OUTCOME": "failure"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
            notify, "send_message", return_value=(True, "sent")
        ) as send, mock.patch.object(notify, "build_card", side_effect=card.CardError("font unavailable")) as render:
            self.assertEqual(notify.main(["--junit-dir", str(self.root)]), 0)
        message = send.call_args.args[2]
        self.assertIn("JUnit XML не содержит полный набор сценариев", message)
        self.assertNotIn("Тестов:", message)
        self.assertIsNone(render.call_args.args[1])

    def test_complete_ui_run_reports_mixed_webdriver_error_once(self):
        self.write("TEST-SearchTests.xml", """<testsuite>
          <testcase classname="tests.SearchTests" name="Успешный поиск на GitHub">
            <failure type="org.openqa.selenium.SessionNotCreatedException"/>
            <failure type="com.codeborne.selenide.ex.ElementShould"/>
          </testcase>
          <testcase classname="tests.SearchTests" name="Поиск и открытие конкретного репозитория"/>
          <testcase classname="tests.SearchTests" name="Проверка пустой выдачи поиска"/>
        </testsuite>""")
        for system in ("GitHub Actions", "Jenkins"):
            with self.subTest(system=system):
                env = {"TELEGRAM_BOT_TOKEN": "mock-token", "TELEGRAM_CHAT_ID": "mock-chat",
                       "CI_SYSTEM": system, "CI_BUILD_RESULT": "FAILURE", "UI_JOB_RESULT": "failure",
                       "TESTS_OUTCOME": "failure", "RESULTS_OUTCOME": "failure"}
                with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
                    notify, "send_message", return_value=(True, "sent")
                ) as send, mock.patch.object(notify, "build_card", side_effect=card.CardError("font unavailable")):
                    self.assertEqual(notify.main(["--junit-dir", str(self.root)]), 0)
                message = send.call_args.args[2]
                self.assertIn("инфраструктурная ошибка WebDriver", message)
                self.assertIn("Тестов: 3", message)
                self.assertIn("Падения: 0", message)
                self.assertIn("Ошибки: 1", message)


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
        results, error = notify.read_junit(self.root)
        self.assertIsNone(error)
        self.assertEqual(results.counts["tests"], 50)

    def test_root_testsuite_counts_own_and_nested_cases(self):
        self.write("nested.xml", '<testsuite tests="2"><testcase/><testsuite tests="1"><testcase/></testsuite></testsuite>')
        results, error = notify.read_junit(self.root)
        self.assertIsNone(error)
        self.assertEqual(results.counts["tests"], 2)

    def test_nested_suites_under_testsuites(self):
        self.write("nested.xml", '<testsuites tests="9"><testsuite tests="4"><testsuite tests="1"><testcase/></testsuite><testcase/></testsuite></testsuites>')
        results, error = notify.read_junit(self.root)
        self.assertIsNone(error)
        self.assertEqual(results.counts["tests"], 2)

    def test_missing_corrupt_and_empty_results_are_distinct(self):
        results, error = notify.read_junit(self.root / "missing")
        self.assertIsNone(results)
        self.assertEqual(error, "Каталог JUnit XML отсутствует")
        results, error = notify.read_junit(self.root)
        self.assertIsNone(results)
        self.assertEqual(error, "Файлы JUnit XML не найдены")
        self.write("bad.xml", "<testsuite>")
        results, error = notify.read_junit(self.root)
        self.assertEqual(results.counts["tests"], 0)
        self.assertEqual(error, "Не удалось прочитать JUnit XML")
        (self.root / "bad.xml").unlink()
        self.write("wrong.xml", "<other><testcase/></other>")
        results, error = notify.read_junit(self.root)
        self.assertEqual(results.counts["tests"], 0)
        self.assertEqual(error, "Неизвестный формат JUnit XML")
        (self.root / "wrong.xml").unlink()
        self.write("zero.xml", "<testsuite tests='0'/>")
        results, error = notify.read_junit(self.root)
        self.assertIsNone(error)
        self.assertEqual(results.counts["tests"], 0)

    def test_unknown_failure_has_priority_over_assertion_in_both_orders(self):
        assertion = '<failure type="com.codeborne.selenide.ex.ElementShould"/>'
        for unknown in ('<failure type="example.CustomAssertionError"/>', '<error/>'):
            for entries in (assertion + unknown, unknown + assertion):
                with self.subTest(entries=entries):
                    self.write("mixed.xml", f"<testsuite><testcase>{entries}</testcase></testsuite>")
                    results, error = notify.read_junit(self.root)
                    self.assertIsNone(error)
                    self.assertEqual(results.cause, "execution")
                    self.assertEqual(results.counts, {"tests": 1, "passed": 0, "failed": 0, "errors": 1, "skipped": 0})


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
            ({"UI_JOB_RESULT": "failure", "PYTHON_TESTS_OUTCOME": "failure", "TESTS_OUTCOME": "skipped"}, "ошибка модульных тестов Python"),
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
        env = {"UI_JOB_RESULT": "failure", "TESTS_OUTCOME": "failure"}
        for cause, status in (("assertion", "падение тестовой проверки"),
                              ("webdriver", "инфраструктурная ошибка WebDriver"),
                              ("execution", "ошибка выполнения тестов")):
            with self.subTest(cause=cause):
                self.assertEqual(notify.determine_status(env, cause, None), status)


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
        self.assertIn(b"disable_web_page_preview=true", urlopen.call_args.args[0].data)

    @mock.patch("telegram_notify.urllib.request.urlopen")
    def test_send_photo_uses_inline_keyboard(self, urlopen):
        response = mock.MagicMock(status=200)
        response.read.return_value = b'{"ok":true}'
        response.__enter__.return_value = response
        urlopen.return_value = response
        keyboard = notify._keyboard({"allure_report_url": "https://github.com/example/repo/actions/runs/2/artifacts/31",
                                     "run_url": "https://ci.example/run/2"})
        ok, _ = notify.send_photo("mock-token", "mock-chat", b"png", "caption", keyboard)
        self.assertTrue(ok)
        request = urlopen.call_args.args[0]
        body = request.data.decode("utf-8")
        self.assertIn('"text": "Скачать Allure"', body)
        self.assertIn('"text": "CI Run"', body)
        self.assertIn("https://github.com/example/repo/actions/runs/2/artifacts/31", body)
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 10)

    @mock.patch("telegram_notify.urllib.request.urlopen", side_effect=urllib.error.HTTPError(
        "private-url", 403, "secret-response", {}, io.BytesIO(b"secret-response")))
    def test_send_photo_http_error_is_safe(self, _urlopen):
        ok, diagnostic = notify.send_photo("secret-token", "mock-chat", b"png", "caption", {})
        self.assertFalse(ok)
        self.assertNotIn("secret-token", diagnostic)
        self.assertNotIn("secret-response", diagnostic)

    @mock.patch("telegram_notify.urllib.request.urlopen")
    def test_send_photo_http_200_ok_false_is_safe(self, urlopen):
        response = mock.MagicMock(status=200)
        response.read.return_value = b'{"ok":false,"description":"secret-response"}'
        response.__enter__.return_value = response
        urlopen.return_value = response
        ok, diagnostic = notify.send_photo("secret-token", "mock-chat", b"png", "caption", {})
        self.assertFalse(ok)
        self.assertNotIn("secret-token", diagnostic)
        self.assertNotIn("secret-response", diagnostic)

    @mock.patch("telegram_notify.urllib.request.urlopen", side_effect=TimeoutError("secret-token"))
    def test_send_photo_timeout_is_safe(self, _urlopen):
        ok, diagnostic = notify.send_photo("secret-token", "mock-chat", b"png", "caption", {})
        self.assertFalse(ok)
        self.assertNotIn("secret-token", diagnostic)

    def test_report_links_follow_producer_artifact_even_when_pages_skipped(self):
        run_url = "https://github.com/example/repo/actions/runs/3"
        for artifact_url in (f"{run_url}/artifacts/31", f"{run_url}/artifacts/32", ""):
            with self.subTest(artifact_url=artifact_url):
                env = {"TELEGRAM_BOT_TOKEN": "mock-token", "TELEGRAM_CHAT_ID": "mock-chat",
                       "UI_JOB_RESULT": "success", "DEPLOY_JOB_RESULT": "skipped",
                       "CI_RUN_URL": run_url, "CI_ALLURE_REPORT_URL": artifact_url,
                       "CI_PAGES_URL": "https://old.example/report"}
                with (mock.patch.dict(os.environ, env, clear=True),
                      mock.patch.object(notify, "build_card", return_value=b"png"),
                      mock.patch.object(notify, "send_photo", return_value=(True, "sent")) as photo,
                      mock.patch.object(notify, "send_message", return_value=(True, "sent")) as send_text):
                    self.assertEqual(notify.main([]), 0)
                    with mock.patch.object(notify, "build_card", None):
                        self.assertEqual(notify.main([]), 0)
                buttons = photo.call_args.args[4]["inline_keyboard"][0]
                self.assertEqual([button["url"] for button in buttons],
                                 [artifact_url, run_url] if artifact_url else [run_url])
                message = send_text.call_args.args[2]
                self.assertIn(f"Запуск CI: {run_url}", message)
                self.assertNotIn("https://old.example/report", message)
                if artifact_url:
                    self.assertIn(f"Скачать отчёт Allure: {artifact_url}", message)
                else:
                    self.assertNotIn("Скачать отчёт Allure", message)

    @mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "mock-token", "TELEGRAM_CHAT_ID": "mock-chat",
                                  "UI_JOB_RESULT": "failure", "TESTS_OUTCOME": "failure"}, clear=True)
    @mock.patch("telegram_notify.send_message", return_value=(False, "safe warning"))
    @mock.patch("telegram_notify.build_card", side_effect=card.CardError("no font"))
    @mock.patch("builtins.print")
    def test_api_error_preserves_original_ci_failure(self, printed, _build, _send):
        self.assertEqual(notify.main(["--junit-dir", "missing-junit"]), 0)
        self.assertIn("safe warning", printed.call_args.args[0])
        self.assertEqual(notify.determine_status(dict(os.environ), None, "missing"),
                         "ошибка выполнения тестов без результатов")

    @mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "mock-token", "TELEGRAM_CHAT_ID": "mock-chat"}, clear=True)
    @mock.patch("telegram_notify.send_photo")
    @mock.patch("telegram_notify.send_message", return_value=(True, "sent"))
    @mock.patch("telegram_notify.build_card", side_effect=card.CardError("no Cyrillic font"))
    @mock.patch("builtins.print")
    def test_card_failure_sends_one_text_fallback(self, _printed, _build, send_message, send_photo):
        self.assertEqual(notify.main(["--run-url", "https://ci.example/run"]), 0)
        send_message.assert_called_once()
        send_photo.assert_not_called()

    @mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "mock-token", "TELEGRAM_CHAT_ID": "mock-chat"}, clear=True)
    @mock.patch("telegram_notify.send_message")
    @mock.patch("telegram_notify.send_photo", return_value=(False, "safe warning"))
    @mock.patch("telegram_notify.build_card", return_value=b"png")
    @mock.patch("builtins.print")
    def test_photo_error_does_not_trigger_second_send(self, _printed, _build, send_photo, send_message):
        self.assertEqual(notify.main(["--run-url", "https://ci.example/run"]), 0)
        send_photo.assert_called_once()
        send_message.assert_not_called()

    @mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "mock-token", "TELEGRAM_CHAT_ID": "mock-chat"}, clear=True)
    @mock.patch("telegram_notify.send_photo")
    @mock.patch("telegram_notify.send_message", return_value=(True, "sent"))
    @mock.patch("telegram_notify.build_card", None)
    @mock.patch("builtins.print")
    def test_missing_pillow_uses_one_text_fallback(self, printed, send_message, send_photo):
        self.assertEqual(notify.main(["--run-url", "https://ci.example/run"]), 0)
        send_message.assert_called_once()
        send_photo.assert_not_called()
        self.assertTrue(any("warning" in str(call).lower() for call in printed.call_args_list))

    @mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "mock-token", "TELEGRAM_CHAT_ID": "mock-chat",
                                  "UI_JOB_RESULT": "success", "DEPLOY_JOB_RESULT": "failure",
                                  "JUNIT_DOWNLOAD_OUTCOME": "failure"}, clear=True)
    @mock.patch("telegram_notify.send_message", return_value=(True, "sent"))
    @mock.patch("telegram_notify.build_card", side_effect=card.CardError("no font"))
    @mock.patch("builtins.print")
    def test_download_error_is_warning_and_does_not_replace_ci_status(self, printed, _build, send):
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


class TelegramCardTests(unittest.TestCase):
    def metadata(self, status="успешно", **values):
        result = {"status": status, "project": "getting-started-java", "ci": "GitHub Actions",
                  "branch": "master", "sha": "123456789abcdef", "started_at": "2026-11-30T10:00:00Z",
                  "run_url": "https://ci.example/run/1"}
        result.update(values)
        return result

    def test_success_card_is_valid_png(self):
        data = card.build_card(self.metadata(), {"tests": 3, "passed": 3, "failed": 0, "errors": 0, "skipped": 0}, None,
                               {"compile": "success", "tests": "success", "quality": "success", "report": "success", "deploy": "success"})
        image = Image.open(io.BytesIO(data))
        self.assertEqual(image.format, "PNG")
        self.assertEqual(image.width, 1080)
        self.assertGreater(image.height, 900)

    def test_failure_and_compilation_cards_have_expected_header_colors(self):
        for status, expected in (("падение тестовой проверки", "#A92735"),
                                 ("ошибка модульных тестов Python", "#A92735"),
                                 ("инфраструктурная ошибка WebDriver", "#A92735"),
                                 ("ошибка компиляции", "#A85608")):
            with self.subTest(status=status):
                data = card.build_card(self.metadata(status), None if status == "ошибка компиляции" else
                                       {"tests": 3, "passed": 2, "failed": 1, "errors": 0, "skipped": 0},
                                       None, {"compile": "success", "tests": "failure", "quality": "failure",
                                              "report": "skipped", "deploy": "skipped"})
                image = Image.open(io.BytesIO(data))
                self.assertEqual(image.getpixel((0, 0)), tuple(int(expected[i:i + 2], 16) for i in (1, 3, 5)))

    def test_jenkins_combined_reasons_use_final_failure_style(self):
        for outcome, reason in (
            ("REPORT_OUTCOME", "ошибка генерации отчёта Allure"),
            ("ARCHIVE_OUTCOME", "ошибка публикации результатов или артефактов"),
        ):
            with self.subTest(outcome=outcome):
                env = {"CI_BUILD_RESULT": "FAILURE", "JENKINS_TEST_CAUSE": "webdriver", outcome: "failure"}
                status = notify.jenkins_status(env, None)
                self.assertEqual(status, f"инфраструктурная ошибка WebDriver, {reason}")
                with mock.patch.object(card.ImageDraw.ImageDraw, "text", autospec=True,
                                       side_effect=card.ImageDraw.ImageDraw.text) as draw_text:
                    data = card.build_card(self.metadata(status, ci="Jenkins", build_result="FAILURE"), None, None, {})
                labels = [call.args[2] for call in draw_text.call_args_list]
                self.assertIn("BUILD FAILED", labels)
                self.assertIn(status, labels)
                with Image.open(io.BytesIO(data)) as image:
                    self.assertEqual(image.getpixel((0, 0)), (169, 39, 53))

    def test_jenkins_other_final_statuses_keep_existing_styles(self):
        for result, status, title, accent in (
            ("SUCCESS", "успешно", "BUILD SUCCESSFUL", card.COLORS["passed"]),
            ("UNSTABLE", "падение тестовой проверки", "BUILD FINISHED WITH ISSUES", card.NEUTRAL),
            ("ABORTED", "отменён или остановлен по таймауту", "BUILD CANCELLED", card.COLORS["broken"]),
            ("FAILURE", "ошибка компиляции", "COMPILATION ERROR", card.COLORS["broken"]),
        ):
            with self.subTest(result=result, status=status):
                self.assertEqual(card._status_style(status, result), (title, accent))

    def test_pipeline_colors_follow_outcomes(self):
        self.assertEqual(card._pipeline_color("success"), card.COLORS["passed"])
        self.assertEqual(card._pipeline_color("failure"), card.COLORS["failed"])
        self.assertEqual(card._pipeline_color("skipped"), card.COLORS["skipped"])
        self.assertEqual(card._pipeline_color("cancelled"), card.COLORS["broken"])
        self.assertEqual(card._pipeline_color("unknown-value"), card.NEUTRAL)

    def test_zero_tests_do_not_render_a_full_success_donut(self):
        counts = {"tests": 0, "passed": 0, "failed": 0, "errors": 0, "skipped": 0}
        with mock.patch.object(card, "_draw_donut", side_effect=AssertionError("donut must be omitted")) as donut:
            data = card.build_card(self.metadata(), counts, None, {})
        donut.assert_not_called()
        image = Image.open(io.BytesIO(data))
        self.assertEqual(image.format, "PNG")

    def test_card_distinguishes_zero_tests_missing_results_and_skipped_tests(self):
        rendered_text = []
        original_text = card.ImageDraw.ImageDraw.text

        def capture_text(draw, xy, text, *args, **kwargs):
            rendered_text.append(str(text))
            return original_text(draw, xy, text, *args, **kwargs)

        with mock.patch.object(card.ImageDraw.ImageDraw, "text", new=capture_text):
            card.build_card(self.metadata(), {"tests": 0, "passed": 0, "failed": 0, "errors": 0, "skipped": 0}, None, {})
            self.assertIn("Выполнено 0 тестов", rendered_text)
            rendered_text.clear()
            card.build_card(self.metadata(), None, "JUnit XML отсутствует", {})
            self.assertIn("Статистика тестов недоступна", rendered_text)
            rendered_text.clear()
            card.build_card(self.metadata(tests_not_run="true"), None, None, {})
            self.assertIn("Тесты не запускались", rendered_text)

    def test_duration_is_rendered_only_when_present(self):
        counts = {"tests": 1, "passed": 1, "failed": 0, "errors": 0, "skipped": 0}
        without_duration = Image.open(io.BytesIO(card.build_card(self.metadata(), counts, None, {})))
        with_duration = Image.open(io.BytesIO(card.build_card(
            self.metadata(test_duration="12 сек"), counts, None, {})))
        difference = ImageChops.difference(without_duration, with_duration)
        self.assertIsNotNone(difference.crop((540, 250, 1024, 305)).getbbox())

    def test_missing_cyrillic_font_requests_text_fallback(self):
        with mock.patch.object(card, "_font_paths", return_value=([], [])):
            with self.assertRaises(card.CardError):
                card.build_card(self.metadata(), None, "JUnit отсутствует", {})


if __name__ == "__main__":
    unittest.main()
