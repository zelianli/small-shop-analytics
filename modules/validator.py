"""validator.py — 資料檢查與清理模組

真實世界的資料一定有問題：欄位少了、日期打錯、數量是空的、同一筆資料上傳兩次……
這個模組的工作是「先檢查、再清理、最後清楚告訴使用者做了什麼」，
讓後面的分析模組可以放心使用乾淨的資料。

輸入：原始 DataFrame
輸出：ValidationResult（清理後的資料 + 檢查訊息 + 統計數字）
"""

from dataclasses import dataclass, field

import pandas as pd

from modules.logger import RunLog

MODULE = "validator"

# 必要欄位：少了就無法分析
SALES_REQUIRED = ["order_id", "datetime", "product", "quantity", "unit_price"]
# 選填欄位：少了會用預設值，或關掉相關功能
SALES_OPTIONAL = ["customer_id", "category", "unit_cost"]
INVENTORY_REQUIRED = ["product", "stock", "lead_time_days"]


@dataclass
class ValidationResult:
    ok: bool                                   # False 代表有致命錯誤，不能繼續分析
    df: pd.DataFrame | None
    messages: list = field(default_factory=list)  # (等級, 訊息)，等級為 success / info / warning / error
    rows_in: int = 0
    rows_out: int = 0
    has_cost: bool = True                      # 有沒有成本欄位（決定能不能算毛利）
    has_customer: bool = True                  # 有沒有會員欄位（決定能不能做 RFM）

    def add(self, level, text, log: RunLog):
        self.messages.append((level, text))
        getattr(log, "error" if level == "error" else "warning" if level == "warning" else "info")(MODULE, text)


def _normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    """欄位名稱去空白、轉小寫，避免「 Product」這種小錯誤造成找不到欄位。"""
    df = df.copy()
    df.columns = [str(c).strip().lower() for c in df.columns]
    return df


