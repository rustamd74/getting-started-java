"""Render a compact Telegram CI result card as PNG using Pillow."""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


WIDTH = 1080
MARGIN = 56
BG = "#111821"
PANEL = "#1B2632"
PANEL_LIGHT = "#243240"
TEXT = "#F4F7FA"
MUTED = "#A8B4C1"
COLORS = {"passed": "#28C878", "failed": "#F0525F", "broken": "#F59E42", "skipped": "#8995A3"}
NEUTRAL = "#657383"


class CardError(RuntimeError):
    """The card cannot be rendered, for example because no Cyrillic font exists."""


def _font_paths() -> tuple[list[Path], list[Path]]:
    if os.name == "nt":
        root = Path("C:/Windows/Fonts")
        return ([root / "arial.ttf", root / "segoeui.ttf", root / "tahoma.ttf"],
                [root / "arialbd.ttf", root / "segoeuib.ttf", root / "tahomabd.ttf"])
    return (
        [Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
         Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
         Path("/usr/share/fonts/truetype/freefont/FreeSans.ttf")],
        [Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
         Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
         Path("/usr/share/fonts/truetype/freefont/FreeSansBold.ttf")],
    )


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    regular, bold_paths = _font_paths()
    candidates = bold_paths if bold else regular
    candidates += regular if bold else []
    for path in candidates:
        if path.is_file():
            try:
                font = ImageFont.truetype(str(path), size=size)
                # Verify that a real TrueType font can render Cyrillic.
                if font.getmask("Проверка кириллицы").getbbox():
                    return font
            except OSError:
                continue
    raise CardError("Не найден доступный TrueType-шрифт с поддержкой кириллицы")


def _status_style(status: str, build_result: str = "") -> tuple[str, str]:
    normalized = status.lower()
    if build_result == "SUCCESS" or (not build_result and normalized in ("успешно", "success", "build successful")):
        return "BUILD SUCCESSFUL", COLORS["passed"]
    if build_result == "ABORTED" or normalized == "отменён":
        return "BUILD CANCELLED", COLORS["broken"]
    if build_result == "UNSTABLE":
        return "BUILD FINISHED WITH ISSUES", NEUTRAL
    if normalized == "ошибка компиляции":
        return "COMPILATION ERROR", COLORS["broken"]
    if build_result == "FAILURE" or normalized in (
        "падение тестовой проверки", "ошибка выполнения тестов",
        "ошибка модульных тестов python",
        "инфраструктурная ошибка webdriver",
        "ошибка выполнения тестов без результатов", "ошибка quality gate",
        "ошибка публикации", "ошибка генерации отчёта",
        "ошибка ci после выполнения тестов", "ошибка ci, этап выполнения не определён",
    ):
        return "BUILD FAILED", COLORS["failed"]
    return "BUILD FINISHED WITH ISSUES", NEUTRAL


def _fit(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont,
         max_width: int) -> str:
    if draw.textbbox((0, 0), text, font=font)[2] <= max_width:
        return text
    suffix = "…"
    while text and draw.textbbox((0, 0), text + suffix, font=font)[2] > max_width:
        text = text[:-1]
    return text + suffix


def _pipeline_color(outcome: str | None) -> str:
    return {"success": COLORS["passed"], "failure": COLORS["failed"],
            "skipped": COLORS["skipped"], "cancelled": COLORS["broken"]}.get(outcome or "", NEUTRAL)


def _draw_donut(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], counts: dict[str, int]) -> None:
    total = counts["tests"]
    if total <= 0:
        return
    start = -90.0
    for key in ("passed", "failed", "errors", "skipped"):
        value = counts[key]
        if not value:
            continue
        extent = 360 * value / total
        draw.arc(box, start=start, end=start + extent, fill=COLORS["broken"] if key == "errors" else COLORS[key], width=38)
        start += extent


