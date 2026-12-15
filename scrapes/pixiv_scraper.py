import json
import re
import time
from datetime import datetime
from typing import Any

from db.db_session_manager import DBSessionManager
from models.novel_model import NovelModel
from repositories.services.app_setting_service import AppSettingService
from scrapes.scraper_interface import NovelScraperInterface
from settings import LOCAL_TZ
from shared.schemas.chapter import Chapter
from shared.schemas.chapter_content import ChapterContent
from shared.schemas.novel_metadata import NovelMetadata
from util.env_config_loader import EnvConfigLoader
from util.text_normalize import has_foreign_language_tag, has_simplified_chinese_only_char

_SERIES_URL_RE = re.compile(r"/novel/series/(\d+)")
_NOVEL_URL_RE = re.compile(r"(?:show\.php\?id=|/novel/)(\d+)")
# pixiv本文中の埋め込み画像・ジャンプ等のマーカーは本文表示に不要なため除去する
_MARKER_RE = re.compile(
    r"\[(?:pixivimage|uploadedimage|jump|newpage|pagebreak|chapter|comment|emblem)[^\]]*\]"
)
_EPOCH = datetime(1970, 1, 1, 0, 0, 0, tzinfo=LOCAL_TZ)


def _parse_datetime(value: Any) -> datetime:
    """pixiv APIの日時文字列（ISO8601）をタイムゾーン付きdatetimeへ変換する"""
    if isinstance(value, datetime):
        return value.astimezone(LOCAL_TZ)
    if not isinstance(value, str) or not value:
        return _EPOCH
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(LOCAL_TZ)
    except ValueError:
        return _EPOCH


def _error_message(response: Any) -> str | None:
    """APIレスポンスがエラー形式ならメッセージを返し、正常ならNoneを返す"""
    if isinstance(response, dict) and "error" in response:
        error = response.get("error") or {}
        if isinstance(error, dict):
            return str(error.get("user_message") or error.get("message") or error)
        return str(error)
    return None


