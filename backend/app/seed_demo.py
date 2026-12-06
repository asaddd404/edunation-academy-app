"""Resets the database and fills it with the client-presentation demo.

    docker compose exec -e DEMO_PASSWORD=DemoPass123 backend python -m app.seed_demo

What it creates: five courses whose 33 lessons each have a real YouTube
lesson, notes, homework and a mini-test, plus a test per section; PDF
presentations on three lessons; auto-checked homework (all nine task types,
with deadlines, timers, variants, the teacher's marks and decisions) on nine
lessons, the older written homework on the rest; question pools on three
tests; one lesson in the trash; an ЕНТ bank by the rules of the real exam
(compulsory subjects: single choice only; profile subjects: the fixed
25+5+5+5 structure), in Russian and Kazakh, and full five-subject
simulations; ten named
accounts -- an admin, three teachers, a "VIP" student with every course open
and every lesson unlocked, five students in different states -- and 24 more
students whose test attempts, ЕНТ simulations and homework fill the
leaderboards, the teachers' review queues and the admin panel.

Safety, as in the previous seed:

* It refuses to run when ENV=production unless `--force-production` is given:
  the first thing it does is TRUNCATE every table.
* The password comes from DEMO_PASSWORD, or is generated and printed once;
  it is never a constant in the repository.

Every course and ЕНТ question is validated with the API's own schemas before
anything is written, so the demo cannot contain a question the app would
refuse to save. Scores are computed with the app's grader and XP with its
rating rules, so the leaderboards add up exactly as they would live.
"""

import asyncio
import os
import random
import secrets
import shutil
import sys
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.ent_structure import PROFILE_STRUCTURE, profile_format_problem
from app.core.question_scoring import grade_question
from app.core.rating import compute_test_xp
from app.api.v1.homework_auto import _grade_attempt, _snapshot, _summary
from app.core.homework_tasks import MANUAL_TYPES, TASK_TYPES, TaskDataError, _gap_answers, make_layout, normalize_task
from app.core.storage import HOMEWORK_DIR, PRESENTATION_DIR, UPLOAD_ROOT
from app.core.test_draw import draw_question_ids
from app.core.trash import trash_lesson
from app.database import Base, async_session_factory
from app.demo.auto_homework import AUTO_HOMEWORK, ESSAY_ANSWERS, FILE_SAMPLES, TEACHER_COMMENTS
from app.demo.courses import COURSES
from app.demo.ent_subjects import COMPULSORY_SLUGS, PROFILE_PAIRS, SUBJECTS
from app.demo.pools import LESSON_POOLS, SECTION_POOLS
from app.demo.richtext import doc as rich_doc, p as rich_p
from app.models import (
    AnswerVariant,
    Application,
    ApplicationStatusEnum,
    Category,
    Choice,
    EntAnswerVariant,
    EntChoice,
    EntLanguage,
    EntMatchPair,
    EntQuestion,
    EntQuestionType,
    EntSimulation,
    EntSimulationQuestion,
    EntSimulationStatus,
    EntSubject,
    HomeworkAttempt,
    HomeworkRecord,
    HomeworkStatusEnum,
    HomeworkSubmission,
    HomeworkTask,
    Lesson,
    MatchPair,
    Notification,
    Question,
    RoleEnum,
    Section,
    StudentRating,
    TestAttempt,
    TestAttemptStatus,
    User,
    UserDailyActivity,
    XpEvent,
    XpSource,
    teacher_categories,
)
from app.schemas.ent_question import EntQuestionIn
from app.schemas.question import QuestionIn
from app.security import hash_password

RNG_SEED = 20261023
DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD") or secrets.token_urlsafe(12)
NOW = datetime.now(timezone.utc).replace(microsecond=0)
ENT_MINUTES_PER_SUBJECT = 48  # same rule as frontend/src/utils/examDuration.ts

# --- accounts -----------------------------------------------------------------

STAFF = [
    # key, phone, first, last, role, description for the final table
    ("admin", "+77001000001", "Асель", "Нурланова", RoleEnum.admin, "Администратор: пользователи, курсы, все заявки"),
    ("erlan", "+77001000002", "Ерлан", "Жумабаев", RoleEnum.teacher, "Учитель: Математика, Математическая грамотность"),
    ("gulnara", "+77001000003", "Гульнара", "Ахметова", RoleEnum.teacher, "Учитель: История Казахстана, Грамотность чтения"),
    ("nurlan", "+77001000004", "Нурлан", "Сапаров", RoleEnum.teacher, "Учитель: Физика, Химия, Биология"),
]


@dataclass
class StudentPlan:
    key: str
    phone: str
    first: str
    last: str
    note: str
    skill: float                       # chance of answering a question right
    approved: list[str]                # course keys
    pending: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    progress: float = 0.0              # share of lessons passed per approved course
    simulations: int = 0
    activity_minutes: int = 0


KEY_STUDENTS = [
    StudentPlan("vip", "+77001000010", "Демо Ученик", "VIP", "VIP: все 5 курсов, все уроки и тесты открыты, ЕНТ-тренажёр",
                0.9, ["math", "history", "mathlit", "reading", "physics"], progress=1.0, simulations=3, activity_minutes=34),
    StudentPlan("aigerim", "+77001000011", "Айгерим", "Оспанова", "Отличница: 3 курса, в топе рейтинга",
                0.93, ["math", "mathlit", "history"], progress=0.9, simulations=7, activity_minutes=52),
    StudentPlan("daniyar", "+77001000012", "Данияр", "Ахметов", "Физика и Математика, средний уровень",
                0.74, ["physics", "math"], progress=0.6, simulations=4, activity_minutes=21),
    StudentPlan("tomiris", "+77001000013", "Томирис", "Касымова", "История и Чтение; заявка на Математику на рассмотрении",
                0.85, ["history", "reading"], pending=["math"], progress=0.7, simulations=4, activity_minutes=17),
    StudentPlan("arman", "+77001000014", "Арман", "Серикбаев", "Новичок: заявки на Математику и Физику ждут решения",
                0.6, [], pending=["math", "physics"], activity_minutes=4),
    StudentPlan("kamila", "+77001000015", "Камила", "Дюсенова", "Математика; заявка на Чтение отклонена",
                0.62, ["math"], rejected=["reading"], progress=0.4, simulations=2, activity_minutes=9),
]

