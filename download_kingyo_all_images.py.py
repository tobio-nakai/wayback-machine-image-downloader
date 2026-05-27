from __future__ import annotations

from pathlib import Path
from socket import timeout as SocketTimeout
from urllib.error import URLError
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse
from urllib.request import Request, urlopen
import csv
import json
import re
import time

USER_AGENT = "Mozilla/5.0"

# この2つを変えれば、別サイト用にも流用できます。
SOURCE_WAYBACK_PAGE = "https://web.archive.org/web/*/https://www.kingyo.co.jp"
SAVE_DIR = Path.home() / "Desktop" / "kingyo_wayback_images"

# kingyo はまず画像だけを安定して増やす設定にしてあります。
MANIFEST_NAME = "manifest.csv"
SLEEP_SECONDS = 0.3
MIMETYPE_FILTERS = ("image/",)
REQUEST_TIMEOUT_SECONDS = 30


def safe_filename_from_url(original_url: str, timestamp: str, mimetype: str) -> str:
    parsed = urlparse(original_url)
    path = parsed.path.strip("/")
    name = path.replace("/", "__")

    if not name:
        name = "asset"

    if not Path(name).suffix:
        guessed_extension = guess_extension(mimetype)
        if guessed_extension:
            name = f"{name}{guessed_extension}"

    name = re.sub(r'[\\/:*?"<>|]', "_", name)
    return f"{timestamp}_{name}"


def guess_extension(mimetype: str) -> str:
    mapping = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/gif": ".gif",
        "image/webp": ".webp",
        "image/svg+xml": ".svg",
    }
    return mapping.get(mimetype, "")


def fetch_json(url: str):
    req = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as res:
        return json.loads(res.read().decode("utf-8"))


def fetch_url_bytes(url: str) -> tuple[bytes, str, str]:
    req = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as res:
        data = res.read()
        final_url = res.geturl()
        content_type = res.headers.get_content_type()
    return data, final_url, content_type


def parse_source_wayback_page(source_url: str) -> tuple[str, str | None, str | None]:
    parsed = urlparse(source_url)
    query_target = parse_qs(parsed.query).get("url")
    if query_target:
        return query_target[0], None, None

    match = re.match(r"^/web/([^/]+)/(.+)$", parsed.path)
    if not match:
        raise ValueError(f"Wayback のURL形式を解釈できません: {source_url}")

    raw_timestamp, original_target = match.groups()
    timestamp_prefix = normalize_timestamp_prefix(raw_timestamp)
    from_timestamp = None
    to_timestamp = None

    if timestamp_prefix:
        from_timestamp = timestamp_prefix
        to_timestamp = expand_timestamp_prefix(timestamp_prefix)

    return original_target, from_timestamp, to_timestamp


def normalize_timestamp_prefix(raw_timestamp: str) -> str:
    if not raw_timestamp.endswith("*"):
        return raw_timestamp
    return raw_timestamp[:-1].rstrip("0")


def expand_timestamp_prefix(prefix: str) -> str:
    if len(prefix) >= 14:
        return prefix[:14]
    return prefix + ("9" * (14 - len(prefix)))


def build_cdx_url(target: str, mimetype_filter: str, from_ts: str | None, to_ts: str | None) -> str:
    target_query = quote(f"{target}*", safe="*./:")
    mimetype_query = quote(mimetype_filter, safe="/")

    parts = [
        "https://web.archive.org/cdx",
        f"?url={target_query}",
        f"&filter=mimetype:{mimetype_query}",
        "&fl=timestamp,original,mimetype,statuscode,digest",
        "&filter=statuscode:200",
        "&collapse=urlkey",
        "&output=json",
    ]

    if from_ts:
        parts.append(f"&from={from_ts}")
    if to_ts:
        parts.append(f"&to={to_ts}")

    return "".join(parts)


def build_capture_cdx_url(original: str, mimetype: str) -> str:
    original_query = quote(original, safe=":/")
    parts = [
        "https://web.archive.org/cdx",
        f"?url={original_query}",
        "&fl=timestamp,original,mimetype,statuscode",
        "&filter=statuscode:200",
        "&output=json",
    ]

    if mimetype:
        mimetype_query = quote(mimetype, safe="/+")
        parts.append(f"&filter=mimetype:{mimetype_query}")

    return "".join(parts)


def fetch_capture_timestamps(original: str, mimetype: str) -> list[str]:
    cdx_url = build_capture_cdx_url(original, mimetype)

    try:
        data = fetch_json(cdx_url)
    except (TimeoutError, SocketTimeout, URLError):
        return []

    if not data or len(data) <= 1:
        return []

    headers = data[0]
    timestamps: list[str] = []
    for row in data[1:]:
        item = dict(zip(headers, row))
        timestamp = item.get("timestamp", "")
        if timestamp and timestamp not in timestamps:
            timestamps.append(timestamp)

    return timestamps


