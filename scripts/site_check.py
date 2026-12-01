#!/usr/bin/env python3
"""Проверка сайта Edunation Academy глазами админа, учителя и ученика.

Программа сама открывает браузер и проходит сценарий: админ создаёт тестовый
курс и назначает учителя, новый тестовый ученик регистрируется и подаёт
заявку, учитель одобряет её, создаёт раздел, урок, мини-тест и домашку со
сроком, ученик всё проходит, учитель проверяет и ставит оценку, проверяется
корзина. В конце всё тестовое убирается.

Пароли вводятся здесь, в терминале, скрыто, и никуда не отправляются, кроме
самого сайта. Результат: таблица ✅/❌ в терминале, файл report.txt и
скриншоты каждого шага в папке edunation-check-<дата>.

Запуск:
    python3 site_check.py            # браузер работает невидимо
    python3 site_check.py --show     # видно, что делает браузер
"""

import argparse
import getpass
import os
import random
import re
import string
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

KZ = timezone(timedelta(hours=5))
STAMP = datetime.now(KZ).strftime("%d.%m %H:%M")
COURSE = f"Тест курс {STAMP}"
SECTION = "Тест раздел"
LESSON = "Тест урок"
VIDEO = "https://www.youtube.com/watch?v=aircAruvnKk"
DEADLINE_MIN = 6  # минут от начала части 3 до срока сдачи

results: list[tuple[str, str, str]] = []  # (номер, название, итог)
OUT: Path
flags = {"admin": False, "student": False, "teacher": False, "course": False, "lesson": False, "hw": False, "submitted": False}
ctx_info: dict = {}
ARGS = None


class Skip(Exception):
    pass


def need(*names):
    missing = [n for n in names if not flags.get(n)]
    if missing:
        raise Skip("пропущено: не выполнен предыдущий шаг (" + ", ".join(missing) + ")")


def step(no, title, page, fn):
    print(f"  {no:>4}  {title} … ", end="", flush=True)
    try:
        fn()
        results.append((no, title, "✅"))
        print("✅")
        shot(page, f"{no}-ok")
        return True
    except Skip as e:
        results.append((no, title, f"⏭  {e}"))
        print(f"⏭  {e}")
        return False
    except Exception as e:  # noqa: BLE001
        msg = str(e).split("\n")[0][:160]
        results.append((no, title, f"❌ {msg}"))
        print(f"❌ {msg}")
        shot(page, f"{no}-ОШИБКА")
        with open(OUT / "errors.log", "a", encoding="utf-8") as f:
            f.write(f"\n===== {no} {title}\n{traceback.format_exc()}\n")
        return False


def shot(page, name):
    try:
        page.screenshot(path=str(OUT / f"{name.replace('.', '_')}.png"), full_page="ОШИБКА" in name)
    except Exception:  # noqa: BLE001
        pass


def norm_phone(raw: str) -> str:
    d = re.sub(r"\D", "", raw)
    if len(d) == 11 and d[0] in "78":
        d = d[1:]
    if len(d) != 10:
        sys.exit(f"Номер «{raw}» не похож на казахстанский (нужно 10 цифр после +7).")
    return d


def go(page, url):
    """Открыть страницу; при медленной связи (VPN) — до 3 попыток."""
    last = None
    for attempt in range(3):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=90000)
            return
        except PWTimeout as e:
            last = e
            print(f"(медленно, повтор {attempt + 2}/3) ", end="", flush=True)
    raise last


def login(page, base, phone, password):
    go(page, base + "/login")
    page.fill('input[inputmode="tel"]', phone)
    page.fill('input[type="password"]', password)
    page.click('button[type="submit"]')
    try:
        page.wait_for_url(lambda u: "/login" not in u, timeout=60000)
    except PWTimeout:
        err = page.locator('[role="alert"], .text-clay, .text-red-700').first
        text = err.inner_text() if err.count() else "страница входа не пропустила"
        raise RuntimeError(f"вход не удался: {text}")
    page.wait_for_load_state("load")


