"""
既存の章履歴から「微修正分だけ」を削除してDB容量を削減する手動実行用スクリプト。

各履歴は「その版の本文 → 次の版（または現行本文）」への変更量で判定し、
大胆な変更でないものだけを削除候補とする（util.text_similarity参照）。

使い方:
    python scripts/prune_chapter_histories.py                  # ドライラン（件数表示のみ）
    python scripts/prune_chapter_histories.py --execute        # 実際に削除する
    python scripts/prune_chapter_histories.py --execute --export-to backup.jsonl

注意:
    - DBに対する削除を伴うため、実行前に影響を確認すること
    - 章単位でコミットするため、途中で止めても再実行で残りから続けられる
"""

import argparse
import json
import sys
import time
from pathlib import Path

# scripts/ 配下から実行してもプロジェクトルートをimportできるようにする
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text

from db.db_session_manager import DBSessionManager
from models.chapter_history_model import ChapterHistoryModel
from models.paragraph_model import ParagraphModel
from util.text_similarity import select_minor_history_ids


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="章履歴の微修正分を削除する")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="実際に削除する（省略時はドライランで件数のみ表示する）",
    )
    parser.add_argument(
        "--batch-chapters",
        type=int,
        default=200,
        help="1回の処理で扱う章数（デフォルト200）",
    )
    parser.add_argument(
        "--max-chapters",
        type=int,
        default=None,
        help="処理する章数の上限（動作確認用。省略時は全件）",
    )
    parser.add_argument(
        "--export-to",
        type=Path,
        default=None,
        help="削除前に削除対象をJSONLとして退避するパス（--execute時のみ有効）",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    execute = args.execute
    label = "実行" if execute else "ドライラン"

    session = DBSessionManager.session()
    export_file = None
    scanned_chapters = 0
    scanned_histories = 0
    target_histories = 0
    target_bytes = 0
    started_at = time.time()

    try:
        if execute and args.export_to:
            export_file = open(args.export_to, "a", encoding="utf-8")
        elif args.export_to:
            print("注意: --export-to は --execute 指定時のみ有効です。")

        last_chapter_id = 0
        while True:
            batch_size = args.batch_chapters
            if args.max_chapters is not None:
                remaining = args.max_chapters - scanned_chapters
                if remaining <= 0:
                    break
                batch_size = min(batch_size, remaining)

            chapter_ids = (
                session.execute(
                    text(
                        "SELECT DISTINCT chapter_id FROM chapter_histories "
                        "WHERE chapter_id > :last ORDER BY chapter_id LIMIT :batch"
                    ),
                    {"last": last_chapter_id, "batch": batch_size},
                )
                .scalars()
                .all()
            )
            if not chapter_ids:
                break

            histories = (
                session.query(ChapterHistoryModel)
                .filter(ChapterHistoryModel.chapter_id.in_(chapter_ids))
                .order_by(ChapterHistoryModel.chapter_id.asc(), ChapterHistoryModel.id.asc())
                .all()
            )
            paragraph_rows = (
                session.query(ParagraphModel.chapter_id, ParagraphModel.content)
                .filter(ParagraphModel.chapter_id.in_(chapter_ids))
                .order_by(ParagraphModel.chapter_id.asc(), ParagraphModel.id.asc())
                .all()
            )
            current_by_chapter: dict[int, str] = {}
            for chapter_id, content in paragraph_rows:
                current_by_chapter[chapter_id] = (
                    current_by_chapter.get(chapter_id, "") + "\n\n" + content
                )
            current_by_chapter = {
                cid: text.lstrip("\n") for cid, text in current_by_chapter.items()
            }

            histories_by_chapter: dict[int, list[ChapterHistoryModel]] = {}
            for history in histories:
                histories_by_chapter.setdefault(history.chapter_id, []).append(history)

            delete_ids: list[int] = []
            for chapter_id in chapter_ids:
                rows = histories_by_chapter.get(chapter_id, [])
                versions = [(row.id, row.content) for row in rows]
                minor_ids = select_minor_history_ids(
                    versions, current_by_chapter.get(chapter_id, "")
                )
                scanned_histories += len(rows)
                for row in rows:
                    if row.id in minor_ids:
                        target_histories += 1
                        target_bytes += len(row.content.encode("utf-8"))
                        delete_ids.append(row.id)
                        if export_file is not None:
                            export_file.write(
                                json.dumps(
                                    {
                                        "id": row.id,
                                        "chapter_id": chapter_id,
                                        "title": row.title,
                                        "content": row.content,
                                        "posted_at": str(row.posted_at),
                                        "created_at": str(row.created_at),
                                    },
                                    ensure_ascii=False,
                                )
                                + "\n"
                            )

            scanned_chapters += len(chapter_ids)
            last_chapter_id = chapter_ids[-1]

            if execute:
                if delete_ids:
                    session.query(ChapterHistoryModel).filter(
                        ChapterHistoryModel.id.in_(delete_ids)
                    ).delete(synchronize_session=False)
                session.commit()

            print(
                f"[{label}] chapters={scanned_chapters} histories={scanned_histories} "
                f"targets={target_histories} target_bytes={target_bytes / 1048576:.1f}MiB "
                f"elapsed={time.time() - started_at:.0f}s",
                flush=True,
            )
    finally:
        if export_file is not None:
            export_file.close()
        session.close()

    print(
        f"完了（{label}）: 対象章={scanned_chapters} 走査した履歴={scanned_histories} "
        f"削除（見込み）={target_histories}件 約{target_bytes / 1048576:.1f}MiB "
        f"経過={time.time() - started_at:.0f}s"
    )


if __name__ == "__main__":
    main()
