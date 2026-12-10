#!/usr/bin/env python3
"""
Tạo file CSV nạp vào "Add products to ChatGPT" (OpenAI product feed) từ dữ liệu công khai trên web.
Không cần token. Chạy lại ít nhất mỗi 14 ngày (và khi đổi giá):
    python3 gen_openai_feed.py
Kết quả: ../openai_feed/kome88_openai_feed.csv + bo_qua.csv (món bị loại và lý do).

Loại khỏi feed: giá 0 (hàng sỉ "Liên hệ", quà không thu tiền), rượu, sản phẩm gắn tag no-chatgpt.
Không xuất số tồn kho, chỉ in_stock / out_of_stock.
"""
import csv, json, os, re, subprocess, sys, time

SITE = "https://kome88.com.vn"
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "openai_feed")
ALCOHOL = re.compile(r"\b(rượu|vang|sake|shochu|bia|whisky|champagne)\b", re.I)
FIELDS = ["item_id", "group_id", "listing_has_variations", "variant_dict", "title", "description", "url",
          "brand", "seller_name", "image_url", "availability", "price", "sale_price", "gtin",
          "product_category", "return_policy", "target_countries", "store_country"]


def get(url):
    for attempt in range(3):
        r = subprocess.run(["curl", "-s", "-w", "\n%{http_code}", url], capture_output=True, text=True)
        body, code = r.stdout.rsplit("\n", 1)
        if code == "200":
            return body
        time.sleep(10 * (attempt + 1))
    raise SystemExit(f"Không tải được {url} (mã {code}). Dừng, giữ nguyên feed cũ.")


def gtin_ok(g):
    if not (g.isdigit() and len(g) in (8, 12, 13, 14)):
        return False
    total = sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(reversed(g[:-1])))
    return (10 - total % 10) % 10 == int(g[-1])


def catalog():
    out = []
    for page in range(1, 20):
        items = json.loads(get(f"{SITE}/collections/all/products.json?page={page}&limit=50")).get("products", [])
        if not items:
            break
        out += items
        time.sleep(1)
    return out


def schema(html):
    for block in re.findall(r'ld\+json">(.*?)</script>', html, re.S):
        data = json.loads(block)
        if data.get("@type") in ("Product", "ProductGroup"):
            return data


def main():
    rows, skipped = [], []
    products = catalog()
    for p in products:
        handle, title = p["handle"], p["title"]
        tags = p.get("tags") or ""
        tags = tags if isinstance(tags, str) else ",".join(tags)
        if "no-chatgpt" in tags:
            skipped.append((handle, title, "tag no-chatgpt"))
            continue
        if ALCOHOL.search(title) or ALCOHOL.search(p.get("product_type") or ""):
            skipped.append((handle, title, "đồ uống có cồn"))
            continue
        data = schema(get(f"{SITE}/products/{handle}"))
        time.sleep(1)
        if not data:
            skipped.append((handle, title, "không có schema"))
            continue
        variants = data.get("hasVariant") or [data]
        compare = {str(v["id"]): float(v.get("compare_at_price") or 0) for v in p["variants"]}
        listed = {str(v["id"]): float(v.get("price") or 0) for v in p["variants"]}
        group = data.get("productGroupID") or data.get("productID")
        multi = len(variants) > 1
        for v in variants:
            offer = v.get("offers") or {}
            price = float(offer.get("price") or 0)
            vid = str(v.get("productID"))
            if price <= 0:
                skipped.append((handle, v.get("name") or title, "giá 0 / liên hệ"))
                continue
            regular, sale = price, ""
            if listed.get(vid) and compare.get(vid):
                was = compare[vid] * price / listed[vid]  # cùng đơn vị tiền với giá trên schema
                if was > price:
                    regular, sale = was, f"{round(price)} VND"
            url = offer.get("url") or data.get("url")
            image = v.get("image") or data.get("image")
            image = image[0] if isinstance(image, list) else image
            gtin = str(v.get("gtin") or "")
            rows.append({
                "item_id": vid,
                "group_id": group if multi else "",
                "listing_has_variations": "true" if multi else "false",
                "variant_dict": json.dumps({"size": v["size"]}, ensure_ascii=False) if multi and v.get("size") else "",
                "title": (v.get("name") or title)[:150],
                "description": (v.get("description") or data.get("description") or "")[:5000],
                "url": url + ("&" if "?" in url else "?") + "utm_source=chatgpt&utm_medium=product_feed",
                "brand": (data.get("brand") or {}).get("name") or "Kome88",
                "seller_name": "Kome88",
                "image_url": image,
                "availability": "in_stock" if offer.get("availability", "").endswith("InStock") else "out_of_stock",
                "price": f"{round(regular)} VND",
                "sale_price": sale,
                "gtin": gtin if gtin_ok(gtin) else "",
                "product_category": data.get("category") or "",
                "return_policy": SITE + "/pages/chinh-sach-doi-tra",
                "target_countries": "VN",
                "store_country": "VN",
            })

    missing = [r["item_id"] for r in rows if not all(r[k] for k in ("title", "description", "url", "image_url", "brand"))]
    if missing:
        raise SystemExit(f"{len(missing)} dòng thiếu trường bắt buộc: {missing[:5]}")
    if len({r["item_id"] for r in rows}) != len(rows):
        raise SystemExit("item_id bị trùng.")
    os.makedirs(OUT_DIR, exist_ok=True)
    out = os.path.join(OUT_DIR, "kome88_openai_feed.csv")
    if os.path.exists(out) and "--force" not in sys.argv:
        with open(out, encoding="utf-8", newline="") as f:
            old = sum(1 for _ in csv.DictReader(f))
        if len(rows) < old / 2:
            raise SystemExit(f"Chỉ còn {len(rows)} dòng so với {old} lần trước. Không ghi đè (dùng --force nếu đúng).")
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(rows)
    with open(os.path.join(OUT_DIR, "bo_qua.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["handle", "ten", "ly_do"])
        w.writerows(skipped)

    reasons = {}
    for s in skipped:
        reasons[s[2]] = reasons.get(s[2], 0) + 1
    print(f"Sản phẩm trên web: {len(products)} | dòng trong feed: {len(rows)} | "
          f"hết hàng: {sum(r['availability'] == 'out_of_stock' for r in rows)} | "
          f"đang giảm giá: {sum(bool(r['sale_price']) for r in rows)} | có GTIN: {sum(bool(r['gtin']) for r in rows)}")
    print("Loại:", reasons)
    print("File:", os.path.normpath(out))


if __name__ == "__main__":
    main()