def build_original_variants(original: str) -> list[str]:
    variants: list[str] = []

    def add(candidate: str) -> None:
        if candidate and candidate not in variants:
            variants.append(candidate)

    add(original)

    parsed = urlparse(original)
    if not parsed.scheme or not parsed.netloc:
        return variants

    host = parsed.hostname or ""
    path = parsed.path or ""
    query = f"?{parsed.query}" if parsed.query else ""
    fragment = f"#{parsed.fragment}" if parsed.fragment else ""
    schemes = [parsed.scheme]
    if parsed.scheme == "http":
        schemes.append("https")
    elif parsed.scheme == "https":
        schemes.append("http")

    host_candidates = [host]
    if host.startswith("www."):
        host_candidates.append(host.removeprefix("www."))
    elif host:
        host_candidates.append(f"www.{host}")

    port_candidates: list[int | None] = [parsed.port]
    for scheme in schemes:
        scheme_port_candidates: list[int | None] = [parsed.port]
        if scheme == "http":
            scheme_port_candidates.append(80)
            scheme_port_candidates.append(None)
        elif scheme == "https":
            scheme_port_candidates.append(443)
            scheme_port_candidates.append(None)
        else:
            scheme_port_candidates.append(None)

        for host_candidate in host_candidates:
            for port_candidate in scheme_port_candidates:
                netloc = host_candidate
                if port_candidate:
                    netloc = f"{host_candidate}:{port_candidate}"
                add(f"{scheme}://{netloc}{path}{query}{fragment}")

    return variants


def build_download_candidates(timestamp: str, original: str, mimetype: str) -> list[str]:
    candidates: list[str] = []

    def add(candidate: str) -> None:
        if candidate not in candidates:
            candidates.append(candidate)

    for original_variant in build_original_variants(original):
        add(f"https://web.archive.org/web/{timestamp}id_/{original_variant}")

        if mimetype.startswith("image/"):
            add(f"https://web.archive.org/web/{timestamp}im_/{original_variant}")

        add(f"https://web.archive.org/web/{timestamp}/{original_variant}")

    return candidates


def is_probably_calendar_page(data: bytes, final_url: str, content_type: str) -> bool:
    if "text/html" in content_type:
        try:
            html = data.decode("utf-8", errors="ignore").lower()
        except Exception:
            return True
        return "save this url in the wayback machine" in html or ">calendar<" in html

    lowered_url = final_url.lower()
    if "/web/" in lowered_url and "calendar" in lowered_url:
        return True

    snippet = data[:512].lstrip().lower()
    return snippet.startswith(b"<!doctype html") or snippet.startswith(b"<html")


def extract_embedded_asset_urls(data: bytes, base_url: str, original: str) -> list[str]:
    try:
        html = data.decode("utf-8", errors="ignore")
    except Exception:
        return []

    original_path = urlparse(original).path
    original_name = Path(original_path).name
    candidates: list[str] = []

    for match in re.finditer(r"""(?:src|href)=["']([^"']+)["']""", html, re.IGNORECASE):
        raw_url = match.group(1).strip()
        if not raw_url or raw_url.startswith(("data:", "javascript:", "#")):
            continue

        absolute_url = urljoin(base_url, raw_url)
        decoded_url = unquote(absolute_url)

        if "/web/" not in decoded_url:
            continue
        if original not in decoded_url and original_path not in decoded_url and original_name not in decoded_url:
            continue
        if absolute_url not in candidates:
            candidates.append(absolute_url)

    return candidates


def download_asset(timestamp: str, original: str, mimetype: str, save_path: Path) -> str:
    attempted_urls: list[str] = []
    timestamps_to_try = [timestamp]
    for original_variant in build_original_variants(original):
        for capture_timestamp in fetch_capture_timestamps(original_variant, mimetype):
            if capture_timestamp not in timestamps_to_try:
                timestamps_to_try.append(capture_timestamp)

    for timestamp_to_try in timestamps_to_try:
        for candidate_url in build_download_candidates(timestamp_to_try, original, mimetype):
            if candidate_url in attempted_urls:
                continue
            attempted_urls.append(candidate_url)

            data, final_url, content_type = fetch_url_bytes(candidate_url)
            if is_probably_calendar_page(data, final_url, content_type):
                continue

            if "text/html" in content_type or data[:512].lstrip().lower().startswith((b"<!doctype html", b"<html")):
                embedded_urls = extract_embedded_asset_urls(data, final_url, original)
                for embedded_url in embedded_urls:
                    if embedded_url in attempted_urls:
                        continue
                    attempted_urls.append(embedded_url)

                    embedded_data, embedded_final_url, embedded_content_type = fetch_url_bytes(embedded_url)
                    if is_probably_calendar_page(embedded_data, embedded_final_url, embedded_content_type):
                        continue
                    if "text/html" in embedded_content_type:
                        continue

                    save_path.write_bytes(embedded_data)
                    return embedded_url
                continue

            save_path.write_bytes(data)
            return candidate_url

    raise RuntimeError(
        "Wayback がアセット本体ではなくカレンダーページを返しました: "
        + " | ".join(attempted_urls)
    )