BACKGROUND_NAMES = [
    ("Нурсултан", "Байжанов"), ("Аружан", "Байжанова"), ("Дархан", "Нурпейсов"), ("Сабина", "Касымова"),
    ("Мирас", "Кенжебаев"), ("Аяна", "Нурпейсова"), ("Ерасыл", "Смагулов"), ("Диана", "Смагулова"),
    ("Бекзат", "Касымов"), ("Алия", "Ержанова"), ("Дамир", "Дюсенов"), ("Жасмин", "Даулетова"),
    ("Санжар", "Тлеубердиев"), ("Гаухар", "Мухаметжанова"), ("Асет", "Сагындыков"), ("Асель", "Абенова"),
    ("Куаныш", "Толегенов"), ("Инкар", "Искакова"), ("Тимур", "Муратов"), ("Меруерт", "Салыкова"),
    ("Азамат", "Бекенов"), ("Дильназ", "Тастанова"), ("Бауыржан", "Сериков"), ("Малика", "Райымбекова"),
]

COURSE_KEYS = [c["key"] for c in COURSES]


def background_students(rng: random.Random) -> list[StudentPlan]:
    plans = []
    for i, (first, last) in enumerate(BACKGROUND_NAMES):
        approved = rng.sample(COURSE_KEYS, rng.randint(1, 3))
        rest = [k for k in COURSE_KEYS if k not in approved]
        pending = [rng.choice(rest)] if i % 6 == 0 else []
        plans.append(StudentPlan(
            f"bg{i}", f"+7700200{i + 1:04d}", first, last, "Ученик (фон для рейтинга)",
            round(rng.uniform(0.45, 0.88), 2), approved, pending=pending,
            progress=round(rng.uniform(0.15, 0.85), 2), simulations=rng.randint(0, 5),
            activity_minutes=rng.choice([0, 0, 5, 12, 18, 27, 40]),
        ))
    return plans


# --- validation -----------------------------------------------------------------


def _as_api_payload(spec: dict) -> dict:
    qtype = spec["qtype"]
    return {
        "qtype": qtype.value,
        "text": spec["text"],
        "context_text": spec.get("context"),
        "max_score": spec["max_score"],
        "choices": [{"text": t, "is_correct": c} for t, c in spec.get("choices", [])],
        "match_pairs": [{"prompt_text": a, "answer_text": b} for a, b in spec.get("pairs", [])],
        "answer_variants": spec.get("variants", []),
    }


def validate_content() -> None:
    """Every question through the API's own schema -- fails loudly before
    the database is touched."""
    problems = []
    positions = {(c["key"], si): s for c in COURSES for si, s in enumerate(c["sections"])}
    lesson_positions = {(c["key"], si, li) for c in COURSES for si, s in enumerate(c["sections"]) for li in range(len(s["lessons"]))}
    for key in list(SECTION_POOLS) + list(LESSON_POOLS) + list(AUTO_HOMEWORK) + list(PRESENTATIONS):
        if key not in positions and key not in lesson_positions:
            problems.append(f"Нет урока/раздела {key}")
    for key, pool in list(SECTION_POOLS.items()) + list(LESSON_POOLS.items()):
        for spec in pool["extra"]:
            try:
                QuestionIn.model_validate(_as_api_payload(spec))
            except Exception as e:  # noqa: BLE001
                problems.append(f"Пул {key} / {spec['text'][:60]}: {e}")
    for key, hw in AUTO_HOMEWORK.items():
        for task in hw["tasks"]:
            try:
                normalize_task(task["type"], task["prompt"], task["data"], task["points"])
            except TaskDataError as e:
                problems.append(f"Домашка {key} / {task['prompt'][:60]}: {e}")
        if hw.get("per_student") and hw["per_student"] >= len(hw["tasks"]):
            problems.append(f"Домашка {key}: вариант не меньше всех заданий")
    for course in COURSES:
        for section in course["sections"]:
            specs = [q for lesson in section["lessons"] for q in lesson["test"]] + section["test"]
            for spec in specs:
                try:
                    QuestionIn.model_validate(_as_api_payload(spec))
                except Exception as e:  # noqa: BLE001 -- collected and reported below
                    problems.append(f"{course['name']} / {spec['text'][:60]}: {e}")
    for subject in SUBJECTS:
        type_split = {}
        for language, key in (("ru", "questions"), ("kk", "questions_kk")):
            specs = subject[key]
            if subject["profile"] and len(specs) != 40:
                problems.append(f"{subject['name']} ({language}): {len(specs)} вопросов вместо 40")
            if not subject["profile"]:
                # Compulsory subject on the ЕНТ: one correct answer of four, 1 point.
                quotas = subject["quotas"]
                if quotas["multiple"] or quotas["matching"] or quotas["short"]:
                    problems.append(f"{subject['name']}: в обязательном предмете только вопросы с одним ответом")
                if len(specs) < quotas["single"]:
                    problems.append(f"{subject['name']} ({language}): {len(specs)} вопросов, меньше {quotas['single']}")
                for spec in specs:
                    if spec["qtype"] != EntQuestionType.single or len(spec["choices"]) != 4 or spec["max_score"] != 1:
                        problems.append(f"{subject['name']} ({language}) / {spec['text'][:60]}: не вопрос ЕНТ с одним ответом из 4")
            type_split[language] = sorted(spec["qtype"].value for spec in specs)
            for spec in specs:
                try:
                    q_in = EntQuestionIn.model_validate({**_as_api_payload(spec), "language": language})
                except Exception as e:  # noqa: BLE001
                    problems.append(f"ЕНТ {subject['name']} ({language}) / {spec['text'][:60]}: {e}")
                    continue
                if subject["profile"]:
                    problem = profile_format_problem(q_in.qtype, len(q_in.choices), q_in.max_score)
                    if problem:
                        problems.append(f"ЕНТ {subject['name']} ({language}) / {spec['text'][:60]}: {problem}")
            if subject["profile"]:
                # Exactly the profile structure, block by block, in order.
                expected = [qtype for qtype, count in PROFILE_STRUCTURE for _ in range(count)]
                if [spec["qtype"] for spec in specs] != expected:
                    problems.append(f"{subject['name']} ({language}): вопросы не в структуре профильного предмета 25+5+5+5")
        if type_split["ru"] != type_split["kk"]:
            problems.append(f"{subject['name']}: в казахском банке другое распределение типов вопросов")
    if problems:
        raise SystemExit("Контент не прошёл проверку схемами API:\n  " + "\n  ".join(problems))


# --- reset ----------------------------------------------------------------------


