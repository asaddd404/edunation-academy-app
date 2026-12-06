"""Makes the demo look freshly seeded again, without wiping anything.

The demo (app.seed_demo) dates everything from the moment it ran: deadlines
"today" and "in two days", results "yesterday", the week's XP. A few days
later the deadlines have passed and «Сегодня» is empty. This moves every
date in the database forward by the time since the seed, so the demo reads
as it did right after seeding, and re-opens the all-types homework for the
VIP student, so it can be shown live again.

    docker compose ... exec backend python -m app.demo_refresh            # what it would do
    docker compose ... exec backend python -m app.demo_refresh --apply    # do it

Only for a demo database: it refuses unless the demo admin account exists,
and it moves the dates of EVERY row -- real students' deadlines and
submissions included -- so it must not run once the site has real users.

How long ago the seed ran is read from the demo admin's account, created
75 days before the seed; moved together with everything else, it keeps
pointing at the right moment however many times this runs.
"""

import argparse
import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import Date, DateTime, delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.homework_tasks import TASK_TYPES
from app.core.storage import delete_upload
from app.database import Base, async_session_factory
from app.models.homework_auto import HomeworkAttempt, HomeworkRecord, HomeworkTask
from app.models.user import User

DEMO_ADMIN_PHONE = "+77001000001"
DEMO_VIP_PHONE = "+77001000010"
ADMIN_AGE_AT_SEED = timedelta(days=75)  # seed_demo: created_at=days_ago(75)
# Dates are moved through this far point first, so no row ever lands on a
# date another row still holds (one activity row per user per day).
_PARK_DAYS = 100_000


async def seeded_at(db: AsyncSession) -> datetime | None:
    created = await db.scalar(select(User.created_at).where(User.phone == DEMO_ADMIN_PHONE))
    return created + ADMIN_AGE_AT_SEED if created else None


async def shift_dates(db: AsyncSession, delta: timedelta, days: int) -> None:
    """Every timestamp column forward by `delta`, every date column by `days`."""
    seconds = int(delta.total_seconds())
    for table in Base.metadata.sorted_tables:
        stamps = [c.name for c in table.columns if isinstance(c.type, DateTime)]
        if stamps:
            sets = ", ".join(f'"{c}" = "{c}" + make_interval(secs => CAST(:s AS integer))' for c in stamps)
            await db.execute(text(f'UPDATE "{table.name}" SET {sets}'), {"s": seconds})
        for column in (c.name for c in table.columns if isinstance(c.type, Date) and not isinstance(c.type, DateTime)):
            if days:
                for step in (_PARK_DAYS, days - _PARK_DAYS):
                    await db.execute(
                        text(f'UPDATE "{table.name}" SET "{column}" = "{column}" + CAST(:d AS integer)'), {"d": step}
                    )


async def reopen_showcase(db: AsyncSession) -> int:
    """The VIP's sittings of the all-types homework are removed (with their
    uploaded files), so «Начать» is there again. Returns how many."""
    vip = await db.scalar(select(User.id).where(User.phone == DEMO_VIP_PHONE))
    if vip is None:
        return 0
    showcase = (
        await db.scalars(
            select(HomeworkTask.lesson_id)
            .group_by(HomeworkTask.lesson_id)
            .having(func.count(func.distinct(HomeworkTask.type)) == len(TASK_TYPES))
        )
    ).all()
    if not showcase:
        return 0
    attempts = (
        await db.scalars(
            select(HomeworkAttempt).where(HomeworkAttempt.student_id == vip, HomeworkAttempt.lesson_id.in_(showcase))
        )
    ).all()
    files = [
        v["file_path"]
        for a in attempts
        for v in (a.answers or {}).values()
        if isinstance(v, dict) and isinstance(v.get("file_path"), str)
    ]
    await db.execute(delete(HomeworkAttempt).where(HomeworkAttempt.student_id == vip, HomeworkAttempt.lesson_id.in_(showcase)))
    await db.execute(delete(HomeworkRecord).where(HomeworkRecord.student_id == vip, HomeworkRecord.lesson_id.in_(showcase)))
    for path in files:
        delete_upload(path)
    return len(attempts)


async def refresh(db: AsyncSession, now: datetime, *, apply: bool) -> str:
    seed = await seeded_at(db)
    if seed is None:
        raise SystemExit("ОТКАЗАНО: это не демо-база (нет демо-админа +77001000001). Скрипт ничего не изменил.")
    delta = timedelta(minutes=int((now - seed).total_seconds() // 60))
    days = (now.date() - seed.date()).days
    if delta < timedelta(hours=1):
        shift = "Даты не сдвигаются: демо заполнено меньше часа назад."
        delta = timedelta()
    else:
        shift = f"Демо заполнено {seed:%d.%m.%Y %H:%M} UTC: все даты сдвигаются вперёд на {delta.days} дн. {delta.seconds // 3600} ч."
    if not apply:
        return shift + "\nЭто проверка. Чтобы выполнить, добавьте --apply."
    if delta:
        await shift_dates(db, delta, days)
    reopened = await reopen_showcase(db)
    await db.commit()
    return shift + f"\nГотово. Домашка из 9 заданий снова открыта VIP-ученику (снято попыток: {reopened})."


async def main(apply: bool) -> None:
    async with async_session_factory() as db:
        print(await refresh(db, datetime.now(timezone.utc), apply=apply))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--apply", action="store_true", help="выполнить (без флага только показывает, что будет)")
    asyncio.run(main(parser.parse_args().apply))