def build_card(metadata: dict[str, str], counts: dict[str, int] | None,
               results_error: str | None, pipeline: dict[str, str]) -> bytes:
    """Return a high-resolution PNG card, or raise CardError for text fallback."""
    title, accent = _status_style(metadata.get("status", ""), metadata.get("build_result", ""))
    has_counts = counts is not None and results_error is None and counts.get("tests", 0) > 0
    zero_tests = counts is not None and results_error is None and counts.get("tests", 0) == 0
    compile_error = metadata.get("compile_status") == "failure"
    tests_not_run = metadata.get("tests_not_run") == "true"
    height = 1370 if has_counts and not compile_error else 1080
    image = Image.new("RGB", (WIDTH, height), BG)
    draw = ImageDraw.Draw(image)
    try:
        title_font = _font(40, True)
        project_font = _font(38, True)
        heading_font = _font(27, True)
        body_font = _font(24)
        small_font = _font(19)
        metric_font = _font(32, True)
        center_font = _font(48, True)
        metric_label_font = _font(20, True)
        symbol_font = _font(22, True)
    except CardError:
        raise

    # Status header.
    header_colors = {
        COLORS["passed"]: "#087A48", COLORS["failed"]: "#A92735",
        COLORS["broken"]: "#A85608", NEUTRAL: "#384858",
    }
    draw.rectangle((0, 0, WIDTH, 116), fill=header_colors.get(accent, "#384858"))
    symbol_box = (MARGIN, 30, MARGIN + 52, 82)
    draw.ellipse(symbol_box, outline="#FFFFFF", width=3)
    cx, cy = (symbol_box[0] + symbol_box[2]) // 2, (symbol_box[1] + symbol_box[3]) // 2
    if accent == COLORS["passed"]:
        draw.line((cx - 12, cy, cx - 3, cy + 9, cx + 14, cy - 11), fill="#FFFFFF", width=5)
    elif accent == COLORS["failed"]:
        draw.line((cx - 10, cy - 10, cx + 10, cy + 10), fill="#FFFFFF", width=5)
        draw.line((cx + 10, cy - 10, cx - 10, cy + 10), fill="#FFFFFF", width=5)
    elif accent == COLORS["broken"]:
        draw.line((cx, cy - 12, cx, cy + 6), fill="#FFFFFF", width=5)
        draw.ellipse((cx - 2, cy + 10, cx + 2, cy + 14), fill="#FFFFFF")
    else:
        draw.text((cx, cy - 1), "?", font=symbol_font, fill="#FFFFFF", anchor="mm")
    draw.text((MARGIN + 72, 22), title, font=title_font, fill="#FFFFFF")
    draw.text((MARGIN + 72, 70), metadata.get("status", "Статус неизвестен"), font=small_font, fill="#FFFFFF")

    y = 138
    draw.rounded_rectangle((MARGIN, y, WIDTH - MARGIN, y + 166), radius=24, fill=PANEL)
    draw.text((MARGIN + 30, y + 18), _fit(draw, metadata.get("project", "Проект"), project_font, WIDTH - 2 * MARGIN - 60), font=project_font, fill=TEXT)
    draw.text((MARGIN + 30, y + 68), f"CI  {metadata.get('ci', 'CI')}", font=body_font, fill=MUTED)
    branch = _fit(draw, f"Ветка  {metadata.get('branch', 'unknown')}", body_font, 470)
    draw.text((MARGIN + 30, y + 108), branch, font=body_font, fill=TEXT)
    draw.text((WIDTH // 2 + 15, y + 108), f"SHA  {metadata.get('sha', 'unknown')[:7]}", font=body_font, fill=TEXT)
    started = metadata.get("started_at", "")
    if started:
        try:
            stamp = datetime.fromisoformat(started.replace("Z", "+00:00")).strftime("%d.%m.%Y %H:%M %Z")
        except ValueError:
            stamp = started
        start_text = _fit(draw, f"Старт UI job: {stamp}", small_font, 430)
        draw.text((MARGIN + 30, y + 139), start_text, font=small_font, fill=MUTED)
    duration = metadata.get("test_duration", "")
    if duration:
        duration_text = _fit(draw, f"Длительность тестов: {duration}", small_font, 430)
        draw.text((WIDTH // 2 + 15, y + 139), duration_text, font=small_font, fill=MUTED)
    y += 190

    if compile_error or tests_not_run:
        draw.rounded_rectangle((MARGIN, y, WIDTH - MARGIN, y + 116), radius=22, fill=PANEL)
        draw.text((MARGIN + 30, y + 18), "Тесты не запускались", font=heading_font, fill=TEXT)
        if compile_error:
            draw.text((MARGIN + 30, y + 62), "Компиляция тестов завершилась ошибкой", font=body_font, fill=COLORS["broken"])
        y += 136
    elif zero_tests:
        draw.rounded_rectangle((MARGIN, y, WIDTH - MARGIN, y + 120), radius=22, fill=PANEL)
        draw.text((MARGIN + 30, y + 36), "Выполнено 0 тестов", font=heading_font, fill=TEXT)
        y += 140
    elif has_counts:
        total = counts["tests"]
        rate = counts["passed"] / total * 100
        draw.text((MARGIN, y), "РЕЗУЛЬТАТЫ ТЕСТИРОВАНИЯ", font=heading_font, fill=TEXT)
        y += 42
        draw.rounded_rectangle((MARGIN, y, WIDTH - MARGIN, y + 410), radius=22, fill=PANEL)
        donut = (MARGIN + 48, y + 34, MARGIN + 286, y + 272)
        _draw_donut(draw, donut, counts)
        rate_text = f"{rate:.0f}%"
        rate_box = draw.textbbox((0, 0), rate_text, font=center_font)
        rate_w, rate_h = rate_box[2] - rate_box[0], rate_box[3] - rate_box[1]
        center_x, center_y = (donut[0] + donut[2]) // 2, (donut[1] + donut[3]) // 2
        draw.text((center_x - rate_w // 2, center_y - rate_h - 2), rate_text, font=center_font, fill=TEXT)
        label = "успешно"
        label_box = draw.textbbox((0, 0), label, font=small_font)
        label_w = label_box[2] - label_box[0]
        draw.text((center_x - label_w // 2, center_y + 8), label, font=small_font, fill=MUTED)

        metric_items = [
            ("TOTAL", total, TEXT), ("PASSED", counts["passed"], COLORS["passed"]),
            ("FAILED", counts["failed"], COLORS["failed"]), ("BROKEN", counts["errors"], COLORS["broken"]),
            ("SKIPPED", counts["skipped"], COLORS["skipped"]),
        ]
        start_x = MARGIN + 340
        row_w = WIDTH - MARGIN - start_x - 34
        row_h = 52
        row_gap = 8
        for index, (label, value, color) in enumerate(metric_items):
            row_y = y + 30 + index * (row_h + row_gap)
            draw.rounded_rectangle((start_x, row_y, start_x + row_w, row_y + row_h), radius=12, fill=PANEL_LIGHT)
            draw.ellipse((start_x + 14, row_y + 19, start_x + 28, row_y + 33), fill=color)
            draw.text((start_x + 42, row_y + 13), label, font=metric_label_font, fill=TEXT)
            number = str(value)
            number_box = draw.textbbox((0, 0), number, font=metric_font)
            number_w = number_box[2] - number_box[0]
            draw.text((start_x + row_w - 18 - number_w, row_y + 6), number, font=metric_font, fill=color)

        bar_y = y + 350
        bar_x = MARGIN + 34
        bar_w = WIDTH - 2 * MARGIN - 68
        for key, color in (("passed", COLORS["passed"]), ("failed", COLORS["failed"]),
                           ("errors", COLORS["broken"]), ("skipped", COLORS["skipped"])):
            value = counts[key]
            segment_w = int(bar_w * value / total)
            if value:
                draw.rectangle((bar_x, bar_y, bar_x + max(segment_w, 3), bar_y + 26), fill=color)
                bar_x += segment_w
        legend = [("Passed", "passed", COLORS["passed"]), ("Failed", "failed", COLORS["failed"]),
                  ("Broken", "errors", COLORS["broken"]), ("Skipped", "skipped", COLORS["skipped"])]
        legend_w = bar_w // 4
        for index, (label, key, color) in enumerate(legend):
            value = counts[key]
            percent = value / total * 100
            text = f"{label} {value} · {percent:.0f}%"
            draw.text((MARGIN + 34 + index * legend_w, bar_y + 31), text,
                      font=_font(18, True), fill=color)
        y += 440
    else:
        draw.rounded_rectangle((MARGIN, y, WIDTH - MARGIN, y + 120), radius=22, fill=PANEL)
        draw.text((MARGIN + 30, y + 18), "Статистика тестов недоступна", font=heading_font, fill=TEXT)
        text = results_error or "JUnit XML не содержит testcase; диаграммы не строятся."
        draw.text((MARGIN + 30, y + 66), _fit(draw, text, body_font, WIDTH - 2 * MARGIN - 60), font=body_font, fill=MUTED)
        y += 140

    # Pipeline, with actual step outcomes only.
    draw.text((MARGIN, y + 8), "PIPELINE", font=heading_font, fill=TEXT)
    y += 58
    draw.rounded_rectangle((MARGIN, y, WIDTH - MARGIN, y + 160), radius=22, fill=PANEL)
    stages = [("Compile", "compile"), ("Tests", "tests"), ("Quality Gate", "quality"), ("Report", "report"), ("Deploy", "deploy")]
    inner_x = MARGIN + 24
    gap = 13
    card_w = (WIDTH - 2 * MARGIN - 48 - gap * 4) // 5
    for index, (label, key) in enumerate(stages):
        x = inner_x + index * (card_w + gap)
        outcome = pipeline.get(key, "")
        color = _pipeline_color(outcome)
        draw.rounded_rectangle((x, y + 34, x + card_w, y + 156), radius=15, fill=PANEL_LIGHT)
        cx, cy = x + card_w // 2, y + 61
        draw.ellipse((cx - 15, cy - 15, cx + 15, cy + 15), fill=color)
        if outcome == "success":
            draw.line((cx - 8, cy, cx - 2, cy + 6, cx + 9, cy - 7), fill="#FFFFFF", width=3)
        elif outcome == "failure":
            draw.line((cx - 6, cy - 6, cx + 6, cy + 6), fill="#FFFFFF", width=3)
            draw.line((cx + 6, cy - 6, cx - 6, cy + 6), fill="#FFFFFF", width=3)
        elif outcome == "skipped":
            draw.line((cx - 7, cy, cx + 7, cy), fill="#FFFFFF", width=3)
        elif outcome == "cancelled":
            draw.line((cx - 7, cy + 7, cx + 7, cy - 7), fill="#FFFFFF", width=3)
            draw.line((cx - 5, cy - 2, cx + 5, cy - 2), fill="#FFFFFF", width=2)
        else:
            draw.text((cx, cy), "?", font=symbol_font, fill="#FFFFFF", anchor="mm")
        label_font = _font(20, True) if key != "quality" else _font(17, True)
        label_box = draw.textbbox((0, 0), label, font=label_font)
        label_x = x + max(6, (card_w - (label_box[2] - label_box[0])) // 2)
        draw.text((label_x, y + 82), label, font=label_font, fill=TEXT)
        outcome_text = outcome if outcome else "unknown"
        outcome_font = _font(17)
        outcome_box = draw.textbbox((0, 0), outcome_text, font=outcome_font)
        draw.text((x + max(4, (card_w - (outcome_box[2] - outcome_box[0])) // 2), y + 119),
                  outcome_text, font=outcome_font, fill=color)
        if index < len(stages) - 1:
            arrow_x = x + card_w + 1
            draw.line((arrow_x, y + 95, arrow_x + gap - 2, y + 95), fill=MUTED, width=3)
            draw.polygon([(arrow_x + gap - 6, y + 89), (arrow_x + gap, y + 95), (arrow_x + gap - 6, y + 101)], fill=MUTED)
    y += 178
    output = BytesIO()
    image.crop((0, 0, WIDTH, min(height, y + 54))).save(output, format="PNG", optimize=True)
    return output.getvalue()
