"""app.demo_refresh: moves every date forward by the time since the seed."""

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.demo_refresh import DEMO_ADMIN_PHONE, refresh
from app.models import RoleEnum, User, UserDailyActivity


async def test_refuses_outside_a_demo_database(db_session):
    with pytest.raises(SystemExit):
        await refresh(db_session, datetime.now(timezone.utc), apply=True)


async def test_moves_dates_by_the_time_since_the_seed(db_session):
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    seeded = now - timedelta(days=5)
    admin = User(phone=DEMO_ADMIN_PHONE, password_hash="x", first_name="A", last_name="B", role=RoleEnum.admin,
                 created_at=seeded - timedelta(days=75))
    db_session.add(admin)
    await db_session.flush()
    admin_id = admin.id
    # Consecutive days: moving them must not collide on (user, date).
    for back in range(7):
        db_session.add(UserDailyActivity(user_id=admin_id, date=seeded.date() - timedelta(days=back), total_seconds=60))
    await db_session.commit()

    dry = await refresh(db_session, now, apply=False)
    assert "--apply" in dry
    await refresh(db_session, now, apply=True)

    db_session.expire_all()
    created = await db_session.scalar(select(User.created_at).where(User.id == admin_id))
    assert created == now - timedelta(days=75)
    days = sorted((await db_session.scalars(select(UserDailyActivity.date))).all())
    assert days[-1] == now.date() and days[0] == now.date() - timedelta(days=6)

    # A second run right after has nothing left to move.
    await refresh(db_session, now, apply=True)
    db_session.expire_all()
    assert await db_session.scalar(select(User.created_at).where(User.id == admin_id)) == now - timedelta(days=75)
    assert max((await db_session.scalars(select(UserDailyActivity.date))).all()) == date(2026, 12, 20)