def build_target_candidates(target: str) -> list[str]:
    candidates: list[str] = []

    def add(candidate: str) -> None:
        if candidate and candidate not in candidates:
            candidates.append(candidate)

    parsed = urlparse(target)
    if parsed.scheme and parsed.netloc:
        host_and_path = parsed.netloc + parsed.path
        add(host_and_path)
        add(parsed.netloc)
        add(target)
    elif "/" in target:
        add(target)
        add(target.split("/", 1)[0])
    else:
        add(target)

    return candidates


def fetch_rows(target: str, from_ts: str | None, to_ts: str | None):
    all_rows: list[dict[str, str]] = []
    target_candidates = build_target_candidates(target)

    for target_candidate in target_candidates:
        print(f"検索対象: {target_candidate}")

        for mimetype_filter in MIMETYPE_FILTERS:
            cdx_url = build_cdx_url(target_candidate, mimetype_filter, from_ts, to_ts)
            print(f"一覧取得中: {mimetype_filter}")
            print(f"CDX URL: {cdx_url}")

            try:
                data = fetch_json(cdx_url)
            except (TimeoutError, SocketTimeout, URLError) as e:
                print(f"取得失敗: {mimetype_filter}")
                print(f"理由: {e}")
                continue

            if not data or len(data) <= 1:
                print(f"対象なし: {mimetype_filter}")
                continue

            headers = data[0]
            for row in data[1:]:
                item = dict(zip(headers, row))
                if item.get("timestamp") and item.get("original"):
                    all_rows.append(item)

        if all_rows:
            break

    deduped_rows: list[dict[str, str]] = []
    seen = set()
    for row in sorted(all_rows, key=lambda item: (item["timestamp"], item["original"])):
        key = (row["timestamp"], row["original"], row.get("mimetype", ""))
        if key in seen:
            continue
        seen.add(key)
        deduped_rows.append(row)

    return deduped_rows


def main() -> None:
    target, from_ts, to_ts = parse_source_wayback_page(SOURCE_WAYBACK_PAGE)
    save_dir = SAVE_DIR.expanduser().resolve()
    save_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = save_dir / MANIFEST_NAME

    print(f"取得先: {SOURCE_WAYBACK_PAGE}")
    print(f"対象URL: {target}")
    if from_ts or to_ts:
        print(f"期間: from={from_ts} to={to_ts}")
    print(f"保存先: {save_dir}")

    rows = fetch_rows(target, from_ts, to_ts)

    if not rows:
        print("画像URLが見つかりませんでした。")
        return

    print(f"{len(rows)} 件の画像が見つかりました。")

    with manifest_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "index",
                "timestamp",
                "original",
                "mimetype",
                "wayback_asset_url",
                "saved_filename",
                "status",
            ]
        )

        for i, item in enumerate(rows, start=1):
            timestamp = item["timestamp"]
            original = item["original"]
            mimetype = item.get("mimetype", "")
            candidate_urls = build_download_candidates(timestamp, original, mimetype)
            wayback_asset_url = candidate_urls[0]
            filename = safe_filename_from_url(original, timestamp, mimetype)
            save_path = save_dir / filename

            if save_path.exists():
                print(f"[{i}/{len(rows)}] 既に存在: {filename}")
                writer.writerow(
                    [i, timestamp, original, mimetype, wayback_asset_url, filename, "skipped_exists"]
                )
                continue

            print(f"[{i}/{len(rows)}] ダウンロード中: {filename}")

            try:
                wayback_asset_url = download_asset(timestamp, original, mimetype, save_path)
                writer.writerow(
                    [i, timestamp, original, mimetype, wayback_asset_url, filename, "downloaded"]
                )
                time.sleep(SLEEP_SECONDS)
            except Exception as e:
                print(f"失敗: {original}")
                print(e)
                writer.writerow(
                    [i, timestamp, original, mimetype, wayback_asset_url, filename, f"failed: {e}"]
                )

    print("完了しました。")
    print(f"画像フォルダ: {save_dir}")
    print(f"一覧CSV: {manifest_path}")


if __name__ == "__main__":
    main()
