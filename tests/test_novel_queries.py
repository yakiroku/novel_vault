from datetime import date, datetime, timedelta

from models.novel_model import NovelModel
from models.novel_tag_model import NovelTagModel
from models.tag_model import TagModel
from repositories.queries.novel_queries import NovelQueries
from repositories.services.novel_service import NovelService
from settings import LOCAL_TZ
from shared.enums.site import Site
from shared.schemas.novel_summary import NovelSummary

FIXED_TODAY = date(2026, 12, 11)


def _novel(id_, days_ago: int | None = None, *, today=FIXED_TODAY, epoch=False, site="ノクターン", **kw):
    if epoch:
        posted_at = datetime(1970, 1, 1, tzinfo=LOCAL_TZ)
    else:
        base = datetime.combine(today - timedelta(days=days_ago or 0), datetime.min.time()).replace(hour=12)
        posted_at = LOCAL_TZ.localize(base)
    return NovelModel(
        id=id_,
        title="t",
        author="a",
        description="d",
        site=site,
        source_url=f"https://example.com/n{id_}",
        last_posted_at=posted_at,
        completed=kw.pop("completed", False),
        **kw,
    )


# --- 更新チェックの間引き判定 ---


def test_due_placeholder_is_always_checked():
    assert NovelQueries._is_due_for_check(_novel(1, epoch=True), FIXED_TODAY)


def test_due_within_30_days_is_always_checked():
    assert NovelQueries._is_due_for_check(_novel(1, days_ago=30), FIXED_TODAY)


def test_due_31_to_90_days_uses_3day_rotation():
    matching = FIXED_TODAY.toordinal() % 3
    assert NovelQueries._is_due_for_check(_novel(matching, days_ago=60), FIXED_TODAY)
    assert not NovelQueries._is_due_for_check(_novel(matching + 1, days_ago=60), FIXED_TODAY)


def test_due_91_to_365_days_uses_weekly_rotation():
    matching = FIXED_TODAY.toordinal() % 7
    assert NovelQueries._is_due_for_check(_novel(matching, days_ago=200), FIXED_TODAY)
    assert not NovelQueries._is_due_for_check(_novel(matching + 1, days_ago=200), FIXED_TODAY)


def test_due_over_365_days_uses_monthly_rotation():
    matching = FIXED_TODAY.toordinal() % 30
    assert NovelQueries._is_due_for_check(_novel(matching, days_ago=500), FIXED_TODAY)
    assert not NovelQueries._is_due_for_check(_novel(matching + 1, days_ago=500), FIXED_TODAY)


def test_get_check_novel_list_filters(db_session):
    today = datetime.now(LOCAL_TZ).date()
    matching_monthly = today.toordinal() % 30
    novels = [
        _novel(201, days_ago=10, today=today),  # 直近投稿 → 対象
        _novel(matching_monthly, days_ago=500, today=today),  # 間引きの回転日に一致 → 対象
        _novel(matching_monthly + 100, days_ago=500, today=today),  # 回転日に不一致 → 対象外
        _novel(202, epoch=True, today=today),  # 仮登録 → 対象
        _novel(203, days_ago=1, today=today, site=Site.KAKUYOMU.value),  # カクヨム → 対象外
        _novel(204, days_ago=1, today=today, completed=True),  # 完結 → 対象外
        _novel(205, days_ago=1, today=today, excluded=True),  # 除外 → 対象外
        _novel(206, days_ago=1, today=today, deleted=True),  # 削除 → 対象外
    ]
    db_session.add_all(novels)
    db_session.commit()

    ids = {novel.id for novel in NovelQueries(db_session).get_check_novel_list()}
    assert ids == {201, matching_monthly, 202}


# --- タグ同期 ---


def _tag_names(db_session, novel_id):
    return sorted(
        tag.name
        for tag in db_session.query(TagModel)
        .join(NovelTagModel, NovelTagModel.tag_id == TagModel.id)
        .filter(NovelTagModel.novel_id == novel_id)
        .all()
    )


def test_sync_tags_add_remove_and_reuse(db_session):
    db_session.add_all([_novel(101, days_ago=1), _novel(102, days_ago=1)])
    db_session.flush()
    for name in ["A", "B"]:
        tag = TagModel(name=name)
        db_session.add(tag)
        db_session.flush()
        db_session.add(NovelTagModel(novel_id=101, tag_id=tag.id))
    db_session.commit()

    queries = NovelQueries(db_session)
    novel1 = db_session.get(NovelModel, 101)
    queries._sync_tags(novel1, ["B", "C"])
    db_session.commit()
    assert _tag_names(db_session, 101) == ["B", "C"]

    # C はキャッシュ経由で再利用され、タグが重複作成されない
    novel2 = db_session.get(NovelModel, 102)
    queries._sync_tags(novel2, ["C", "D"])
    db_session.commit()
    assert db_session.query(TagModel).filter_by(name="C").count() == 1
    assert _tag_names(db_session, 102) == ["C", "D"]

    # 空リストで全て外れる
    queries._sync_tags(novel1, [])
    db_session.commit()
    assert _tag_names(db_session, 101) == []


# --- upsert_novel_list の重複排除 ---


def test_upsert_novel_list_skips_existing_and_duplicates(db_session):
    db_session.add(_novel(301, days_ago=1))
    db_session.commit()

    NovelService(db_session).upsert_novel_list(
        [
            NovelSummary(title="既存", source_url="https://example.com/n301", site=Site.NOCTURNE),
            NovelSummary(title="新規", source_url="https://example.com/new1", site=Site.NOCTURNE),
            NovelSummary(title="新規の重複", source_url="https://example.com/new1", site=Site.NOCTURNE),
        ]
    )
    db_session.commit()

    urls = [url for (url,) in db_session.query(NovelModel.source_url).all()]
    assert urls.count("https://example.com/new1") == 1
    assert urls.count("https://example.com/n301") == 1
