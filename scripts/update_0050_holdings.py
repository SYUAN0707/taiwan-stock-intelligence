#!/usr/bin/env python3
"""Fetch the complete 0050 stock holdings from Yuanta's official page.

The script expands the official holdings list, validates the full stock list,
keeps a full-universe snapshot, derives the top 20, and records constituent
entries/exits. It never substitutes third-party estimates for official data.
"""
import datetime as dt
import json
import re
from pathlib import Path
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright

OUT = Path("data/0050_holdings.json")
HISTORY = Path("data/0050_constituent_history.json")
YUANTA_PAGE = "https://www.yuantaetfs.com/product/detail/0050/ratio"
TZ = ZoneInfo("Asia/Taipei")

def extract_holdings(text):
    marker = text.find("基金權重-股票")
    if marker < 0:
        raise RuntimeError("元大官方頁面找不到「基金權重-股票」區塊")
    block = text[marker:]
    date_match = re.search(r"Trade Date\s*:\s*(20\d{2}/\d{2}/\d{2})", block)
    if not date_match:
        raise RuntimeError("元大官方持股區塊沒有可辨識的交易日期")
    source_date = dt.datetime.strptime(date_match.group(1), "%Y/%m/%d").date().isoformat()
    pattern = re.compile(
        r"商品代碼\s*(\d{4,6})\s*商品名稱\s*(.*?)\s*商品數量\s*([\d,]+)\s*商品權重\s*([\d.]+)",
        re.S
    )
    rows = []
    for match in pattern.finditer(block):
        code, name, shares, weight = match.groups()
        name = re.sub(r"\s+", " ", name).strip()
        weight = float(weight)
        if name and 0 < weight < 100:
            rows.append({
                "code": code,
                "name": name,
                "shares": int(shares.replace(",", "")),
                "weight": weight,
                "trade_date": source_date
            })
    unique = {}
    for row in rows:
        unique[row["code"]] = row
    rows = sorted(unique.values(), key=lambda x: x["weight"], reverse=True)
    return rows, source_date

def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(locale="zh-TW")
        page.goto(YUANTA_PAGE, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        # Yuanta's page initially shows a short preview. Try its localized
        # expand controls and require a complete ~50-stock list below.
        for label in ["顯示更多", "查看更多", "更多", "Show more", "More", "展開"]:
            try:
                control = page.get_by_text(label, exact=True).first
                if control.is_visible(timeout=1200):
                    control.click(timeout=5000)
                    page.wait_for_timeout(1200)
            except Exception:
                continue
        # Some page builds use a button/anchor whose accessible name contains
        # "more" rather than exact text.
        try:
            for control in page.get_by_role("button").all():
                label = (control.inner_text() or "").strip()
                if re.search(r"更多|展開|more", label, re.I):
                    control.click(timeout=3000)
                    page.wait_for_timeout(1000)
        except Exception:
            pass
        text = page.locator("body").inner_text()
        browser.close()

    all_rows, source_date = extract_holdings(text)
    if not 45 <= len(all_rows) <= 55:
        raise RuntimeError(
            f"元大官方完整股票清單解析到 {len(all_rows)} 檔；預期約50檔。"
            "為避免把僅展開前五檔或錯誤頁面當成換股資料，本次停止寫入。"
        )
    trade_day = dt.date.fromisoformat(source_date)
    today = dt.datetime.now(TZ).date()
    if trade_day > today or (today - trade_day).days > 7:
        raise RuntimeError(f"官方持股日期 {source_date} 不合理或已超過7天，停止覆寫。")

    old = {}
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:
            old = {}
    previous_all = old.get("all_items") or []
    previous_date = old.get("source_date")
    previous_codes = {str(x.get("code")) for x in previous_all}
    current_codes = {str(x.get("code")) for x in all_rows}
    has_baseline = len(previous_all) >= 45 and previous_date and previous_date != source_date

    changes = {"added": [], "removed": [], "rank_changes": []}
    if has_baseline:
        changes["added"] = [x for x in all_rows if x["code"] not in previous_codes]
        changes["removed"] = [x for x in previous_all if str(x.get("code")) not in current_codes]
        old_rank = {str(x["code"]): int(x.get("rank", i + 1)) for i, x in enumerate(previous_all)}
        for rank, row in enumerate(all_rows, 1):
            if row["code"] in old_rank and old_rank[row["code"]] != rank:
                changes["rank_changes"].append({
                    "code": row["code"], "name": row["name"],
                    "from_rank": old_rank[row["code"]], "to_rank": rank,
                    "weight": row["weight"]
                })

    names = {}
    ranked_all = []
    for rank, row in enumerate(all_rows, 1):
        item = dict(row)
        item["rank"] = rank
        item["name_en"] = item["name"]
        ranked_all.append(item)
    top20 = ranked_all[:20]
    now = dt.datetime.now(TZ).isoformat(timespec="seconds")
    output = {
        "fund_code": "0050",
        "fund_name": "元大台灣50",
        "ranking_basis": "依元大投信官方基金股票部位持股權重排序；items為前20大，all_items為完整股票持倉名單；不含期貨、現金及其他非股票資產。",
        "source_name": "元大投信官方持股比重頁面（完整清單展開）",
        "source_type": "official",
        "source_url": YUANTA_PAGE,
        "source_date": source_date,
        "checked_at": now,
        "count": len(top20),
        "universe_count": len(ranked_all),
        "items": top20,
        "all_items": ranked_all,
        "membership_baseline_ready": has_baseline or (len(previous_all) >= 45 and previous_date == source_date),
        "membership_changes": changes if has_baseline else {
            "added": [], "removed": [], "rank_changes": [],
            "note": "完整50檔官方名單已建立；下一個不同交易日成功更新後開始比對換股。"
        },
        "source_warnings": [],
        "disclaimer": "官方元大投信資料。完整股票持倉用於監控0050成分股變動，前20大僅為網站主要展示清單。若官方頁面無法展開完整名單、資料日期異常或檔數不合理，保留上一版，不使用第三方推測資料替代。"
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    history = {"fund_code": "0050", "records": []}
    if HISTORY.exists():
        try:
            history = json.loads(HISTORY.read_text(encoding="utf-8"))
        except Exception:
            pass
    records = history.get("records", [])
    if not any(x.get("source_date") == source_date for x in records):
        records.append({
            "source_date": source_date, "checked_at": now,
            "universe_count": len(ranked_all),
            "added": changes["added"], "removed": changes["removed"],
            "rank_changes": changes["rank_changes"]
        })
    history = {"fund_code": "0050", "updated_at": now, "records": records[-500:]}
    HISTORY.write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        f"Official 0050 updated: date={source_date}, full_stocks={len(ranked_all)}, "
        f"top20={len(top20)}, added={len(changes['added'])}, removed={len(changes['removed'])}"
    )

if __name__ == "__main__":
    main()
