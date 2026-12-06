"""The demo seed's content must be something the API itself would accept."""

import pytest

from app.core.youtube import youtube_video_id
from app.demo.courses import COURSES
from app.demo.ent_subjects import SUBJECTS
from app.seed_demo import validate_content


def test_every_demo_question_passes_the_api_schemas():
    validate_content()  # raises SystemExit listing every problem


def test_every_lesson_has_a_youtube_video_notes_homework_and_a_test():
    for course in COURSES:
        for section in course["sections"]:
            assert section["test"]
            for lesson in section["lessons"]:
                assert youtube_video_id(lesson["video"]), lesson["title"]
                assert lesson["notes"] and lesson["homework"] and lesson["test"], lesson["title"]


@pytest.mark.parametrize("key", ["questions", "questions_kk"])
def test_profile_subjects_are_exactly_the_ent_structure(key):
    """Mathematics, Physics, Chemistry, Biology: 25 single, 5 context,
    5 matching, 5 multiple, in that order -- 50 points -- in each language."""
    from app.core.ent_structure import PROFILE_STRUCTURE

    profile = [s for s in SUBJECTS if s["profile"]]
    assert {s["name"] for s in profile} == {"Математика", "Физика", "Химия", "Биология"}
    expected = [qtype for qtype, count in PROFILE_STRUCTURE for _ in range(count)]
    for subject in profile:
        assert [q["qtype"] for q in subject[key]] == expected, subject["name"]
        assert sum(q["max_score"] for q in subject[key]) == 50
        # Every matching question offers more answers than it has prompts.
        for q in subject[key]:
            if q["qtype"].value == "matching":
                assert any(prompt is None for prompt, _ in q["pairs"]), q["text"]


@pytest.mark.parametrize("key", ["questions", "questions_kk"])
def test_compulsory_subjects_follow_the_ent_rules(key):
    """History of Kazakhstan 20, Mathematical literacy 10, Reading literacy
    10: single choice only, one correct answer of four, 1 point -- and each
    language's bank covers its quota on its own."""
    compulsory = {s["name"]: s for s in SUBJECTS if not s["profile"]}
    assert {name: s["quotas"]["single"] for name, s in compulsory.items()} == {
        "История Казахстана": 20, "Математическая грамотность": 10, "Грамотность чтения": 10,
    }
    for subject in compulsory.values():
        quotas = subject["quotas"]
        assert quotas["multiple"] == quotas["matching"] == quotas["short"] == 0
        assert len(subject[key]) >= quotas["single"]
        for q in subject[key]:
            assert q["qtype"].value == "single" and q["max_score"] == 1, q["text"]
            assert len(q["choices"]) == 4 and sum(c for _, c in q["choices"]) == 1, q["text"]


def test_full_ent_is_140_points_in_120_questions():
    """Three compulsory subjects and a profile pair."""
    from app.demo.ent_subjects import COMPULSORY_SLUGS, PROFILE_PAIRS

    by_slug = {s["slug"]: s for s in SUBJECTS}
    for pair in PROFILE_PAIRS:
        chosen = [by_slug[slug] for slug in COMPULSORY_SLUGS + list(pair)]
        questions = sum(40 if s["profile"] else s["quotas"]["single"] for s in chosen)
        points = sum(50 if s["profile"] else s["quotas"]["single"] for s in chosen)
        assert (questions, points) == (120, 140)


def test_auto_homework_shows_every_task_type():
    from app.core.homework_tasks import TASK_TYPES
    from app.demo.auto_homework import AUTO_HOMEWORK

    used = {task["type"] for hw in AUTO_HOMEWORK.values() for task in hw["tasks"]}
    assert used == set(TASK_TYPES)
    # And one homework has all nine, for showing the student's side live.
    assert any({t["type"] for t in hw["tasks"]} == set(TASK_TYPES) for hw in AUTO_HOMEWORK.values())


def test_demo_choices_are_not_all_in_first_position():
    """The specs list the right option first; the seed must shuffle them, or
    every demo answer is "A"."""
    from app.models import Choice, Question
    from app.seed_demo import build_question

    first_correct = 0
    specs = [q for s in SUBJECTS for q in s["questions"] if q.get("choices")]
    for spec in specs:
        q = build_question(spec, Question, Choice, Choice, Choice, 0)
        first_correct += q.choices[0].is_correct
    assert first_correct < len(specs) * 0.5
