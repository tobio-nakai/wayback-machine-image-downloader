from __future__ import annotations

from pathlib import Path
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen
import argparse
import csv
import json
import re
import time

# リクエスト先に bot 判定されにくい一般的な User-Agent を指定
USER_AGENT = "Mozilla/5.0"


def safe_filename_from_url(original_url: str, timestamp: str) -> str:
    """保存時の安全なファイル名を作る。

    - URL の path をベースにする
    - ディレクトリ区切り `/` は `__` に置換
    - Windows などで問題になる文字を `_` に置換
    - 同名衝突を避けるため timestamp を先頭に付ける
    """
    parsed = urlparse(original_url)
    path = parsed.path.strip("/")
    name = path.replace("/", "__")

    if not name:
        name = "image"

    name = re.sub(r'[\\/:*?"<>|]', "_", name)
    return f"{timestamp}_{name}"


def fetch_json(url: str):
    """Wayback CDX API から JSON を取得する。"""
    req = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=60) as res:
        return json.loads(res.read().decode("utf-8"))


def download_file(url: str, save_path: Path):
    """画像をダウンロードして指定パスへ保存する。"""
    req = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=60) as res:
        data = res.read()
    save_path.write_bytes(data)


def build_cdx_url(target: str, mimetype_filter: str = "image/") -> str:
    """CDX API の URL を組み立てる。

    target と mimetype はクエリパラメータとして URL エンコードして安全に扱う。
    """
    target_query = quote(f"{target}*", safe="*./:")
    mimetype_query = quote(mimetype_filter, safe="/")

    return (
        "https://web.archive.org/cdx?"
        f"url={target_query}"
        f"&filter=mimetype:{mimetype_query}"
        "&fl=timestamp,original,mimetype,statuscode,digest"
        "&collapse=urlkey"
        "&output=json"
    )


def parse_args() -> argparse.Namespace:
    """CLI 引数を定義する。"""
    parser = argparse.ArgumentParser(
        description="Wayback Machine のアーカイブ画像をまとめてダウンロードします。"
    )
    parser.add_argument(
        "target",
        help="対象ホスト/パス。例: www.example.com または example.com/path",
    )
    parser.add_argument(
        "--save-dir",
        default=str(Path.home() / "Desktop" / "wayback_images"),
        help="画像の保存先フォルダ。存在しなければ自動作成します。",
    )
    parser.add_argument(
        "--manifest",
        default="manifest.csv",
        help="保存先フォルダ内に作るマニフェスト CSV ファイル名。",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=0.3,
        help="Wayback へ負荷をかけすぎないための待機秒数。",
    )
    parser.add_argument(
        "--mimetype",
        default="image/",
        help="CDX の mimetype フィルタ。既定は image/（画像全般）。",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    # 保存先は絶対パス化しておくとログや再実行時に分かりやすい
    save_dir = Path(args.save_dir).expanduser().resolve()
    save_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = save_dir / args.manifest

    cdx_url = build_cdx_url(args.target, args.mimetype)

    print("Waybackから画像一覧を取得中...")
    print(f"CDX URL: {cdx_url}")
    data = fetch_json(cdx_url)

    if not data or len(data) <= 1:
        print("画像URLが見つかりませんでした。")
        return

    headers = data[0]
    rows = data[1:]

    print(f"{len(rows)} 件の画像が見つかりました。")
    print(f"保存先: {save_dir}")

    with manifest_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "index",
                "timestamp",
                "original",
                "wayback_image_url",
                "saved_filename",
                "status",
            ]
        )

        for i, row in enumerate(rows, start=1):
            item = dict(zip(headers, row))

            timestamp = item.get("timestamp", "")
            original = item.get("original", "")

            if not timestamp or not original:
                continue

            # 画像を直接取り出しやすい `im_` 形式の Wayback URL を利用
            wayback_image_url = f"https://web.archive.org/web/{timestamp}im_/{original}"

            filename = safe_filename_from_url(original, timestamp)
            save_path = save_dir / filename

            if save_path.exists():
                print(f"[{i}/{len(rows)}] 既に存在: {filename}")
                writer.writerow(
                    [i, timestamp, original, wayback_image_url, filename, "skipped_exists"]
                )
                continue

            print(f"[{i}/{len(rows)}] ダウンロード中: {filename}")

            try:
                download_file(wayback_image_url, save_path)
                writer.writerow(
                    [i, timestamp, original, wayback_image_url, filename, "downloaded"]
                )
                time.sleep(args.sleep)
            except Exception as e:
                print(f"失敗: {original}")
                print(e)
                writer.writerow(
                    [i, timestamp, original, wayback_image_url, filename, f"failed: {e}"]
                )

    print("完了しました。")
    print(f"画像フォルダ: {save_dir}")
    print(f"一覧CSV: {manifest_path}")


if __name__ == "__main__":
    main()
