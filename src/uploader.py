#!/usr/bin/env python3
"""
uploader.py - Upload 1 file lên storage.to qua REST API công khai.

Luồng xử lý (theo /docs/api):
  1. POST /upload/init            -> lấy presigned URL (single hoặc multipart)
  2. PUT bytes trực tiếp lên Cloudflare R2 (không qua server storage.to)
  3. (Nếu multipart) POST /upload/complete-multipart để hoàn tất
  4. POST /upload/confirm          -> tạo File record, trả về URL chia sẻ

Ví dụ gọi từ code Python:
  from src.uploader import upload_file
  res = upload_file("path/to/video.mp4")
  print(res["url"])
"""
import sys
import os
import json
import argparse
import mimetypes
import secrets
import urllib.request
import urllib.error

API_BASE = "https://storage.to/api"
MULTIPART_THRESHOLD = 50 * 1024 * 1024  # 50 MB


def http_json(method, url, headers=None, body=None):
    headers = headers or {}
    data = json.dumps(body).encode() if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {url} -> HTTP {e.code}: {e.read().decode()}")


def put_bytes(url, data, headers=None):
    req = urllib.request.Request(url, data=data, method="PUT")
    if headers:
        for key, value in headers.items():
            if isinstance(value, list):
                for v in value:
                    req.add_header(key, v)
            else:
                req.add_header(key, value)
    with urllib.request.urlopen(req) as resp:
        return dict(resp.headers), resp.status


def upload_file(path, collection_id=None, visitor_token=None, owner_token=None, log_callback=print):
    """
    Uploads file at path to storage.to.
    Returns dict containing 'url', 'id', 'filename', 'size', 'human_size', 'expires_at', 'owner_token', 'visitor_token'.
    """
    if not os.path.exists(path):
        raise FileNotFoundError(f"File not found for upload: {path}")

    filename = os.path.basename(path)
    size = os.path.getsize(path)
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    visitor_token = visitor_token or secrets.token_hex(16)

    common_headers = {"X-Visitor-Token": visitor_token}

    log_callback(f"[STORAGE UPLOAD] Khởi tạo upload '{filename}' ({size} bytes)...")

    # 1. Init
    init_resp = http_json(
        "POST", f"{API_BASE}/upload/init",
        headers=common_headers,
        body={"filename": filename, "content_type": content_type, "size": size},
    )

    r2_key = init_resp["r2_key"]

    with open(path, "rb") as f:
        if init_resp.get("type") == "multipart":
            upload_id = init_resp["upload_id"]
            part_size = init_resp["part_size"]
            total_parts = init_resp["total_parts"]
            initial_urls = init_resp.get("initial_urls", {})
            parts = []

            for part_no in range(1, total_parts + 1):
                url = initial_urls.get(str(part_no))
                if not url:
                    resp = http_json(
                        "POST", f"{API_BASE}/upload/parts",
                        headers=common_headers,
                        body={"upload_id": upload_id, "part_numbers": [part_no]},
                    )
                    url = resp["part_urls"][0]["url"]

                chunk = f.read(part_size)
                log_callback(f"[STORAGE UPLOAD] Upload part {part_no}/{total_parts}...")
                headers, status = put_bytes(url, chunk)
                etag = headers.get("ETag") or headers.get("Etag")
                parts.append({"partNumber": part_no, "etag": etag})

            http_json(
                "POST", f"{API_BASE}/upload/complete-multipart",
                headers=common_headers,
                body={"upload_id": upload_id, "parts": parts},
            )
        else:
            upload_url = init_resp["upload_url"]
            data = f.read()
            extra_headers = {"Content-Type": content_type}
            extra_headers.update(init_resp.get("headers", {}))
            log_callback("[STORAGE UPLOAD] Đang tải dữ liệu trực tiếp lên Cloudflare R2...")
            put_bytes(upload_url, data, extra_headers)

    # 2. Confirm
    confirm_body = {
        "filename": filename,
        "size": size,
        "content_type": content_type,
        "r2_key": r2_key,
    }
    if collection_id:
        confirm_body["collection_id"] = collection_id

    confirm_headers = dict(common_headers)
    if owner_token:
        confirm_headers["X-Owner-Token"] = owner_token

    log_callback("[STORAGE UPLOAD] Xác nhận hoàn tất upload...")
    confirm_resp = http_json(
        "POST", f"{API_BASE}/upload/confirm",
        headers=confirm_headers,
        body=confirm_body,
    )

    file_info = confirm_resp["file"]
    res = {
        "id": file_info["id"],
        "url": file_info["url"],
        "filename": file_info["filename"],
        "size": file_info["size"],
        "human_size": file_info.get("human_size"),
        "expires_at": file_info.get("expires_at"),
        "owner_token": confirm_resp.get("owner_token"),
        "visitor_token": visitor_token,
    }
    log_callback(f"[STORAGE UPLOAD SUCCESS] URL: {res['url']}")
    return res


def main():
    parser = argparse.ArgumentParser(description="Upload file lên storage.to")
    parser.add_argument("path", help="Đường dẫn tới file cần upload")
    parser.add_argument("--collection-id", default=None, help="Gán file vào 1 collection có sẵn")
    parser.add_argument("--visitor-token", default=None, help="Tái sử dụng visitor token cũ")
    parser.add_argument("--owner-token", default=None, help="Owner token")
    args = parser.parse_args()

    result = upload_file(
        args.path,
        collection_id=args.collection_id,
        visitor_token=args.visitor_token,
        owner_token=args.owner_token,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
