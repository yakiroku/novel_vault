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


def _checked(days_ago_checked, today=FIXED_TODAY):
    base = datetime.combine(
        today - timedelta(days=days_ago_checked), datetime.min.time()
    ).replace(hour=12)
    return LOCAL_TZ.localize(base)


def test_due_unchecked_is_always_checked():
    assert NovelQueries._is_due_for_check(_novel(1, epoch=True), FIXED_TODAY)
    assert NovelQueries._is_due_for_check(_novel(1, days_ago=2), FIXED_TODAY)


def test_due_checked_today_is_not_due():
    novel = _novel(1, days_ago=2, last_checked_at=_checked(0))
    assert not NovelQueries._is_due_for_check(novel, FIXED_TODAY)


def test_due_interval_by_posted_age():
    # 3日以内に投稿: 間隔1日
    assert NovelQueries._is_due_for_check(
        _novel(1, days_ago=2, last_checked_at=_checked(1)), FIXED_TODAY
    )
    # 4〜7日: 間隔2日
    assert not NovelQueries._is_due_for_check(
        _novel(1, days_ago=5, last_checked_at=_checked(1)), FIXED_TODAY
    )
    assert NovelQueries._is_due_for_check(
        _novel(1, days_ago=5, last_checked_at=_checked(2)), FIXED_TODAY
    )
    # 8〜90日: 間隔3日
    assert not NovelQueries._is_due_for_check(
        _novel(1, days_ago=20, last_checked_at=_checked(2)), FIXED_TODAY
    )
    assert NovelQueries._is_due_for_check(
        _novel(1, days_ago=20, last_checked_at=_checked(3)), FIXED_TODAY
    )
    assert NovelQueries._is_due_for_check(
        _novel(1, days_ago=60, last_checked_at=_checked(3)), FIXED_TODAY
    )
    # 91〜365日: 間隔7日
    assert not NovelQueries._is_due_for_check(
        _novel(1, days_ago=200, last_checked_at=_checked(6)), FIXED_TODAY
    )
    assert NovelQueries._is_due_for_check(
        _novel(1, days_ago=200, last_checked_at=_checked(7)), FIXED_TODAY
    )
    # 366日以上: 間隔30日
    assert not NovelQueries._is_due_for_check(
        _novel(1, days_ago=500, last_checked_at=_checked(29)), FIXED_TODAY
    )
    assert NovelQueries._is_due_for_check(
        _novel(1, days_ago=500, last_checked_at=_checked(30)), FIXED_TODAY
    )


def test_get_check_novel_list_filters_and_order(db_session):
    today = datetime.now(LOCAL_TZ).date()
    novels = [
        _novel(201, days_ago=10, today=today, last_checked_at=_checked(3, today)),  # 間隔3日を経過 → 対象
        _novel(202, days_ago=10, today=today, last_checked_at=_checked(0, today)),  # 今日チェック済み → 対象外
        _novel(203, epoch=True, today=today),  # 仮登録・未チェック → 対象（先頭）
        _novel(204, days_ago=500, today=today, last_checked_at=_checked(30, today)),  # 間隔30日を経過 → 対象
        _novel(205, days_ago=1, today=today, site=Site.KAKUYOMU.value),  # カクヨム → 対象外
        _novel(206, days_ago=1, today=today, completed=True),  # 完結 → 対象外
        _novel(207, days_ago=1, today=today, excluded=True),  # 除外 → 対象外
        _novel(208, days_ago=1, today=today, deleted=True),  # 削除 → 対象外
    ]
    db_session.add_all(novels)
    db_session.commit()

    ordered_ids = [
        novel.id for novel in NovelQueries(db_session).get_check_novel_list()
    ]
    # 未チェックが先頭で、次に最終チェックが古い順
    assert ordered_ids == [203, 204, 201]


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