async def reset_database(db: AsyncSession) -> None:
    """TRUNCATE every table the app owns (not alembic_version), restarting ids."""
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    await db.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    await db.commit()


def clear_uploads() -> None:
    """Files belonged to rows that no longer exist.

    Empties each directory but keeps the directory itself: in production the
    uploads volume's root belongs to whoever created the volume, and the
    unprivileged app user may not be able to create a removed subdirectory
    again -- which turned every later upload into a 500.
    """
    for sub in ("homework", "avatars", "categories", "ent-questions", "lesson-content", "presentations", "video_raw", "hls"):
        path = UPLOAD_ROOT / sub
        if not path.is_dir():
            continue
        for entry in path.iterdir():
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)


# --- builders -------------------------------------------------------------------


def build_question(spec: dict, model, choice_cls, pair_cls, variant_cls, order_index: int, **owner):
    q = model(qtype=spec["qtype"], text=spec["text"], max_score=spec["max_score"], order_index=order_index, **owner)
    if spec.get("context"):
        q.context_text = spec["context"]
    # The specs list the right option first (easy to write and review); the
    # app shows options in stored order, so they are shuffled here -- or the
    # answer to every demo question would be "A". Seeded by the question text,
    # so a re-seed gives the same order.
    choices = list(spec.get("choices", []))
    random.Random(spec["text"]).shuffle(choices)
    q.choices = [choice_cls(text=t, is_correct=c, order_index=i) for i, (t, c) in enumerate(choices)]
    q.match_pairs = [pair_cls(prompt_text=a, answer_text=b, order_index=i) for i, (a, b) in enumerate(spec.get("pairs", []))]
    q.answer_variants = [variant_cls(text=v) for v in spec.get("variants", [])]
    return q


def days_ago(days: float, rng: random.Random | None = None) -> datetime:
    jitter = timedelta(minutes=rng.randint(0, 600)) if rng else timedelta()
    return NOW - timedelta(days=days) + jitter


@dataclass
class CourseRecord:
    key: str
    category: Category
    teacher: User
    sections: list[tuple[Section, list[Lesson], list[Question]]]  # section, lessons, section questions
    lesson_questions: dict[int, list[Question]]
    # Auto-checked homework: lesson id -> (its settings spec, its tasks).
    auto_homework: dict[int, tuple[dict, list[HomeworkTask]]] = field(default_factory=dict)


async def create_people(db: AsyncSession, rng: random.Random):
    pw = hash_password(DEMO_PASSWORD)
    staff: dict[str, User] = {}
    for key, phone, first, last, role, _ in STAFF:
        user = User(phone=phone, password_hash=pw, first_name=first, last_name=last, role=role, created_at=days_ago(75))
        db.add(user)
        staff[key] = user
    plans = KEY_STUDENTS + background_students(rng)
    students: dict[str, User] = {}
    for i, plan in enumerate(plans):
        user = User(phone=plan.phone, password_hash=pw, first_name=plan.first, last_name=plan.last,
                    role=RoleEnum.student, created_at=days_ago(60 - (i % 20), rng))
        db.add(user)
        students[plan.key] = user
    await db.flush()
    return staff, plans, students


# PDF slides (app/demo/presentations) on three lessons: the «Презентация» step.
PRESENTATIONS = {
    ("math", 0, 1): ("math-vieta.pdf", "Квадратные уравнения и теорема Виета.pdf"),
    ("history", 1, 0): ("history-khanate.pdf", "Образование Казахского ханства.pdf"),
    ("physics", 0, 1): ("physics-newton.pdf", "Законы Ньютона.pdf"),
}
PRESENTATIONS_DIR = Path(__file__).resolve().parent / "demo" / "presentations"


def attach_presentation(lesson: Lesson, deck: tuple[str, str] | None) -> None:
    """Stores a deck as the upload endpoint would (uuid name under
    presentations/) and points the lesson at it."""
    if deck is None:
        return
    source, original_name = deck
    PRESENTATION_DIR.mkdir(parents=True, exist_ok=True)
    stored = f"{uuid.uuid4().hex}.pdf"
    shutil.copyfile(PRESENTATIONS_DIR / source, PRESENTATION_DIR / stored)
    lesson.presentation_path = f"presentations/{stored}"
    lesson.presentation_name = original_name
    lesson.presentation_size = (PRESENTATION_DIR / stored).stat().st_size


def add_auto_homework(db: AsyncSession, lesson: Lesson, spec: dict) -> list[HomeworkTask]:
    """The lesson's constructor homework: its settings and its tasks, each
    cleaned by the same normalize_task a teacher's save goes through."""
    lesson.hw_deadline = NOW + timedelta(days=spec["deadline_days"]) if spec.get("deadline_days") is not None else None
    lesson.hw_opens_at = NOW + timedelta(days=spec["opens_days"]) if spec.get("opens_days") is not None else None
    lesson.hw_time_limit_minutes = spec.get("time_limit")
    lesson.hw_max_attempts = spec.get("attempts")
    lesson.hw_tasks_per_student = spec.get("per_student")
    tasks = []
    for i, raw in enumerate(spec["tasks"]):
        prompt, data, points = normalize_task(raw["type"], raw["prompt"], raw["data"], raw["points"])
        tasks.append(HomeworkTask(lesson_id=lesson.id, order_index=i, type=raw["type"], prompt=prompt, data=data, points=points,
                                  created_at=days_ago(20)))
    db.add_all(tasks)
    return tasks


