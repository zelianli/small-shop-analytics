"""inventory.py — 補貨建議模組

用最基本的「再訂購點」(Reorder Point) 觀念，算出每項商品要不要補貨、補多少。

公式（每項商品）：
    平均日銷量   = 期間總銷量 ÷ 期間天數
    再訂購點     = 平均日銷量 × (到貨天數 + 安全庫存天數)
    目標庫存     = 平均日銷量 × (到貨天數 + 安全庫存天數 + 要備貨的天數)
    建議訂購量   = 目標庫存 − 目前庫存（低於再訂購點時才補）

模型的假設與限制（面試時可能會被問）：
- 假設未來的銷量和過去平均差不多，沒有考慮季節、節日、促銷
- 假設到貨天數固定
- 安全庫存用「天數」設定，比較直覺，但沒有用到銷量的變異程度

輸入：清理後的銷售資料、庫存資料、參數
輸出：補貨建議表、在銷售資料中出現但庫存表沒有的商品清單
"""

import numpy as np
import pandas as pd

from modules.logger import RunLog

MODULE = "inventory"

STATUS_ORDER = ["🔴 立即補貨", "🟡 建議補貨", "🟢 庫存充足", "🔵 庫存過多", "⚪ 沒有銷售"]


def _status(stock, avg_daily, lead, reorder_point, days_of_stock, overstock_days):
    if avg_daily == 0:
        return "⚪ 沒有銷售"
    if stock < avg_daily * lead:
        return "🔴 立即補貨"      # 現在下單，貨到之前就會賣完
    if stock <= reorder_point:
        return "🟡 建議補貨"
    if days_of_stock > overstock_days:
        return "🔵 庫存過多"      # 資金被壓在倉庫裡
    return "🟢 庫存充足"


def reorder_suggestions(sales: pd.DataFrame, inventory: pd.DataFrame,
                        safety_days: int = 3, cover_days: int = 7, overstock_days: int = 45,
                        abc: pd.DataFrame | None = None, log: RunLog | None = None):
    """sales 需要先經過 analytics.prepare()（要有 date 欄位）。"""
    log = log or RunLog()
    period_days = (sales["date"].max() - sales["date"].min()).days + 1

    sold = sales.groupby("product").agg(total_qty=("quantity", "sum"),
                                        unit_cost=("unit_cost", "median")).reset_index()
    sold["avg_daily"] = sold["total_qty"] / period_days

    out = inventory.merge(sold, on="product", how="left")
    out["total_qty"] = out["total_qty"].fillna(0)
    out["avg_daily"] = out["avg_daily"].fillna(0)

    lead = out["lead_time_days"]
    out["reorder_point"] = out["avg_daily"] * (lead + safety_days)
    target = out["avg_daily"] * (lead + safety_days + cover_days)
    out["days_of_stock"] = np.where(out["avg_daily"] > 0,
                                    out["stock"] / out["avg_daily"].replace(0, np.nan), np.inf)
    out["status"] = [
        _status(s, a, l, rp, d, overstock_days)
        for s, a, l, rp, d in zip(out["stock"], out["avg_daily"], lead, out["reorder_point"], out["days_of_stock"])
    ]
    need = out["status"].isin(STATUS_ORDER[:2])
    out["suggested_qty"] = np.where(need, np.ceil((target - out["stock"]).clip(lower=0)), 0).astype(int)
    out["est_cost"] = out["suggested_qty"] * out["unit_cost"]

    if abc is not None and not abc.empty:
        out = out.merge(abc[["product", "abc_class"]], on="product", how="left")
        out["abc_class"] = out["abc_class"].fillna("-")
    else:
        out["abc_class"] = "-"

    # 排序：先看狀態緊急程度，同狀態中 A 類商品優先
    out["_s"] = out["status"].map({s: i for i, s in enumerate(STATUS_ORDER)})
    out = out.sort_values(["_s", "abc_class", "days_of_stock"]).drop(columns="_s").reset_index(drop=True)

    missing = sorted(set(sold["product"]) - set(inventory["product"]))
    if missing:
        log.warning(MODULE, f"有 {len(missing)} 項商品有銷售紀錄但不在庫存表中：{', '.join(missing[:5])}"
                            + ("…" if len(missing) > 5 else ""))

    counts = out["status"].value_counts()
    log.info(MODULE, "補貨建議完成：" + "、".join(f"{s} {counts.get(s, 0)} 項" for s in STATUS_ORDER))
    cols = ["product", "abc_class", "status", "stock", "avg_daily", "days_of_stock", "lead_time_days",
            "reorder_point", "suggested_qty", "est_cost"]
    return out[cols], missing


if __name__ == "__main__":
    # 自我測試：在專案資料夾執行  python -m modules.inventory
    from modules.analytics import abc_analysis, prepare
    from modules.data_loader import generate_sample_inventory, generate_sample_sales
    from modules.validator import validate_inventory, validate_sales

    log = RunLog()
    raw = generate_sample_sales(log=log)
    sales = prepare(validate_sales(raw, log).df)
    inv = validate_inventory(generate_sample_inventory(raw, log=log), log).df
    table, missing = reorder_suggestions(sales, inv, abc=abc_analysis(sales, log=log), log=log)
    pd.set_option("display.width", 200)
    print(table.head(12).round(1))
    print(table["status"].value_counts())

    # 規則檢查
    red = table[table["status"] == "🔴 立即補貨"]
    assert (red["suggested_qty"] > 0).all()
    assert (table[table["status"] == "🟢 庫存充足"]["suggested_qty"] == 0).all()
    assert table.loc[table["product"] == "中秋月餅禮盒", "status"].iloc[0] == "⚪ 沒有銷售"
    assert missing == []
    print("✅ inventory 模組測試通過")
