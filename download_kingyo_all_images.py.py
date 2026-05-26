from pathlib import Path
from urllib.parse import urlparse, quote
from urllib.request import Request, urlopen
import json
import csv
import time
import re

# 保存先
SAVE_DIR = Path.home() / "Desktop" / "kingyo_wayback_images"
SAVE_DIR.mkdir(parents=True, exist_ok=True)

MANIFEST_PATH = SAVE_DIR / "manifest.csv"

# Wayback CDX API
# kingyo.co.jp 全体から JPEG 画像を取得
CDX_URL = (
    "https://web.archive.org/cdx?"
    "url=www.kingyo.co.jp*"
    "&filter=mimetype:image/"
    "&fl=timestamp,original,mimetype,statuscode,digest"
    "&collapse=urlkey"
    "&output=json"
)

USER_AGENT = "Mozilla/5.0"

def safe_filename_from_url(original_url: str, timestamp: str) -> str:
    parsed = urlparse(original_url)
    path = parsed.path.strip("/")

    # フォルダ構造をファイル名に反映
    name = path.replace("/", "__")

    if not name:
        name = "image.jpg"

    # 危険文字を置換
    name = re.sub(r'[\\/:*?"<>|]', "_", name)

    # 同名対策で timestamp を先頭につける
    return f"{timestamp}_{name}"

def fetch_json(url: str):
    req = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=60) as res:
        return json.loads(res.read().decode("utf-8"))

def download_file(url: str, save_path: Path):
    req = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=60) as res:
        data = res.read()
    save_path.write_bytes(data)

def main():
    print("Waybackから画像一覧を取得中...")
    data = fetch_json(CDX_URL)

    if not data or len(data) <= 1:
        print("画像URLが見つかりませんでした。")
        return

    headers = data[0]
    rows = data[1:]

    print(f"{len(rows)} 件のJPEG画像が見つかりました。")
    print(f"保存先: {SAVE_DIR}")

    with MANIFEST_PATH.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "index",
            "timestamp",
            "original",
            "wayback_image_url",
            "saved_filename",
            "status"
        ])

        for i, row in enumerate(rows, start=1):
            item = dict(zip(headers, row))

            timestamp = item.get("timestamp", "")
            original = item.get("original", "")

            if not timestamp or not original:
                continue

            # 画像表示用のWayback URL
            wayback_image_url = f"https://web.archive.org/web/{timestamp}im_/{original}"

            filename = safe_filename_from_url(original, timestamp)
            save_path = SAVE_DIR / filename

            if save_path.exists():
                print(f"[{i}/{len(rows)}] 既に存在: {filename}")
                writer.writerow([i, timestamp, original, wayback_image_url, filename, "skipped_exists"])
                continue

            print(f"[{i}/{len(rows)}] ダウンロード中: {filename}")

            try:
                download_file(wayback_image_url, save_path)
                writer.writerow([i, timestamp, original, wayback_image_url, filename, "downloaded"])

                # Waybackに負荷をかけすぎないよう少し待つ
                time.sleep(0.3)

            except Exception as e:
                print(f"失敗: {original}")
                print(e)
                writer.writerow([i, timestamp, original, wayback_image_url, filename, f"failed: {e}"])

    print("完了しました。")
    print(f"画像フォルダ: {SAVE_DIR}")
    print(f"一覧CSV: {MANIFEST_PATH}")

if __name__ == "__main__":
    main()