async def create_courses(db: AsyncSession, staff: dict[str, User]) -> dict[str, CourseRecord]:
    records: dict[str, CourseRecord] = {}
    for course in COURSES:
        teacher = staff[course["teacher"]]
        category = Category(name=course["name"], slug=course["slug"], description=course["description"], is_active=True,
                            created_at=days_ago(70))
        db.add(category)
        await db.flush()
        await db.execute(teacher_categories.insert().values(teacher_id=teacher.id, category_id=category.id))
        sections_out = []
        lesson_questions: dict[int, list[Question]] = {}
        auto_homework: dict[int, tuple[dict, list[HomeworkTask]]] = {}
        for s_index, spec in enumerate(course["sections"]):
            section = Section(category_id=category.id, title=spec["title"], description=spec["description"], order_index=s_index)
            db.add(section)
            await db.flush()
            lessons = []
            for l_index, ls in enumerate(spec["lessons"]):
                position = (course["key"], s_index, l_index)
                auto = AUTO_HOMEWORK.get(position)
                pool = LESSON_POOLS.get(position)
                # A lesson with the constructor's homework has no written one:
                # the demo shows both kinds, side by side in different lessons.
                lesson = Lesson(section_id=section.id, title=ls["title"], description=ls["notes"], video_url=ls["video"],
                                homework_assignment=None if auto else ls["homework"], order_index=l_index,
                                questions_per_attempt=pool["per_attempt"] if pool else None)
                attach_presentation(lesson, PRESENTATIONS.get(position))
                db.add(lesson)
                await db.flush()
                specs = ls["test"] + (pool["extra"] if pool else [])
                questions = [build_question(q, Question, Choice, MatchPair, AnswerVariant, i, lesson_id=lesson.id)
                             for i, q in enumerate(specs)]
                db.add_all(questions)
                lesson_questions[lesson.id] = questions
                lessons.append(lesson)
                if auto:
                    auto_homework[lesson.id] = (auto, add_auto_homework(db, lesson, auto))
            section_pool = SECTION_POOLS.get((course["key"], s_index))
            if section_pool:
                section.questions_per_attempt = section_pool["per_attempt"]
            section_specs = spec["test"] + (section_pool["extra"] if section_pool else [])
            section_questions = [build_question(q, Question, Choice, MatchPair, AnswerVariant, i, section_id=section.id)
                                 for i, q in enumerate(section_specs)]
            db.add_all(section_questions)
            sections_out.append((section, lessons, section_questions))
        await db.flush()
        records[course["key"]] = CourseRecord(course["key"], category, teacher, sections_out, lesson_questions, auto_homework)
    return records


async def create_ent_bank(
    db: AsyncSession, staff: dict[str, User]
) -> dict[int, tuple[EntSubject, dict[EntLanguage, list[EntQuestion]]]]:
    bank = {}
    for spec in SUBJECTS:
        q = spec["quotas"]
        subject = EntSubject(name=spec["name"], slug=spec["slug"], is_active=True, is_profile=spec["profile"],
                             created_by_id=staff[spec["teacher"]].id,
                             single_choice_count=q["single"], multiple_choice_count=q["multiple"],
                             matching_count=q["matching"], short_answer_count=q["short"])
        db.add(subject)
        await db.flush()
        by_language = {}
        for language, key in ((EntLanguage.ru, "questions"), (EntLanguage.kk, "questions_kk")):
            questions = [build_question(qs, EntQuestion, EntChoice, EntMatchPair, EntAnswerVariant, i,
                                        subject_id=subject.id, language=language, created_by_id=staff[spec["teacher"]].id)
                         for i, qs in enumerate(spec[key])]
            db.add_all(questions)
            by_language[language] = questions
        await db.flush()
        bank[subject.id] = (subject, by_language)
    return bank


# --- activity -------------------------------------------------------------------


def notify(db: AsyncSession, user: User, kind: str, message: str, link: str, at: datetime, read: bool) -> None:
    db.add(Notification(user_id=user.id, type=kind, message=message, link=link, is_read=read, created_at=at))


async def create_applications(db, plans, students, courses, staff, rng):
    admin = staff["admin"]
    for plan in plans:
        student = students[plan.key]
        name = f"{student.first_name} {student.last_name}"
        for status, keys in ((ApplicationStatusEnum.approved, plan.approved), (ApplicationStatusEnum.pending, plan.pending),
                             (ApplicationStatusEnum.rejected, plan.rejected)):
            for key in keys:
                course = courses[key]
                created = days_ago(rng.randint(1, 4) if status == ApplicationStatusEnum.pending else rng.randint(40, 58), rng)
                decided = created + timedelta(hours=rng.randint(2, 30)) if status != ApplicationStatusEnum.pending else None
                db.add(Application(student_id=student.id, category_id=course.category.id, status=status,
                                   decided_by=course.teacher.id if decided else None, decided_at=decided, created_at=created))
                if status == ApplicationStatusEnum.pending:
                    for recipient in (course.teacher, admin):
                        notify(db, recipient, "new_application", f"Новая заявка от {name} на курс «{course.category.name}»",
                               "/teacher/applications", created, read=False)
                else:
                    word = "одобрена" if status == ApplicationStatusEnum.approved else "отклонена"
                    notify(db, student, f"application_{status.value}", f"Заявка на курс «{course.category.name}» {word}",
                           "/my-applications", decided, read=plan.key != "kamila")


def simulate_points(questions: list[Question], skill: float, rng: random.Random) -> tuple[int, int, int]:
    earned = correct = 0
    for q in questions:
        if rng.random() < skill:
            earned += q.max_score
            correct += 1
        elif q.max_score == 2 and rng.random() < 0.35:
            earned += 1
    return earned, sum(q.max_score for q in questions), correct


class XpLedger:
    """Mirrors core.rating: course tests pay only their improvement."""

    def __init__(self) -> None:
        self.awarded: dict[tuple[int, str, int], int] = {}
        self.total: dict[int, int] = {}

    def add(self, student_id: int, xp: int) -> None:
        self.total[student_id] = self.total.get(student_id, 0) + xp


def draw(questions: list[Question], per_attempt: int | None, previous: list[int] | None, rng: random.Random) -> list[Question]:
    """The attempt's questions, drawn exactly as the app draws a pool."""
    by_id = {q.id: q for q in questions}
    return [by_id[i] for i in draw_question_ids(list(by_id), per_attempt, previous, rng)]


def add_attempt(db, ledger: XpLedger, student: User, questions: list[Question], skill: float, at: datetime,
                rng: random.Random, *, lesson_id=None, section_id=None, must_pass: bool) -> TestAttempt:
    at = min(at, NOW - timedelta(hours=1))
    for _ in range(50):
        earned, max_points, correct = simulate_points(questions, skill, rng)
        score = round(earned / max_points * 100)
        if (score >= 50) == must_pass:
            break
    duration = sum(rng.randint(18, 75) for _ in questions)
    attempt = TestAttempt(
        student_id=student.id, lesson_id=lesson_id, section_id=section_id, status=TestAttemptStatus.completed,
        started_at=at - timedelta(seconds=duration), submitted_at=at, score=score, passed=score >= 50,
        earned_points=earned, max_points=max_points, correct_count=correct, question_count=len(questions),
        duration_seconds=duration, xp_earned=0, created_at=at - timedelta(seconds=duration),
        question_ids=[q.id for q in questions],
    )
    db.add(attempt)
    return attempt