class PixivScraper(NovelScraperInterface):
    """pixiv（App API via pixivpy3）専用のスクレイパークラス"""

    _shared_api: Any = None

    def __init__(self, novel: NovelModel, api: Any = None):
        self.novel = novel
        self._api_override = api
        self._episodes: list[dict] | None = None
        self._settings: dict[str, str] | None = None

    def _load_settings(self) -> dict[str, str]:
        if self._settings is None:
            if self._api_override is not None:
                # テスト時はDBを参照せず既定値を使う
                self._settings = dict(AppSettingService.DEFAULTS)
            else:
                with DBSessionManager.session() as session:
                    self._settings = AppSettingService(session).get_all()
        return self._settings

    def _api_interval_seconds(self) -> float:
        try:
            return float(self._load_settings().get("pixiv_api_interval_seconds", "1.0"))
        except ValueError:
            return 1.0

    def _allowed_x_restricts(self) -> set[int]:
        allowed: set[int] = set()
        for part in self._load_settings().get("pixiv_allowed_x_restricts", "1").split(","):
            part = part.strip()
            if part.isdigit() and int(part) in (0, 1, 2):
                allowed.add(int(part))
        return allowed or {1}

    def _foreign_filter_enabled(self) -> bool:
        return self._load_settings().get(
            "pixiv_foreign_language_filter_enabled", "true"
        ).strip().casefold() in ("true", "1", "yes", "on")

    def _get_api(self) -> Any:
        if self._api_override is not None:
            return self._api_override
        if PixivScraper._shared_api is None:
            from pixivpy3 import AppPixivAPI

            api = AppPixivAPI()
            api.auth(refresh_token=EnvConfigLoader.get_variable("PIXIV_REFRESH_TOKEN"))
            PixivScraper._shared_api = api
        return PixivScraper._shared_api

    def _call(self, func, *args) -> dict | None:
        """
        APIを呼び、エラーレスポンスを処理する。

        作品が見つからない場合はNoneを返し、レート制限は1回だけ待って再試行する。
        それ以外のエラーはPixivErrorとして送出する（呼び出し側で小説単位に隔離される）。
        """
        from pixivpy3 import PixivError

        response = func(*args)
        if self._api_override is None:
            # 実APIへの連続アクセスを抑える（テスト用の差し替えAPIでは間隔を空けない）
            time.sleep(self._api_interval_seconds())
        message = _error_message(response)
        if message is not None and (
            "invalid_grant" in message or "Access Token" in message
        ):
            # アクセストークンの期限切れ。再認証して1回だけ再試行する
            api = self._get_api()
            api.auth(refresh_token=api.refresh_token)
            response = func(*args)
            if self._api_override is None:
                time.sleep(self._api_interval_seconds())
            message = _error_message(response)
        if message is not None and (
            "rate limit" in message.lower() or "too many" in message.lower()
        ):
            time.sleep(60)
            response = func(*args)
            message = _error_message(response)
        if message is not None:
            lowered = message.lower()
            if (
                "not found" in lowered
                or "no longer exists" in lowered
                or "may have been deleted" in lowered
            ):
                return None
            raise PixivError(message)
        return response if isinstance(response, dict) else {}

    def _fetch_series(self, series_id: str) -> tuple[dict, list[dict]] | None:
        """シリーズ情報とエピソード一覧（投稿日時の昇順）を取得する"""
        response = self._call(self._get_api().novel_series, series_id)
        if response is None:
            return None
        detail = response.get("novel_series_detail") or response.get("series_detail") or {}
        episodes = list(response.get("novels") or [])
        episodes.sort(key=lambda ep: _parse_datetime(ep.get("create_date")))
        return detail, episodes

    def _load_work(self) -> dict | None:
        """
        小説の作品情報（タイトル・著者・説明・タグ・最終投稿日時・完結状態・各話）を読み込む。

        シリーズ作品の場合はシリーズ全体を1つの小説として扱う。
        """
        series_match = _SERIES_URL_RE.search(self.novel.source_url)
        novel_match = _NOVEL_URL_RE.search(self.novel.source_url) if not series_match else None

        if series_match:
            fetched = self._fetch_series(series_match.group(1))
            if fetched is None:
                return None
            series_detail, episodes = fetched
            return self._work_from_series(series_detail, episodes)

        if novel_match:
            response = self._call(self._get_api().novel_detail, novel_match.group(1))
            if response is None:
                return None
            novel = response.get("novel") or response
            series = novel.get("series")
            if series:
                fetched = self._fetch_series(str(series.get("id")))
                if fetched is None:
                    return None
                series_detail, episodes = fetched
                return self._work_from_series(series_detail, episodes, fallback=novel)
            self._episodes = [novel]
            return {
                "title": novel.get("title") or "タイトルなし",
                "author": (novel.get("user") or {}).get("name") or "作者不明",
                "description": novel.get("caption") or "",
                "tags": [t.get("name") for t in novel.get("tags") or [] if t.get("name")],
                "last_posted_at": _parse_datetime(novel.get("create_date")),
                "completed": False,
                "x_restricts": [novel.get("x_restrict")],
            }

        return None

    def _work_from_series(
        self, series_detail: dict, episodes: list[dict], fallback: dict | None = None
    ) -> dict:
        self._episodes = episodes
        user = series_detail.get("user") or (fallback or {}).get("user") or {}
        # シリーズのタグは各話で微妙に異なるため、全話のタグを順序を保って合算する
        tags: list[str] = []
        for episode in episodes:
            for tag in episode.get("tags") or []:
                name = tag.get("name")
                if name and name not in tags:
                    tags.append(name)
        last_posted_at = max(
            (_parse_datetime(ep.get("create_date")) for ep in episodes),
            default=_EPOCH,
        )
        return {
            "title": series_detail.get("title") or (fallback or {}).get("title") or "タイトルなし",
            "author": user.get("name") or "作者不明",
            "description": series_detail.get("caption") or (fallback or {}).get("caption") or "",
            "tags": tags,
            "last_posted_at": last_posted_at,
            "completed": bool(series_detail.get("is_concluded")),
            "x_restricts": [ep.get("x_restrict") for ep in episodes],
        }

    def fetch_novel_metadata(self) -> NovelMetadata | None:
        work = self._load_work()
        if work is None:
            return None
        if self._foreign_filter_enabled() and has_foreign_language_tag(work["tags"]):
            # 外国語版の作品は収集対象にしない（削除扱いになる）
            return None
        if self._foreign_filter_enabled():
            # 言語タグがない中国語作品もタイトルや各話タイトルの簡体字で判定する
            texts = [work["title"], *work["tags"]]
            if self._episodes:
                texts.extend(ep.get("title") or "" for ep in self._episodes)
            if any(has_simplified_chinese_only_char(text) for text in texts):
                return None
        if not any(
            restrict in self._allowed_x_restricts()
            for restrict in work.get("x_restricts", [])
        ):
            return None
        return NovelMetadata(
            title=work["title"],
            author=work["author"],
            description=work["description"],
            tags=work["tags"],
            last_posted_at=work["last_posted_at"],
            completed=work["completed"],
        )

    def fetch_chapter_list(self, novel_metadata: NovelMetadata) -> list[Chapter]:
        if self._episodes is None:
            self._load_work()
        chapters = [
            Chapter(
                title=episode.get("title") or novel_metadata.title,
                source_url=f"https://www.pixiv.net/novel/show.php?id={episode.get('id')}",
                posted_at=_parse_datetime(episode.get("create_date")),
            )
            for episode in self._episodes or []
            if episode.get("x_restrict") in self._allowed_x_restricts()
        ]
        chapters.sort(key=lambda c: c.posted_at)
        if not chapters:
            chapters.append(
                Chapter(
                    title=novel_metadata.title,
                    source_url=self.novel.source_url,
                    posted_at=novel_metadata.last_posted_at,
                )
            )
        return chapters

    def _fetch_text_via_webview(self, novel_id: str) -> str:
        """本文ページの埋め込みJSONを直接解析して本文テキストを取得する"""
        api = self._get_api()
        webview_novel = getattr(api, "webview_novel", None)
        if webview_novel is None:
            return ""
        html = webview_novel(novel_id=novel_id, raw=True)
        if self._api_override is None:
            time.sleep(self._api_interval_seconds())
        if not isinstance(html, str) or not html:
            return ""
        marker = html.find("novel:")
        if marker < 0:
            return ""
        start = html.find("{", marker)
        if start < 0:
            return ""
        try:
            parsed, _ = json.JSONDecoder().raw_decode(html[start:])
        except ValueError:
            return ""
        text = parsed.get("text") if isinstance(parsed, dict) else None
        return text if isinstance(text, str) else ""

    def _to_chapter_content(self, text: str, chapter_url: str) -> ChapterContent:
        from pixivpy3 import PixivError

        content = _MARKER_RE.sub("", text or "").strip()
        if not content:
            # 空の本文を保存すると「取得済み」として固定されてしまうため失敗として扱い、
            # 呼び出し側で隔離して次回再試行に回す
            raise PixivError(f"本文が空でした: {chapter_url}")
        return ChapterContent(content=content)

    def fetch_chapter_content(self, chapter_url: str) -> ChapterContent:
        from pixivpy3 import PixivError

        match = _NOVEL_URL_RE.search(chapter_url)
        if match is None:
            raise PixivError(f"小説IDを特定できませんでした: {chapter_url}")
        try:
            response = self._call(self._get_api().novel_text, match.group(1))
        except PixivError:
            # 本文の埋め込みJSON解析に失敗した場合は、生の本文ページから直接取得する
            return self._to_chapter_content(
                self._fetch_text_via_webview(match.group(1)), chapter_url
            )
        if response is None:
            raise PixivError(f"本文を取得できませんでした（作品が見つかりません）: {chapter_url}")
        text = response.get("novel_text") or response.get("text") or ""
        return self._to_chapter_content(text, chapter_url)