def validate_sales(raw: pd.DataFrame, log: RunLog | None = None) -> ValidationResult:
    log = log or RunLog()
    result = ValidationResult(ok=True, df=None, rows_in=len(raw))
    df = _normalize_columns(raw)

    # 1. 檢查必要欄位
    missing = [c for c in SALES_REQUIRED if c not in df.columns]
    if missing:
        result.ok = False
        result.add("error", f"銷售資料缺少必要欄位：{', '.join(missing)}。"
                            f"必要欄位為 {', '.join(SALES_REQUIRED)}。", log)
        return result
    if df.empty:
        result.ok = False
        result.add("error", "銷售資料是空的。", log)
        return result

    # 2. 選填欄位：沒有就補上預設值
    if "customer_id" not in df.columns:
        df["customer_id"] = ""
        result.has_customer = False
        result.add("warning", "沒有 customer_id 欄位，將無法進行 RFM 顧客分群。", log)
    if "category" not in df.columns:
        df["category"] = "未分類"
        result.add("info", "沒有 category 欄位，所有商品歸為「未分類」。", log)
    if "unit_cost" not in df.columns:
        df["unit_cost"] = pd.NA
        result.has_cost = False
        result.add("warning", "沒有 unit_cost 欄位，將無法計算毛利。", log)

    df = df[SALES_REQUIRED + SALES_OPTIONAL].copy()

    # 3. 文字欄位：去掉前後空白
    for col in ["order_id", "product", "category", "customer_id"]:
        df[col] = df[col].fillna("").astype(str).str.strip()
    df["category"] = df["category"].replace("", "未分類")

    # 4. 轉換型別：轉不過去的會變成空值，下一步再刪掉
    df["datetime"] = pd.to_datetime(df["datetime"], errors="coerce")
    for col in ["quantity", "unit_price", "unit_cost"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    # 5. 逐項刪除有問題的列，並記錄原因
    checks = [
        (df["datetime"].isna(), "交易時間無法辨識"),
        (df["product"] == "", "商品名稱空白"),
        (df["order_id"] == "", "訂單編號空白"),
        (df["quantity"].isna(), "數量不是數字"),
        (df["unit_price"].isna(), "售價不是數字"),
        (df["quantity"] <= 0, "數量小於等於 0（可能是退貨）"),
        (df["unit_price"] < 0, "售價為負數"),
    ]
    remove = pd.Series(False, index=df.index)
    for mask, reason in checks:
        mask = mask.fillna(False) & ~remove  # 同一列只算一次
        n = int(mask.sum())
        if n:
            result.add("warning", f"刪除 {n} 列：{reason}", log)
            remove |= mask
    df = df[~remove]

    # 6. 刪除完全重複的列
    before = len(df)
    df = df.drop_duplicates()
    if before - len(df):
        result.add("warning", f"刪除 {before - len(df)} 列完全重複的資料", log)

    # 7. 成本欄位部分缺漏
    if result.has_cost:
        n_missing_cost = int(df["unit_cost"].isna().sum())
        if n_missing_cost == len(df):
            result.has_cost = False
            result.add("warning", "unit_cost 全部是空的，將無法計算毛利。", log)
        elif n_missing_cost:
            result.add("info", f"{n_missing_cost} 列沒有成本，計算毛利時會排除這些列。", log)

    if result.has_customer and (df["customer_id"] == "").all():
        result.has_customer = False
        result.add("warning", "customer_id 全部是空的，將無法進行 RFM 顧客分群。", log)

    if df.empty:
        result.ok = False
        result.add("error", "清理後沒有任何有效資料，請檢查檔案內容。", log)
        return result

    result.df = df.reset_index(drop=True)
    result.rows_out = len(df)
    removed = result.rows_in - result.rows_out
    result.add("success", f"銷售資料檢查完成：原始 {result.rows_in} 列，有效 {result.rows_out} 列"
                          + (f"（移除 {removed} 列）" if removed else "（沒有發現問題）"), log)
    return result


def validate_inventory(raw: pd.DataFrame, log: RunLog | None = None) -> ValidationResult:
    log = log or RunLog()
    result = ValidationResult(ok=True, df=None, rows_in=len(raw))
    df = _normalize_columns(raw)

    missing = [c for c in INVENTORY_REQUIRED if c not in df.columns]
    if missing:
        result.ok = False
        result.add("error", f"庫存資料缺少必要欄位：{', '.join(missing)}。", log)
        return result

    df = df[INVENTORY_REQUIRED].copy()
    df["product"] = df["product"].fillna("").astype(str).str.strip()
    df["stock"] = pd.to_numeric(df["stock"], errors="coerce")
    df["lead_time_days"] = pd.to_numeric(df["lead_time_days"], errors="coerce")

    bad = (df["product"] == "") | df["stock"].isna() | df["lead_time_days"].isna() \
        | (df["stock"] < 0) | (df["lead_time_days"] < 0)
    if bad.any():
        result.add("warning", f"庫存資料刪除 {int(bad.sum())} 列（商品空白、數字錯誤或為負數）", log)
    df = df[~bad]

    dup = df["product"].duplicated(keep="last")
    if dup.any():
        result.add("warning", f"庫存資料有 {int(dup.sum())} 個商品重複出現，保留最後一筆", log)
    df = df[~dup]

    if df.empty:
        result.ok = False
        result.add("error", "庫存資料清理後沒有有效資料。", log)
        return result

    result.df = df.reset_index(drop=True)
    result.rows_out = len(df)
    result.add("success", f"庫存資料檢查完成：有效 {result.rows_out} 項商品", log)
    return result


if __name__ == "__main__":
    # 自我測試：在專案資料夾執行  python -m modules.validator
    from modules.data_loader import generate_sample_inventory, generate_sample_sales

    log = RunLog()
    clean = generate_sample_sales(log=log)
    r = validate_sales(clean, log)
    assert r.ok and r.rows_out == r.rows_in, "乾淨資料不應該被刪除任何列"

    dirty = generate_sample_sales(add_errors=True, log=log)
    r2 = validate_sales(dirty, log)
    assert r2.ok
    print(f"髒資料：原始 {r2.rows_in} 列 → 有效 {r2.rows_out} 列")
    for level, msg in r2.messages:
        print(f"  [{level}] {msg}")
    # 去掉空白後的「鮮奶 936ml」應該被保留下來，所以有效列數 = 原始乾淨列數 + 2
    assert r2.rows_out == r.rows_out + 2, r2.rows_out

    r3 = validate_sales(clean.drop(columns=["product"]), log)
    assert not r3.ok

    r4 = validate_sales(clean.drop(columns=["unit_cost", "customer_id"]), log)
    assert r4.ok and not r4.has_cost and not r4.has_customer

    inv = validate_inventory(generate_sample_inventory(clean), log)
    assert inv.ok
    print("✅ validator 模組測試通過")