async def create_progress(db, plans, students, courses, ledger: XpLedger, rng):
    """Lesson mini-tests and section tests, in course order, so each student's
    unlocked lessons are exactly the ones a real student would have."""
    pending_xp: list[tuple[TestAttempt, User, XpSource, tuple]] = []
    passed_lessons: dict[str, list[tuple[Lesson, datetime]]] = {}
    for plan in plans:
        student = students[plan.key]
        passed_lessons[plan.key] = []
        for key in plan.approved:
            course = courses[key]
            all_lessons = [lesson for _, lessons, _ in course.sections for lesson in lessons]
            n_pass = len(all_lessons) if plan.progress >= 1 else int(round(len(all_lessons) * plan.progress))
            clock = days_ago(rng.randint(30, 45), rng)
            done = 0
            for section, lessons, section_questions in course.sections:
                section_done = True
                for lesson in lessons:
                    if done >= n_pass:
                        section_done = False
                        break
                    bank = course.lesson_questions[lesson.id]
                    per = lesson.questions_per_attempt
                    clock += timedelta(hours=rng.randint(10, 40))
                    previous = None
                    if rng.random() < (1 - plan.skill) * 0.9:
                        failed = add_attempt(db, ledger, student, draw(bank, per, None, rng), plan.skill, clock, rng,
                                             lesson_id=lesson.id, must_pass=False)
                        previous = failed.question_ids
                        clock += timedelta(minutes=rng.randint(20, 300))
                    attempt = add_attempt(db, ledger, student, draw(bank, per, previous, rng), plan.skill, clock, rng,
                                          lesson_id=lesson.id, must_pass=True)
                    pending_xp.append((attempt, student, XpSource.lesson_test, ("lesson", lesson.id)))
                    passed_lessons[plan.key].append((lesson, clock))
                    done += 1
                if section_done and (plan.key == "vip" or rng.random() < 0.8):
                    clock += timedelta(hours=rng.randint(5, 30))
                    attempt = add_attempt(db, ledger, student, draw(section_questions, section.questions_per_attempt, None, rng),
                                          plan.skill, clock, rng, section_id=section.id, must_pass=True)
                    pending_xp.append((attempt, student, XpSource.section_test, ("section", section.id)))
                if not section_done:
                    break
    await db.flush()
    for attempt, student, source, scope in pending_xp:
        worth = compute_test_xp(attempt.earned_points, attempt.max_points, attempt.question_count, attempt.duration_seconds).total
        k = (student.id, *scope)
        gain = max(0, worth - ledger.awarded.get(k, 0))
        if gain:
            ledger.awarded[k] = ledger.awarded.get(k, 0) + gain
            attempt.xp_earned = gain
            ledger.add(student.id, gain)
            db.add(XpEvent(student_id=student.id, source=source.value, source_id=attempt.id, xp=gain, created_at=attempt.submitted_at))
    return passed_lessons


# Text-only answers (no attachment).
HOMEWORK_TEXT_ANSWERS = [
    "Решила все задания, проверку сделала подстановкой. В последнем примере сомневаюсь в знаке.",
    "Сделал все пункты. Второй пример решал двумя способами — ответ совпал.",
    "Готово. Самым сложным оказался третий пункт, расписал ход рассуждений подробно.",
]
# Sample work a student "photographed" (app/demo/homework_files), by course;
# the reading course has none -- its homework is written answers.
HOMEWORK_FILES = {
    "math": ("math-quadratic.jpg", "Фото тетради — квадратные уравнения.jpg"),
    "mathlit": ("mathlit-percent.png", "Проценты — решение.png"),
    "physics": ("physics-circuit.jpg", "Задача про соединение — фото.jpg"),
    "history": ("history-essay.pdf", "Эссе — Казахское ханство.pdf"),
}
HOMEWORK_FILE_NOTES = [
    "Решение во вложении — сфотографировал(а) тетрадь.",
    "Прикрепляю фото решения, всё расписал(а) по шагам.",
    "Работа во вложении. Проверьте, пожалуйста, последнее задание.",
]
HOMEWORK_FILES_DIR = Path(__file__).resolve().parent / "demo" / "homework_files"
ACCEPTED = ["Отличная работа, всё верно!", "Хорошо, решение аккуратное и полное.", "Молодец! Ход решения понятен, ответы верные."]
REVISION = ["Проверьте третий пункт — ошибка в вычислениях.", "Распишите решение второго задания подробнее и отправьте снова."]


def attach_sample(course_key: str) -> tuple[str, str] | None:
    """Copies the course's sample work into the uploads, as a student's
    upload would be stored. Returns (file_path, original name)."""
    sample = HOMEWORK_FILES.get(course_key)
    if sample is None:
        return None
    source, original_name = sample
    HOMEWORK_DIR.mkdir(parents=True, exist_ok=True)
    stored = f"{uuid.uuid4().hex}{Path(source).suffix}"
    shutil.copyfile(HOMEWORK_FILES_DIR / source, HOMEWORK_DIR / stored)
    return f"homework/{stored}", original_name