API = ""


def api(page, method, path, body=None):
    """Запрос к API от имени того, кто вошёл в этой вкладке."""
    return page.evaluate(
        """async ([api, m, p, b]) => {
            const r = await fetch(api + '/auth/refresh', {method: 'POST', credentials: 'include'});
            const t = (await r.json()).access_token;
            const res = await fetch(api + p, {method: m, credentials: 'include',
                headers: {'Authorization': 'Bearer ' + t, 'Content-Type': 'application/json'},
                body: b ? JSON.stringify(b) : undefined});
            let data = null; try { data = await res.json(); } catch (e) {}
            return {status: res.status, data};
        }""",
        [API, method, path, body],
    )


def main():
    global OUT, API
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="https://edunationacademy.kz")
    ap.add_argument("--api", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--deadline", type=int, default=DEADLINE_MIN, help="через сколько минут срок сдачи тестовой домашки")
    ap.add_argument("--show", action="store_true", help="показывать окно браузера")
    ap.add_argument("--keep", action="store_true", help="не убирать тестовые данные в конце")
    ap.add_argument("--slow", type=int, default=0, help="замедление каждого действия, мс")
    args = ap.parse_args()
    global ARGS
    ARGS = args
    base = args.base.rstrip("/")
    API = (args.api or base + "/api/v1").rstrip("/")

    print("\nПроверка сайта", base)
    print("Введите данные. Пароли не отображаются при вводе — это нормально.\n")
    admin_phone = norm_phone(input("  Телефон АДМИНИСТРАТОРА: "))
    admin_pass = getpass.getpass("  Пароль администратора: ")
    teacher_phone = norm_phone(input("  Телефон УЧИТЕЛЯ (существующий аккаунт учителя): "))
    teacher_pass = getpass.getpass("  Пароль учителя: ")

    student_phone = "70" + "".join(random.choices(string.digits, k=8))
    student_pass = "".join(random.choices(string.ascii_letters + string.digits, k=14))
    student_last = "Ученик " + datetime.now(KZ).strftime("%H%M")

    OUT = Path(f"edunation-check-{datetime.now(KZ):%Y-%m-%d_%H-%M}")
    OUT.mkdir(exist_ok=True)
    print(f"\nТестовый курс: «{COURSE}», тестовый ученик: Тест {student_last} (+7{student_phone})")
    print(f"Скриншоты: {OUT.resolve()}\n")

    with sync_playwright() as pw:
        exe = os.environ.get("EDU_CHROMIUM") or None
        try:
            browser = pw.chromium.launch(headless=not args.show, slow_mo=args.slow, executable_path=exe)
        except Exception:
            # Браузер playwright не скачан (например, из Китая) — берём системный Chromium.
            system = next((p for p in ("/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome") if os.path.exists(p)), None)
            if not system:
                sys.exit("Не найден браузер. Установите: sudo apt install -y chromium")
            browser = pw.chromium.launch(headless=not args.show, slow_mo=args.slow, executable_path=system)
        common = dict(locale="ru-RU", timezone_id="Asia/Almaty")
        A = browser.new_context(viewport={"width": 1366, "height": 900}, **common).new_page()
        T = browser.new_context(viewport={"width": 1366, "height": 900}, **common).new_page()
        S = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, **common).new_page()
        for p in (A, T, S):
            p.on("dialog", lambda d: d.accept())
            p.set_default_timeout(45000)
            p.set_default_navigation_timeout(90000)
        errors_5xx: list[str] = []
        for who, p in (("админ", A), ("учитель", T), ("ученик", S)):
            p.on("response", lambda r, who=who: errors_5xx.append(f"{who}: {r.status} {r.url}") if r.status >= 500 else None)
            p.on("pageerror", lambda e, who=who: errors_5xx.append(f"{who}: ошибка на странице: {str(e)[:120]}"))

        # ── Часть 1. Администратор ─────────────────────────────────────────
        print("Часть 1. Администратор")

        def s1_1():
            login(A, base, admin_phone, admin_pass)
            A.locator('a[href="/admin"]').first.wait_for()
            flags["admin"] = True
        step("1.1", "Вход администратора, есть «Админ-панель»", A, s1_1)

        def s1_2():
            need("admin")
            go(A, base + "/admin")
            A.get_by_role("button", name="Категории").first.click()
            A.get_by_label("Новая категория").fill(COURSE)
            A.get_by_role("button", name="Создать").click()
            A.get_by_text(COURSE, exact=True).first.wait_for()
            flags["course"] = True
        step("1.2", f"Создан курс «{COURSE}»", A, s1_2)

        def s1_3():
            need("course")
            r = api(A, "GET", "/admin/users?role=teacher&per_page=100")
            items = (r["data"] or {}).get("items", [])
            teacher = next((u for u in items if re.sub(r"\D", "", u["phone"]).endswith(teacher_phone)), None)
            if not teacher:
                raise RuntimeError("учитель с таким телефоном не найден среди учителей")
            ctx_info["teacher_id"] = teacher["id"]
            ctx_info["teacher_name"] = f"{teacher['first_name']} {teacher['last_name']}"
            card = A.get_by_text(COURSE, exact=True).first.locator("xpath=ancestor::*[.//select][1]")
            card.locator("select").select_option(value=str(teacher["id"]))
            card.get_by_role("button", name="Назначить").click()
            card.get_by_text(teacher["first_name"]).first.wait_for()
        step("1.3", "Учитель назначен на курс", A, s1_3)

        def s1_4():
            need("admin")
            A.get_by_role("button", name="Пользователи").first.click()
            A.get_by_placeholder(re.compile("Поиск по имени")).fill(teacher_phone)
            A.wait_for_timeout(1200)
            role = A.locator('select[aria-label="Роль"]').filter(visible=True).first
            role.wait_for()
            if role.input_value() != "teacher":
                raise RuntimeError(f"у этого пользователя роль «{role.input_value()}», а не учитель")
        step("1.4", "Учитель виден в списке пользователей", A, s1_4)

        # ── Часть 2. Ученик регистрируется ─────────────────────────────────
        print("Часть 2. Ученик (телефон)")

        def s2_1():
            go(S, base + "/register")
            S.get_by_label("Имя").fill("Тест")
            S.get_by_label("Фамилия").fill(student_last)
            S.get_by_label("Телефон").fill(student_phone)
            S.get_by_label("Пароль").fill(student_pass)
            S.get_by_role("button", name="Зарегистрироваться").click()
            S.wait_for_url(lambda u: "/register" not in u, timeout=60000)
            flags["student"] = True
        step("2.1", "Регистрация нового ученика", S, s2_1)

        def s2_2():
            need("student", "course")
            go(S, base + "/catalog")
            S.wait_for_load_state("load")
            S.get_by_text(COURSE, exact=True).first.click()
            S.get_by_role("button", name="Подать заявку").first.click()
            S.get_by_text(re.compile("рассмотрени", re.I)).first.wait_for()
        step("2.2", "Заявка на курс подана", S, s2_2)

        # ── Часть 3. Учитель готовит урок ──────────────────────────────────
        print("Часть 3. Учитель готовит урок")

        def s3_1():
            login(T, base, teacher_phone, teacher_pass)
            go(T, base + "/teacher")
            T.wait_for_load_state("load")
            T.get_by_role("heading", name=re.compile("Доброе|Добрый")).wait_for()
            # подсказки первого входа, если показались
            if T.get_by_role("button", name="Пропустить").count():
                T.get_by_role("button", name="Пропустить").click()
            T.get_by_text(re.compile("заявк", re.I)).first.wait_for()
            flags["teacher"] = True
        step("3.1", "Вход учителя, «Сегодня» показывает заявку", T, s3_1)

        def s3_2():
            need("teacher", "student")
            go(T, base + "/teacher/applications")
            row = T.locator("li").filter(has_text=student_last).first
            row.get_by_role("button", name="Одобрить").click()
            row.wait_for(state="detached")
        step("3.2", "Заявка одобрена", T, s3_2)

        def s3_3():
            need("teacher", "course")
            go(T, base + "/teacher/categories")
            T.get_by_text(COURSE, exact=True).first.click()
            T.wait_for_url(re.compile(r"/teacher/categories/\d+"))
            ctx_info["category_id"] = int(re.search(r"/categories/(\d+)", T.url).group(1))
            T.wait_for_load_state("load")
        step("3.3", "Курс открыт в «Мои курсы»", T, s3_3)

        def s3_4():
            need("teacher", "course")
            T.get_by_label("Новый раздел").fill(SECTION)
            T.get_by_role("button", name="Добавить", exact=True).click()
            T.get_by_role("heading", name=SECTION).wait_for()
        step("3.4", "Раздел создан", T, s3_4)

        def s3_5():
            need("teacher", "course")
            T.get_by_role("button", name=re.compile("Добавить урок в раздел")).first.click()
            T.get_by_label("Название урока").fill(LESSON)
            T.get_by_label(re.compile("Видео с YouTube")).fill(VIDEO)
            T.get_by_role("button", name="Создать урок").click()
            T.locator("li button[aria-expanded]", has_text=LESSON).first.wait_for()
            flags["lesson"] = True
        step("3.5", "Урок с видео YouTube создан", T, s3_5)

        def s3_6():
            need("lesson")
            row = T.locator("li button[aria-expanded]", has_text=LESSON).first
            if row.get_attribute("aria-expanded") != "true":
                row.click()
            T.get_by_role("navigation", name="Шаги урока").wait_for()
            row.get_by_text("YouTube").first.wait_for()
        step("3.6", "Урок открывается по шагам, есть метка YouTube", T, s3_6)

        def s3_8():
            need("lesson")
            T.get_by_role("navigation", name="Шаги урока").get_by_role("button", name=re.compile("Мини-тест")).click()
            pane = T.locator("section", has_text="Мини-тест урока").filter(visible=True).first
            pane.get_by_role("button", name="Добавить вопрос").click()
            editor = T.locator("form", has_text="Новый вопрос").first
            editor.locator("textarea").first.fill("2 + 2 = ?")
            T.get_by_placeholder("Вариант А").fill("4")
            T.get_by_placeholder("Вариант Б").fill("5")
            if T.get_by_placeholder("Вариант В").count():
                T.get_by_placeholder("Вариант В").fill("6")
            T.get_by_role("button", name=re.compile("^Вариант А — ")).click()
            editor.get_by_role("button", name="Добавить вопрос").click()
            editor.wait_for(state="detached", timeout=15000)  # редактор закрылся = вопрос сохранён
            pane.locator("article", has_text="2 + 2 = ?").first.wait_for()
        step("3.8", "Вопрос мини-теста добавлен", T, s3_8)

        def card(n):
            return T.locator(f'article[aria-label^="Задание {n}:"]')

        def saved(n):
            card(n).get_by_text("✓ Сохранено").wait_for(timeout=15000)

        def add_task(label):
            T.locator("#hw-add-title").locator("..").get_by_role("button", name=re.compile("^" + label)).click()

        def s3_9():
            need("lesson")
            T.get_by_role("navigation", name="Шаги урока").get_by_role("button", name=re.compile("Домашка")).click()
            T.locator("#hw-tasks-title").wait_for()
            add_task("Заполните пропуски")
            c = card(1)
            c.get_by_label("Текст задания").fill("Абай родился в 1845 году")
            c.get_by_role("button", name="1845", exact=True).click()
            saved(1)
            flags["hw"] = True
        step("3.9", "Домашка: «Заполните пропуски»", T, s3_9)

        def s3_10():
            need("hw")
            add_task("Выбор одного ответа")
            c = card(2)
            c.get_by_label("Вопрос").fill("Столица Казахстана?")
            c.get_by_label("Текст варианта 1").fill("Астана")
            c.get_by_label("Текст варианта 2").fill("Шымкент")
            if c.get_by_label("Текст варианта 3").count():
                c.get_by_label("Текст варианта 3").fill("Алматы")
            saved(2)
        step("3.10", "Домашка: «Выбор одного ответа»", T, s3_10)

        def s3_11():
            need("hw")
            add_task("Развёрнутый ответ")
            card(3).get_by_label("Тема или вопрос").fill("Почему важно учиться?")
            saved(3)
        step("3.11", "Домашка: эссе (проверяет учитель)", T, s3_11)

        def s3_12():
            need("hw")
            due = datetime.now(KZ) + timedelta(minutes=ARGS.deadline)
            ctx_info["deadline"] = due
            T.get_by_role("switch", name="Срок сдачи").click()
            T.get_by_label("Дата срока сдачи").fill(due.strftime("%Y-%m-%d"))
            T.get_by_label("Время срока сдачи").fill(due.strftime("%H:%M"))
            T.locator('section[aria-labelledby="hw-settings-title"]').get_by_text("✓ Сохранено").wait_for(timeout=15000)
            href = T.get_by_role("link", name=re.compile("Результаты учеников")).get_attribute("href")
            ctx_info["lesson_id"] = int(re.search(r"/lessons/(\d+)/", href).group(1))
        step("3.12", f"Срок сдачи через {ARGS.deadline} мин. сохранён", T, s3_12)

        def s3_13():
            need("teacher")
            T.locator('[data-tour="font-size"]').filter(visible=True).first.click()
            T.locator('[data-tour="help"]').filter(visible=True).first.click()
            T.get_by_role("button", name=re.compile("Как продлить срок")).click()
            T.get_by_text("Личный срок сдачи").first.wait_for()
            T.get_by_role("button", name="Закрыть").click()
            for _ in range(2):  # вернуть обычный размер текста
                T.locator('[data-tour="font-size"]').filter(visible=True).first.click()
        step("3.13", "Кнопки «A+» и «Помощь»", T, s3_13)

        # ── Часть 4. Ученик проходит урок ──────────────────────────────────
        print("Часть 4. Ученик проходит урок (телефон)")
        lesson_url = lambda: f"{base}/lessons/{ctx_info.get('lesson_id')}"

        def s4_1():
            need("student", "lesson")
            if "lesson_id" not in ctx_info:
                raise Skip("неизвестен номер урока")
            go(S, lesson_url())
            S.get_by_role("heading", name=LESSON).first.wait_for()
            S.get_by_text("Мини-тест").first.wait_for()
        step("4.1", "Урок открывается у ученика", S, s4_1)

        def s4_2():
            need("student", "lesson")
            S.get_by_role("button", name="Начать тест").click()
            S.get_by_text("4", exact=True).first.click()
            S.get_by_role("button", name="Отправить тест").click()
            S.get_by_role("button", name="Пройти ещё раз").first.wait_for()
            flags["minitest"] = True
        step("4.2", "Мини-тест пройден", S, s4_2)

        def s4_3():
            need("student", "hw")
            S.get_by_role("button", name="Начать").click()
            S.get_by_text("Задание 1", exact=True).wait_for()
        step("4.3", "Домашка началась", S, s4_3)

        def s4_4():
            need("student", "hw")
            S.get_by_label("Пропуск 1").fill("1845")
            S.get_by_text("Астана", exact=True).click()
            S.get_by_placeholder("Напишите ответ здесь").fill("Учиться важно, чтобы понимать мир и выбрать профессию.")
            S.wait_for_timeout(2500)
            S.get_by_role("button", name="Отправить ответы").click()
            if S.get_by_role("button", name="Да, отправить").count():
                S.get_by_role("button", name="Да, отправить").click()
            S.get_by_text("Ответы отправлены.").wait_for()
            flags["submitted"] = True
        step("4.4", "Домашка отправлена", S, s4_4)

        def s4_5():
            need("student")
            go(S, base + "/tests")
            S.get_by_text(LESSON).first.wait_for()
            S.get_by_text("Пройден").first.wait_for()
        step("4.5", "«Мои тесты»: урок пройден", S, s4_5)

        # ── Часть 5. Учитель проверяет ─────────────────────────────────────
        print("Часть 5. Учитель проверяет")

        def s5_1():
            need("teacher", "submitted")
            go(T, base + "/teacher")
            T.get_by_text(re.compile("новый результат|новых результат", re.I)).first.wait_for()
            T.get_by_text("Ждут вашей оценки").first.wait_for()
        step("5.1", "«Сегодня»: новый результат и работа на проверку", T, s5_1)

        def s5_2():
            need("teacher", "submitted")
            go(T, f"{base}/teacher/lessons/{ctx_info['lesson_id']}/homework")
            T.get_by_text(student_last).first.wait_for()
        step("5.2", "Страница «Результаты учеников»", T, s5_2)

        def s5_3():
            need("teacher", "submitted")
            T.locator("div", has_text=student_last).get_by_role("button", name="Подробнее").first.click()
            T.get_by_label("Баллы:").first.fill("1")
            T.get_by_role("button", name="Сохранить баллы").first.click()
            T.get_by_text("Баллы сохранены.").wait_for()
        step("5.3", "Эссе оценено", T, s5_3)

        def s5_4():
            need("teacher", "submitted")
            T.get_by_role("button", name="Изменить оценку").click()
            T.get_by_label("Новая оценка").fill("90")
            T.get_by_label(re.compile("Комментарий для ученика")).fill("Молодец")
            T.get_by_role("button", name="Сохранить оценку").click()
            T.get_by_text("Оценка изменена на 90/100.").wait_for()
        step("5.4", "Своя оценка 90 с комментарием", T, s5_4)

        def s5_5():
            need("teacher", "submitted")
            T.get_by_role("button", name="Отменить решение").click()
            T.get_by_text("Решение отменено.").wait_for()
        step("5.5", "Решение отменено", T, s5_5)

        def s5_6():
            need("teacher", "submitted")
            T.get_by_role("button", name="Проблемные места").click()
            T.get_by_text(re.compile("Ошибок нет|ошиблись|из \\d")).first.wait_for()
        step("5.6", "Вкладка «Проблемные места»", T, s5_6)

        # ── Часть 6. Ученик после срока ────────────────────────────────────
        print("Часть 6. Ученик после срока")

        def s6_1():
            need("submitted")
            due = ctx_info["deadline"]
            wait = (due - datetime.now(KZ)).total_seconds() + 20
            if wait > 0:
                print(f"(ждём срок сдачи ~{int(wait)} с) ", end="", flush=True)
                time.sleep(wait)
            go(S, lesson_url())
            S.get_by_text("Разбор вашей лучшей попытки").first.wait_for()
            S.get_by_text("ваш выбор").filter(visible=True).first.wait_for()
        step("6.1", "После срока: оценка и разбор с правильными ответами", S, s6_1)

        def s6_2():
            need("student", "submitted")
            S.get_by_role("button", name="Уведомления").click()
            S.get_by_text(re.compile("проверил домашку|изменил оценку|домашк", re.I)).first.wait_for()
        step("6.2", "Уведомление о проверке пришло", S, s6_2)

        # ── Часть 7. Корзина ───────────────────────────────────────────────
        print("Часть 7. Корзина")

        def open_course():
            go(T, f"{base}/teacher/categories/{ctx_info['category_id']}")
            T.wait_for_load_state("load")

        def open_lesson():
            row = T.locator("li button[aria-expanded]", has_text=LESSON).first
            if row.get_attribute("aria-expanded") != "true":
                row.click()

        def s7_1():
            need("lesson")
            open_course()
            open_lesson()
            T.get_by_role("button", name="Удалить урок").click()
            T.get_by_text(re.compile("перенесён в корзину")).first.wait_for()
        step("7.1", "Урок удалён, есть «Отменить»", T, s7_1)

        def s7_2():
            need("lesson")
            T.get_by_role("button", name="Отменить").click()
            T.get_by_text(re.compile("восстановлен")).first.wait_for()
            T.locator("li button[aria-expanded]", has_text=LESSON).first.wait_for()
        step("7.2", "«Отменить» вернул урок", T, s7_2)

        def s7_3():
            need("lesson")
            open_lesson()
            T.get_by_role("button", name="Удалить урок").click()
            T.get_by_text(re.compile("перенесён в корзину")).first.wait_for()
            go(T, base + "/teacher/trash")
            T.get_by_text(LESSON).first.wait_for()
        step("7.3", "Урок в «Корзине»", T, s7_3)

        def s7_4():
            need("lesson")
            T.locator("li", has_text=LESSON).get_by_role("button", name="Восстановить").first.click()
            T.get_by_text(re.compile("восстановлен")).first.wait_for()
            open_course()
            T.locator("li button[aria-expanded]", has_text=LESSON).first.wait_for()
            if flags.get("minitest"):
                go(S, base + "/tests")
                S.get_by_text("Пройден").first.wait_for()
        step("7.4", "«Восстановить»: урок на месте, результат ученика сохранён", T, s7_4)

        # ── Уборка ─────────────────────────────────────────────────────────
        if args.keep:
            print("\n--keep: тестовые данные оставлены.")
        else:
            print("Уборка")

            def c1():
                need("teacher", "course")
                open_course()
                T.get_by_role("button", name="Удалить раздел").first.click()
                T.wait_for_timeout(1200)
                go(T, base + "/teacher/trash")
                item = T.locator("li", has_text=SECTION).first
                item.get_by_role("button", name="Удалить навсегда").click()
                item.get_by_role("button", name="Да, удалить навсегда").click()
                T.get_by_text("Корзина пуста").wait_for()
            step("У.1", "Тестовый раздел удалён навсегда", T, c1)

            def c2():
                need("admin")
                if ctx_info.get("category_id") and ctx_info.get("teacher_id"):
                    api(A, "DELETE", f"/admin/categories/{ctx_info['category_id']}/teachers/{ctx_info['teacher_id']}")
                if ctx_info.get("category_id"):
                    r = api(A, "PATCH", f"/admin/categories/{ctx_info['category_id']}", {"is_active": False})
                    if r["status"] != 200:
                        raise RuntimeError(f"не удалось скрыть курс: {r['status']}")
            step("У.2", "Тестовый курс скрыт, учитель отвязан", A, c2)

            def c3():
                need("admin", "student")
                r = api(A, "GET", "/admin/users?role=student&per_page=50")
                me = next((u for u in (r["data"] or {}).get("items", []) if re.sub(r"\D", "", u["phone"]).endswith(student_phone)), None)
                if not me:
                    raise RuntimeError("тестовый ученик не найден")
                r = api(A, "PATCH", f"/admin/users/{me['id']}", {"is_active": False})
                if r["status"] != 200:
                    raise RuntimeError(f"не удалось заблокировать: {r['status']}")
            step("У.3", "Тестовый ученик заблокирован", A, c3)

        browser.close()

    # ── Итог ──────────────────────────────────────────────────────────────
    ok = sum(1 for r in results if r[2] == "✅")
    bad = [r for r in results if r[2].startswith("❌")]
    lines = ["", "=" * 70, f"ИТОГ: {ok} из {len(results)} шагов прошли", "=" * 70]
    lines += [f"{no:>5}  {res[:2]}  {title}" + (f"\n        {res[2:].strip()}" if not res.startswith("✅") else "") for no, title, res in results]
    if errors_5xx:
        lines += ["", "Ошибки сервера / страницы:"] + [f"  - {e}" for e in errors_5xx[:20]]
    lines += ["", f"Скриншоты: {OUT.resolve()}"]
    if bad:
        lines += ["Пришлите эту таблицу и скриншоты *-ОШИБКА.png."]
    report = "\n".join(lines)
    print(report)
    (OUT / "report.txt").write_text(report, encoding="utf-8")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
