#!/usr/bin/env python3
"""Build and send a Telegram summary from JUnit XML files."""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

try:
    from telegram_card import CardError, build_card
except ImportError:
    CardError = RuntimeError
    build_card = None


def read_junit(directory: Path) -> tuple[dict[str, int] | None, str | None]:
    """Read each JUnit testcase once, regardless of suite nesting."""
    if not directory.is_dir():
        return None, "Каталог JUnit XML отсутствует"
    paths = sorted(directory.glob("*.xml"))
    if not paths:
        return None, "Файлы JUnit XML не найдены"

    counts = {"tests": 0, "passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    try:
        for path in paths:
            root = ET.parse(path).getroot()
            if root.tag not in ("testsuite", "testsuites"):
                return None, "Неизвестный формат JUnit XML"
            for case in root.iter("testcase"):
                counts["tests"] += 1
                if case.find("failure") is not None:
                    counts["failed"] += 1
                elif case.find("error") is not None:
                    counts["errors"] += 1
                elif case.find("skipped") is not None:
                    counts["skipped"] += 1
                else:
                    counts["passed"] += 1
    except (OSError, ET.ParseError, ValueError):
        return None, "Не удалось прочитать JUnit XML"
    return counts, None


def determine_status(env: dict[str, str], counts: dict[str, int] | None,
                     results_error: str | None) -> str:
    """Classify the CI result from job and step outcomes."""
    if env.get("CI_SYSTEM") == "Jenkins" and env.get("CI_BUILD_RESULT"):
        return jenkins_status(env)
    if "cancelled" in (env.get("UI_JOB_RESULT"), env.get("DEPLOY_JOB_RESULT")):
        return "отменён"
    if env.get("COMPILE_OUTCOME") == "failure":
        return "ошибка компиляции"
    if env.get("TESTS_OUTCOME") == "skipped":
        return "инфраструктурная ошибка до запуска тестов"
    if env.get("TESTS_OUTCOME") == "failure":
        if counts is not None and counts["failed"] > 0:
            return "падение тестовой проверки"
        if counts is None:
            return "ошибка выполнения тестов без результатов"
        return "ошибка выполнения тестов"
    if env.get("RESULTS_OUTCOME") == "failure":
        return "ошибка Quality Gate"
    if env.get("REPORT_OUTCOME") == "failure":
        return "ошибка генерации отчёта"
    if env.get("DEPLOY_JOB_RESULT") == "failure":
        return "ошибка публикации"
    if env.get("UI_JOB_RESULT") == "failure":
        if env.get("TESTS_OUTCOME") == "success":
            return "ошибка CI после выполнения тестов"
        if env.get("COMPILE_OUTCOME") in (None, "") and env.get("TESTS_OUTCOME") in (None, ""):
            return "ошибка CI, этап выполнения не определён"
        return "ошибка выполнения тестов без результатов" if results_error else "ошибка выполнения тестов"
    if env.get("UI_JOB_RESULT") == "success" and env.get("DEPLOY_JOB_RESULT") in ("success", "skipped"):
        return "успешно"
    return "инфраструктурная ошибка до запуска тестов"


def jenkins_status(env: dict[str, str]) -> str:
    if env["CI_BUILD_RESULT"] == "ABORTED":
        return "отменён или остановлен по таймауту"

    reasons = []
    if env.get("COMPILE_OUTCOME") == "failure":
        reasons.append("ошибка компиляции")
    if env.get("JENKINS_TEST_CAUSE") == "webdriver":
        reasons.append("инфраструктурная ошибка WebDriver")
    if env.get("RESULTS_OUTCOME") == "failure" and not reasons:
        reasons.append("ошибка Quality Gate")
    if env.get("REPORT_OUTCOME") == "failure":
        reasons.append("ошибка генерации отчёта Allure")
    if env.get("JUNIT_OUTCOME") == "failure" or env.get("ARCHIVE_OUTCOME") == "failure":
        reasons.append("ошибка публикации результатов или артефактов")
    if env.get("JENKINS_TEST_CAUSE") == "assertion":
        reasons.append("падение тестовой проверки")
    if reasons:
        return ", ".join(reasons)
    if env["CI_BUILD_RESULT"] == "SUCCESS":
        return "успешно"
    if env.get("TESTS_OUTCOME") == "skipped":
        return "ошибка до запуска тестов"
    return "ошибка Jenkins Pipeline"


def build_message(metadata: dict[str, str], counts: dict[str, int] | None,
                  results_error: str | None) -> str:
    lines = [
        f"Проект: {metadata['project']}",
        f"CI: {metadata['ci']}",
        f"Ветка: {metadata['branch']}",
        f"Коммит: {metadata['sha'][:7] or 'неизвестен'}",
        f"Статус запуска: {metadata['status']}",
    ]
    if metadata.get("build_result"):
        lines.append(f"Статус сборки: {metadata['build_result']}")
    if metadata.get("compile_status") == "failure":
        lines.extend(["Компиляция тестов завершилась ошибкой.", "Тесты не запускались."])
    elif metadata.get("tests_not_run") == "true":
        lines.append("Тесты не запускались.")
    if metadata.get("statistics_warning") == "true":
        lines.append("Статистика тестов недоступна: не удалось скачать JUnit XML.")
    elif metadata.get("compile_status") != "failure" and metadata.get("tests_not_run") != "true" and results_error:
        lines.append(f"Статистика тестов недоступна: {results_error}.")
    elif metadata.get("compile_status") != "failure" and metadata.get("tests_not_run") != "true" and counts is not None:
        if counts["tests"] == 0:
            lines.append("Выполнено 0 тестов.")
        else:
            lines.extend([
                f"Тестов: {counts['tests']}", f"Успешно: {counts['passed']}",
                f"Падения: {counts['failed']}", f"Ошибки: {counts['errors']}",
                f"Пропущено: {counts['skipped']}",
            ])
    lines.append(f"Запуск CI: {metadata['run_url']}")
    if metadata.get("pages_published") == "true" and metadata.get("pages_url"):
        lines.append(f"Отчёт Allure: {metadata['pages_url']}")
    return "\n".join(lines)


def send_message(token: str, chat_id: str, message: str) -> tuple[bool, str]:
    """Send one message and return a diagnostic that cannot reveal secrets."""
    url = "https://api.telegram.org/bot" + urllib.parse.quote(token, safe="") + "/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": chat_id, "text": message, "disable_web_page_preview": "true",
    }).encode()
    request = urllib.request.Request(url, data=payload, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            body = json.loads(response.read().decode("utf-8"))
            if response.status != 200 or not isinstance(body, dict) or body.get("ok") is not True:
                return False, "Telegram API отклонил уведомление"
    except urllib.error.HTTPError:
        return False, "Telegram API вернул HTTP-ошибку"
    except (urllib.error.URLError, TimeoutError, OSError):
        return False, "Не удалось отправить уведомление в Telegram"
    except (ValueError, UnicodeError):
        return False, "Telegram API вернул некорректный ответ"
    return True, "Уведомление отправлено"


def send_photo(token: str, chat_id: str, photo: bytes, caption: str,
               keyboard: dict[str, list[list[dict[str, str]]]]) -> tuple[bool, str]:
    """Send one PNG card with a caption and Telegram inline keyboard."""
    boundary = "----TelegramCard-" + uuid.uuid4().hex
    url = "https://api.telegram.org/bot" + urllib.parse.quote(token, safe="") + "/sendPhoto"
    fields = {
        "chat_id": chat_id,
        "caption": caption,
        "reply_markup": json.dumps(keyboard, ensure_ascii=False),
    }
    chunks = []
    for name, value in fields.items():
        chunks.extend([
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n".encode(),
            value.encode("utf-8"), b"\r\n",
        ])
    chunks.extend([
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"ci-result.png\"\r\nContent-Type: image/png\r\n\r\n".encode(),
        photo, f"\r\n--{boundary}--\r\n".encode(),
    ])
    request = urllib.request.Request(
        url, data=b"".join(chunks), method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            body = json.loads(response.read().decode("utf-8"))
            if response.status != 200 or not isinstance(body, dict) or body.get("ok") is not True:
                return False, "Telegram API отклонил графическое уведомление"
    except urllib.error.HTTPError:
        return False, "Telegram API вернул HTTP-ошибку"
    except (urllib.error.URLError, TimeoutError, OSError):
        return False, "Не удалось отправить графическое уведомление в Telegram"
    except (ValueError, UnicodeError):
        return False, "Telegram API вернул некорректный ответ"
    return True, "Графическое уведомление отправлено"


def _keyboard(metadata: dict[str, str]) -> dict[str, list[list[dict[str, str]]]]:
    buttons = []
    if metadata.get("pages_published") == "true" and metadata.get("pages_url"):
        buttons.append({"text": "Allure Report", "url": metadata["pages_url"]})
    buttons.append({"text": "CI Run", "url": metadata["run_url"]})
    return {"inline_keyboard": [buttons]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--junit-dir", type=Path, default=Path("junit-results"))
    parser.add_argument("--project", default=os.getenv("CI_PROJECT", "getting-started-java"))
    parser.add_argument("--ci", default=os.getenv("CI_SYSTEM", "GitHub Actions"))
    parser.add_argument("--branch", default=os.getenv("CI_BRANCH", "unknown"))
    parser.add_argument("--sha", default=os.getenv("CI_SHA", "unknown"))
    parser.add_argument("--run-url", default=os.getenv("CI_RUN_URL", "unknown"))
    parser.add_argument("--pages-published", default=os.getenv("CI_PAGES_PUBLISHED", "false"))
    parser.add_argument("--pages-url", default=os.getenv("CI_PAGES_URL", ""))
    args = parser.parse_args(argv)

    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("::warning::Telegram-уведомление пропущено: не заданы необходимые Secrets.")
        return 0

    counts, results_error = read_junit(args.junit_dir)
    env = dict(os.environ)
    if env.get("JUNIT_DOWNLOAD_OUTCOME") == "failure":
        print("::warning::Не удалось скачать JUnit XML; статистика тестов не приводится.")
        counts, results_error = None, "Не удалось скачать JUnit XML"
    metadata = {
        "project": args.project, "ci": args.ci, "branch": args.branch,
        "sha": args.sha, "run_url": args.run_url,
        "status": determine_status(env, counts, results_error),
        "build_result": env.get("CI_BUILD_RESULT", ""),
        "compile_status": env.get("COMPILE_OUTCOME", ""),
        "tests_not_run": str(env.get("TESTS_OUTCOME") == "skipped").lower(),
        "statistics_warning": str(env.get("JUNIT_DOWNLOAD_OUTCOME") == "failure").lower(),
        "started_at": os.getenv("CI_STARTED_AT", ""),
        "test_duration": os.getenv("CI_TEST_DURATION", ""),
        "pages_published": args.pages_published, "pages_url": args.pages_url,
    }
    message = build_message(metadata, counts, results_error)
    if build_card is None:
        print("::warning::PNG-карточка недоступна; отправляется текстовое уведомление.")
        sent, diagnostic = send_message(token, chat_id, message)
    else:
        try:
            photo = build_card(metadata, counts, results_error, {
                "compile": env.get("COMPILE_OUTCOME", ""),
                "tests": env.get("TESTS_OUTCOME", ""),
                "quality": env.get("RESULTS_OUTCOME", ""),
                "report": env.get("REPORT_OUTCOME", ""),
                "deploy": env.get("DEPLOY_JOB_RESULT", ""),
            })
        except (CardError, OSError, ValueError):
            print("::warning::Не удалось сформировать PNG-карточку; отправляется текстовое уведомление.")
            sent, diagnostic = send_message(token, chat_id, message)
        else:
            caption = f"{metadata['status']} · {args.project} · {args.branch} · {args.sha[:7]}"
            sent, diagnostic = send_photo(token, chat_id, photo, caption, _keyboard(metadata))
    if not sent:
        print(f"::warning::{diagnostic}")
        return 0
    print(diagnostic)
    return 0


if __name__ == "__main__":
    sys.exit(main())