async def create_homework(db, plans, students, courses, passed_lessons, rng):
    lesson_course = {lesson.id: c for c in courses.values() for _, lessons, _ in c.sections for lesson in lessons}
    for plan in plans:
        student = students[plan.key]
        name = f"{student.first_name} {student.last_name}"
        written = [x for x in passed_lessons[plan.key] if x[0].homework_assignment]
        submitted = [x for x in written if rng.random() < (0.55 if plan.key in ("aigerim", "tomiris", "daniyar") else 0.3)]
        for index, (lesson, at) in enumerate(submitted):
            course = lesson_course[lesson.id]
            created = at + timedelta(hours=rng.randint(1, 20))
            grade = None
            if index == len(submitted) - 1:  # the newest one waits in the teacher's queue
                status, feedback, reviewed_at = HomeworkStatusEnum.submitted, None, None
                created = NOW - timedelta(hours=rng.randint(2, 72), minutes=rng.randint(0, 59))
            else:
                status = HomeworkStatusEnum.revision_requested if rng.random() < 0.2 else HomeworkStatusEnum.accepted
                feedback = rng.choice(REVISION if status == HomeworkStatusEnum.revision_requested else ACCEPTED)
                if index == len(submitted) - 2:
                    # Reviewed in the last days: its file is still kept, so
                    # the demo shows the "deleted in N days" countdown.
                    reviewed_at = NOW - timedelta(hours=rng.randint(6, 60))
                    created = reviewed_at - timedelta(hours=rng.randint(2, 20))
                else:
                    reviewed_at = min(created + timedelta(hours=rng.randint(3, 36)), NOW - timedelta(hours=1))
                grade = rng.randint(78, 100) if status == HomeworkStatusEnum.accepted else rng.randint(35, 65)
            created = min(created, NOW - timedelta(hours=2))
            # Most work in the queue comes with a photo or PDF, so the
            # teacher's review screen has something to open in the demo.
            has_file = rng.random() < (0.85 if status == HomeworkStatusEnum.submitted or index == len(submitted) - 2 else 0.5)
            # Files of work reviewed longer ago than the retention period are
            # already gone, exactly as app.core.retention would have left them.
            expired_at = (
                reviewed_at + timedelta(days=settings.homework_file_retention_days)
                if has_file and reviewed_at and reviewed_at + timedelta(days=settings.homework_file_retention_days) < NOW
                else None
            )
            attachment = attach_sample(course.key) if has_file and not expired_at else None
            original_name = HOMEWORK_FILES.get(course.key, (None, None))[1] if has_file else None
            db.add(HomeworkSubmission(lesson_id=lesson.id, student_id=student.id,
                                      text_answer=rng.choice(HOMEWORK_FILE_NOTES if original_name else HOMEWORK_TEXT_ANSWERS),
                                      file_path=attachment[0] if attachment else None,
                                      file_original_name=original_name,
                                      file_deleted_at=expired_at if original_name else None,
                                      status=status, teacher_feedback=feedback, grade=grade,
                                      reviewed_by=course.teacher.id if reviewed_at else None, reviewed_at=reviewed_at,
                                      created_at=created, submitted_at=created))
            if status == HomeworkStatusEnum.submitted:
                notify(db, course.teacher, "new_homework", f"{name} сдал(а) домашнее задание по уроку «{lesson.title}»",
                       "/teacher/homework", created, read=False)
            else:
                label = "принята" if status == HomeworkStatusEnum.accepted else "отправлена на доработку"
                notify(db, student, "homework_reviewed", f"Домашняя работа по уроку «{lesson.title}» {label}, оценка: {grade}/100",
                       f"/lessons/{lesson.id}", reviewed_at, read=reviewed_at < NOW - timedelta(days=3))


# --- auto-checked homework --------------------------------------------------------


def hw_answer(task: HomeworkTask, skill: float, course_key: str, rng: random.Random) -> dict:
    """What a student with this skill would hand in for the task, in the
    answer shape the app stores."""
    data = task.data

    def ok() -> bool:
        return rng.random() < skill

    if task.type == "gaps":
        return {"gaps": [variants[0] if ok() else rng.choice(["не знаю", "0", "1"]) for variants in _gap_answers(data)]}
    if task.type in ("single", "multi"):
        right = [o["id"] for o in data["options"] if o["correct"]]
        wrong = [o["id"] for o in data["options"] if not o["correct"]]
        if task.type == "single":
            return {"option": right[0] if ok() else rng.choice(wrong)}
        return {"options": right if ok() else right[:-1] + [rng.choice(wrong)]}
    if task.type == "short":
        return {"text": data["answers"][0] if ok() else rng.choice(["0", "12", "2", "не знаю"])}
    if task.type == "match":
        rids = [p["rid"] for p in data["pairs"]]
        missed = [i for i in range(len(rids)) if not ok()]
        if len(missed) == 1:
            missed.append((missed[0] + 1) % len(rids))
        if len(missed) > 1:  # the missed rows get each other's answers
            moved = [rids[i] for i in missed]
            for i, rid in zip(missed, moved[1:] + moved[:1]):
                rids[i] = rid
        return {"pairs": {p["id"]: rid for p, rid in zip(data["pairs"], rids)}}
    if task.type == "tf":
        return {"value": data["correct"] if ok() else not data["correct"]}
    if task.type == "order":
        ids = [it["id"] for it in data["items"]]
        if not ok():
            i = rng.randrange(len(ids) - 1)
            ids[i], ids[i + 1] = ids[i + 1], ids[i]
        return {"order": ids}
    if task.type == "essay":
        return {"text": rng.choice(ESSAY_ANSWERS.get(task.prompt) or ["Ответ написал(а) в тетради, основные мысли: …"])}
    source, original_name = FILE_SAMPLES.get(course_key, FILE_SAMPLES["math"])
    HOMEWORK_DIR.mkdir(parents=True, exist_ok=True)
    stored = f"{uuid.uuid4().hex}{Path(source).suffix}"
    shutil.copyfile(HOMEWORK_FILES_DIR / source, HOMEWORK_DIR / stored)
    return {"file_path": f"homework/{stored}", "file_name": original_name}


def _manual_marks(task: HomeworkTask, skill: float, rng: random.Random) -> dict:
    criteria = (task.data or {}).get("criteria") or []
    if criteria:
        chosen = [c for c in criteria if rng.random() < min(0.95, skill + 0.1)]
        return {"earned": float(sum(c["points"] for c in chosen)), "criteria": [c["id"] for c in chosen]}
    return {"earned": float(round(task.points * min(1.0, rng.uniform(skill - 0.15, 1.0)))), "criteria": []}


