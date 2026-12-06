"""The demo's ЕНТ subjects, by the rules of the real exam.

* Profile subjects (Mathematics, Physics, Chemistry, Biology): the fixed
  40-question structure of app.core.ent_structure, 50 points each; their
  quotas are unused.
* Compulsory subjects: single-choice questions only (one correct answer of
  four, 1 point each) -- History of Kazakhstan 20, Mathematical literacy 10,
  Reading literacy 10.

Five subjects (three compulsory + two profile) make the full ЕНТ: 120
questions, 140 points (20 + 10 + 10 + 50 + 50), 240 minutes.
"""

from app.demo.ent_bank import HISTORY_ENT, MATH_LIT_ENT, READING_ENT
from app.demo.ent_bank_kk import HISTORY_ENT_KK, MATH_LIT_ENT_KK, READING_ENT_KK
from app.demo.ent_profile_bank import BIOLOGY_PROFILE, CHEMISTRY_PROFILE, MATH_PROFILE, PHYSICS_PROFILE
from app.demo.ent_profile_bank_kk import (
    BIOLOGY_PROFILE_KK,
    CHEMISTRY_PROFILE_KK,
    MATH_PROFILE_KK,
    PHYSICS_PROFILE_KK,
)

from app.models.ent_question import EntQuestionType

_NO_QUOTAS = {"single": 0, "multiple": 0, "matching": 0, "short": 0}


def _single_only(questions: list[dict]) -> list[dict]:
    """A compulsory subject has only single-choice questions on the ЕНТ."""
    return [q for q in questions if q["qtype"] == EntQuestionType.single]


def _compulsory(count: int) -> dict:
    return {"single": count, "multiple": 0, "matching": 0, "short": 0}

SUBJECTS = [
    {"name": "Математика", "slug": "matematika", "teacher": "erlan", "profile": True,
     "questions": MATH_PROFILE, "questions_kk": MATH_PROFILE_KK, "quotas": _NO_QUOTAS},
    {"name": "История Казахстана", "slug": "istoriya-kazakhstana", "teacher": "gulnara", "profile": False,
     "questions": _single_only(HISTORY_ENT), "questions_kk": _single_only(HISTORY_ENT_KK),
     "quotas": _compulsory(20)},
    {"name": "Математическая грамотность", "slug": "matematicheskaya-gramotnost", "teacher": "erlan", "profile": False,
     "questions": _single_only(MATH_LIT_ENT), "questions_kk": _single_only(MATH_LIT_ENT_KK),
     "quotas": _compulsory(10)},
    {"name": "Грамотность чтения", "slug": "gramotnost-chteniya", "teacher": "gulnara", "profile": False,
     "questions": _single_only(READING_ENT), "questions_kk": _single_only(READING_ENT_KK),
     "quotas": _compulsory(10)},
    {"name": "Физика", "slug": "fizika", "teacher": "nurlan", "profile": True,
     "questions": PHYSICS_PROFILE, "questions_kk": PHYSICS_PROFILE_KK, "quotas": _NO_QUOTAS},
    {"name": "Химия", "slug": "himiya", "teacher": "nurlan", "profile": True,
     "questions": CHEMISTRY_PROFILE, "questions_kk": CHEMISTRY_PROFILE_KK, "quotas": _NO_QUOTAS},
    {"name": "Биология", "slug": "biologiya", "teacher": "nurlan", "profile": True,
     "questions": BIOLOGY_PROFILE, "questions_kk": BIOLOGY_PROFILE_KK, "quotas": _NO_QUOTAS},
]

PROFILE_SUBJECTS = [s for s in SUBJECTS if s["profile"]]
COMPULSORY_SLUGS = ["istoriya-kazakhstana", "matematicheskaya-gramotnost", "gramotnost-chteniya"]
# Profile pairs a student can actually take together on the ЕНТ.
PROFILE_PAIRS = [("matematika", "fizika"), ("himiya", "biologiya")]