async def create_auto_homework(db, plans, students, courses, passed_lessons, rng):
    """Sittings of the constructor's homework, graded by the app's own
    grader; the teacher's marks for essays and photos on all but the newest
    work (which waits in «Сегодня»), and a few decisions with comments."""
    passed = {key: {lesson.id for lesson, _ in items} for key, items in passed_lessons.items()}
    for course in courses.values():
        lessons = {lesson.id: lesson for _, ls, _ in course.sections for lesson in ls}
        for lesson_id, (spec, tasks) in course.auto_homework.items():
            lesson = lessons[lesson_id]
            tasks_by_id = {t.id: t for t in tasks}
            # The all-types showcase stays untouched for the VIP to try live.
            showcase = {t.type for t in tasks} == set(TASK_TYPES)
            deadline = lesson.hw_deadline
            for plan in plans:
                if course.key not in plan.approved or lesson_id not in passed[plan.key]:
                    continue
                if plan.key == "vip" and showcase:
                    continue
                if plan.key != "vip" and rng.random() > 0.85:
                    continue
                student = students[plan.key]
                ids = [t.id for t in tasks]
                if lesson.hw_tasks_per_student:
                    ids = sorted(rng.sample(ids, lesson.hw_tasks_per_student), key=lambda i: tasks_by_id[i].order_index)
                record = HomeworkRecord(lesson_id=lesson_id, student_id=student.id, variant_task_ids=ids, manual_scores={})
                db.add(record)
                limit = lesson.hw_max_attempts
                sittings = 2 if (limit is None or limit >= 2) and rng.random() < 0.35 else 1
                if deadline and deadline < NOW:
                    last = deadline - timedelta(hours=rng.uniform(1, 72))
                else:
                    last = NOW - timedelta(hours=rng.uniform(0.3, 60))
                if lesson.hw_opens_at:
                    last = max(last, lesson.hw_opens_at + timedelta(hours=rng.uniform(1, 20)))
                last = min(last, NOW - timedelta(minutes=10))
                attempts = []
                for k in range(sittings):
                    submitted = last - timedelta(hours=(sittings - 1 - k) * rng.uniform(3, 20))
                    minutes = lesson.hw_time_limit_minutes
                    duration = rng.randint(240, minutes * 60 - 30 if minutes else 40 * 60)
                    started = submitted - timedelta(seconds=duration)
                    skill = plan.skill - (0.2 if sittings == 2 and k == 0 else 0)
                    ends = [started + timedelta(minutes=minutes)] if minutes else []
                    if deadline:
                        ends.append(deadline)
                    attempt = HomeworkAttempt(
                        lesson_id=lesson_id, student_id=student.id, status="in_progress", task_ids=ids,
                        layout={str(i): make_layout(tasks_by_id[i].type, tasks_by_id[i].data, rng) for i in ids},
                        tasks_snapshot=_snapshot([tasks_by_id[i] for i in ids]),
                        answers={str(i): hw_answer(tasks_by_id[i], skill, course.key, rng) for i in ids},
                        started_at=started, expires_at=min(ends) if ends else None,
                        away_count=rng.choice([0, 0, 0, 0, 0, 1, 2, 4]),
                    )
                    _grade_attempt(attempt, tasks_by_id, submitted)
                    db.add(attempt)
                    attempts.append(attempt)
                await db.flush()
                latest = attempts[-1]
                manual = [i for i in ids if tasks_by_id[i].type in MANUAL_TYPES]
                fresh = latest.submitted_at > NOW - timedelta(hours=20)
                if manual and not fresh and rng.random() < 0.85:
                    record.manual_scores = {
                        str(i): {**_manual_marks(tasks_by_id[i], plan.skill, rng), "attempt_id": latest.id} for i in manual
                    }
                summary = _summary(attempts, record, tasks_by_id)
                if summary and summary["grade"] is not None and rng.random() < 0.1:
                    record.decision, record.override_grade = "edit", min(100, summary["grade"] + 5)
                    record.teacher_comment = rng.choice(TEACHER_COMMENTS)
                    record.decided_at, record.decided_by = latest.submitted_at + timedelta(hours=6), course.teacher.id
                    summary = _summary(attempts, record, tasks_by_id)
                if manual and record.manual_scores and summary and summary["grade"] is not None:
                    notify(db, student, "homework_reviewed",
                           f"Учитель проверил домашку по уроку «{lesson.title}»: {summary['grade']}/100",
                           f"/lessons/{lesson_id}", min(NOW, latest.submitted_at + timedelta(hours=8)),
                           read=latest.submitted_at < NOW - timedelta(days=3))


def ent_answer(question: EntQuestion, right: bool, rng: random.Random) -> dict:
    if question.qtype in (EntQuestionType.single, EntQuestionType.context):
        good = next(c for c in question.choices if c.is_correct)
        bad = [c for c in question.choices if not c.is_correct]
        return {"choice_id": (good if right else rng.choice(bad)).id}
    if question.qtype == EntQuestionType.multiple:
        good = [c.id for c in question.choices if c.is_correct]
        return {"choice_ids": good if right else good[:1]}
    if question.qtype == EntQuestionType.matching:
        # Distractor rows (no prompt) are never asked about.
        ids = [p.id for p in question.match_pairs if p.prompt_text]
        if right:
            return {"pairs": {str(i): i for i in ids}}
        shuffled = ids[1:] + ids[:1]
        return {"pairs": {str(i): j for i, j in zip(ids, shuffled)}}
    return {"text": question.answer_variants[0].text if right else "не знаю"}


async def create_simulations(db, plans, students, bank, ledger: XpLedger, rng):
    stats: dict[int, dict] = {}
    subject_ids = list(bank)
    slug_to_id = {subject.slug: sid for sid, (subject, _) in bank.items()}
    for plan in plans:
        student = students[plan.key]
        for n in range(plan.simulations):
            # The full exam -- three compulsory subjects and a profile pair, 140
            # points, 240 minutes -- for every student's first sitting and some
            # of the rest; otherwise practice on one to three subjects.
            if n == 0 or rng.random() < 0.3:
                pair = rng.choice(PROFILE_PAIRS)
                chosen = [slug_to_id[slug] for slug in COMPULSORY_SLUGS + list(pair)]
            else:
                chosen = rng.sample(subject_ids, rng.randint(1, 3))
            timed = len(chosen) == 5 or rng.random() < 0.7
            duration = ENT_MINUTES_PER_SUBJECT * len(chosen) if timed else None
            started = days_ago(rng.uniform(1, 40), rng)
            took = timedelta(minutes=rng.randint(15, (duration or 90) - 3))
            expired = timed and rng.random() < 0.1
            submitted = started + (timedelta(minutes=duration + rng.randint(1, 6)) if expired else took)
            # About a third sat in Kazakh -- the VIP's first one always, so the
            # demo account has a Kazakh result to open.
            kazakh = (plan.key == "vip" and n == 0) or rng.random() < 0.3
            language = EntLanguage.kk if kazakh else EntLanguage.ru
            sim = EntSimulation(student_id=student.id, is_timed=timed, duration_minutes=duration, language=language,
                                status=EntSimulationStatus.submitted, started_at=started,
                                expires_at=started + timedelta(minutes=duration) if timed else None,
                                submitted_at=submitted, time_expired=expired, created_at=started)
            db.add(sim)
            await db.flush()
            order, total, max_total = 0, 0, 0
            skill = min(0.97, plan.skill + rng.uniform(-0.08, 0.05))
            for sid in chosen:
                subject, by_language = bank[sid]
                questions = by_language[language]
                drawn = []
                if subject.is_profile:
                    # The ЕНТ order: blocks one after another, shuffled within.
                    for qtype, count in PROFILE_STRUCTURE:
                        drawn += rng.sample([q for q in questions if q.qtype == qtype], count)
                else:
                    for qtype, count in ((EntQuestionType.single, subject.single_choice_count), (EntQuestionType.multiple, subject.multiple_choice_count),
                                         (EntQuestionType.matching, subject.matching_count), (EntQuestionType.short_answer, subject.short_answer_count)):
                        drawn += rng.sample([q for q in questions if q.qtype == qtype], count)
                    rng.shuffle(drawn)
                for q in drawn:
                    answer = ent_answer(q, rng.random() < skill, rng)
                    score = grade_question(q, answer)
                    db.add(EntSimulationQuestion(simulation_id=sim.id, question_id=q.id, order_index=order,
                                                 answer_data=answer, score_awarded=score))
                    order += 1
                    total += score
                    max_total += q.max_score
            xp = total + (total // 5 if timed and not expired else 0)
            sim.total_score, sim.max_score, sim.xp_earned = total, max_total, xp
            db.add(XpEvent(student_id=student.id, source=XpSource.ent.value, source_id=sim.id, xp=xp, created_at=submitted))
            ledger.add(student.id, xp)
            s = stats.setdefault(student.id, {"count": 0, "best": 0, "last": submitted})
            s["count"] += 1
            s["best"] = max(s["best"], total)
            s["last"] = max(s["last"], submitted)
    return stats


async def create_ratings_and_activity(db, plans, students, ledger: XpLedger, sim_stats):
    for plan in plans:
        student = students[plan.key]
        xp = ledger.total.get(student.id, 0)
        s = sim_stats.get(student.id)
        if xp or s:
            db.add(StudentRating(student_id=student.id, total_xp=xp, simulations_completed=s["count"] if s else 0,
                                 best_score=s["best"] if s else None, last_simulation_at=s["last"] if s else None))
        for back in range(7):
            minutes = plan.activity_minutes if back == 0 else max(0, plan.activity_minutes + (back * 7 % 23) - 10)
            if minutes:
                db.add(UserDailyActivity(user_id=student.id, date=date.today() - timedelta(days=back), total_seconds=minutes * 60))


async def create_trash(db: AsyncSession, courses: dict[str, CourseRecord]) -> None:
    """A draft lesson the math teacher deleted three days ago: the «Корзина»
    page has something to restore (it purges itself after 30 days)."""
    course = courses["math"]
    section = course.sections[1][0]
    lesson = Lesson(section_id=section.id, title="Показательные уравнения (черновик)", order_index=len(course.sections[1][1]),
                    description=rich_doc(rich_p("Черновик урока: определение показательной функции, уравнения вида aˣ = b.")))
    db.add(lesson)
    await db.flush()
    item = await trash_lesson(db, lesson, course.teacher)
    item.deleted_at = NOW - timedelta(days=3, hours=2)


# --- main -----------------------------------------------------------------------


def print_accounts(plans: list[StudentPlan]) -> None:
    rows = [(phone, DEMO_PASSWORD, {"admin": "Админ", "teacher": "Учитель"}[role.value], desc)
            for _, phone, _, _, role, desc in STAFF]
    rows += [(p.phone, DEMO_PASSWORD, "Ученик", p.note) for p in KEY_STUDENTS]
    w = [max(len(r[i]) for r in rows + [("Телефон", "Пароль", "Роль", "Доступ")]) for i in range(4)]
    line = "+" + "+".join("-" * (x + 2) for x in w) + "+"
    print(line)
    print("| " + " | ".join(h.ljust(w[i]) for i, h in enumerate(("Телефон", "Пароль", "Роль", "Доступ"))) + " |")
    print(line)
    for r in rows:
        print("| " + " | ".join(v.ljust(w[i]) for i, v in enumerate(r)) + " |")
    print(line)
    bg = [p for p in plans if p.key.startswith("bg")]
    print(f"Ещё {len(bg)} учеников для рейтинга: {bg[0].phone} … {bg[-1].phone}, тот же пароль.")
    print("Через несколько дней сроки устареют: освежить даты, ничего не удаляя, -- python -m app.demo_refresh --apply")


async def main() -> None:
    validate_content()
    rng = random.Random(RNG_SEED)
    async with async_session_factory() as db:
        print("1/8 Очистка базы (TRUNCATE … RESTART IDENTITY) и загрузок…")
        await reset_database(db)
        clear_uploads()
        print("2/8 Пользователи…")
        staff, plans, students = await create_people(db, rng)
        print("3/8 Курсы, уроки с YouTube, конспекты и тесты…")
        courses = await create_courses(db, staff)
        print("4/8 Банк ЕНТ по правилам экзамена (обязательные и профильные предметы), рус. и каз.…")
        bank = await create_ent_bank(db, staff)
        print("5/8 Заявки и уведомления…")
        await create_applications(db, plans, students, courses, staff, rng)
        ledger = XpLedger()
        print("6/8 Прохождение уроков и тестов разделов…")
        passed = await create_progress(db, plans, students, courses, ledger, rng)
        print("7/8 Домашние задания (письменные и конструктор), корзина, симуляции ЕНТ…")
        await create_homework(db, plans, students, courses, passed, rng)
        await create_auto_homework(db, plans, students, courses, passed, rng)
        await create_trash(db, courses)
        sim_stats = await create_simulations(db, plans, students, bank, ledger, rng)
        print("8/8 Рейтинг и активность…")
        await create_ratings_and_activity(db, plans, students, ledger, sim_stats)
        await db.commit()
    lessons = sum(len(s["lessons"]) for c in COURSES for s in c["sections"])
    print(f"\nГотово: {len(COURSES)} курсов, {lessons} уроков, {sum(len(s['questions']) for s in SUBJECTS)} + {sum(len(s['questions_kk']) for s in SUBJECTS)} вопросов ЕНТ (рус. + каз.), "
          f"{len(plans) + len(STAFF)} пользователей.\n")
    print_accounts(plans)


def _guard_environment() -> None:
    if not settings.is_production:
        return
    if "--force-production" in sys.argv:
        print("ENV=production и --force-production: база будет полностью очищена.", file=sys.stderr)
        return
    print("ОТКАЗАНО: ENV=production. Скрипт удаляет все данные. Передайте --force-production, если уверены.", file=sys.stderr)
    raise SystemExit(1)


if __name__ == "__main__":
    _guard_environment()
    asyncio.run(main())
