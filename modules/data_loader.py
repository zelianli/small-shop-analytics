"""data_loader.py — 資料讀取模組

負責兩件事：
1. 讀取使用者上傳的 CSV / Excel 檔（自動處理 UTF-8 和 Big5 編碼）
2. 產生「社區雜貨店」的範例資料，讓沒有檔案的人也能直接試用

輸入：上傳的檔案，或是「要不要加入錯誤資料」的選項
輸出：pandas DataFrame
"""

import io

import numpy as np
import pandas as pd

from modules.logger import RunLog

MODULE = "data_loader"

# 銷售明細需要的欄位（英文欄名比較不會遇到編碼問題）
SALES_COLUMNS = [
    "order_id",     # 訂單編號
    "datetime",     # 交易時間，例如 2026-11-30 18:25
    "customer_id",  # 會員編號（非會員可留空）
    "product",      # 商品名稱
    "category",     # 商品類別
    "quantity",     # 數量
    "unit_price",   # 售價
    "unit_cost",    # 進貨成本
]

INVENTORY_COLUMNS = [
    "product",         # 商品名稱
    "stock",           # 目前庫存
    "lead_time_days",  # 下單後幾天會到貨
]

# 範例商品：名稱、類別、售價、成本、受歡迎程度（數字越大越常被買）
SAMPLE_PRODUCTS = [
    ("鮮奶 936ml", "乳製品", 95, 72, 30),
    ("無糖優酪乳", "乳製品", 45, 30, 12),
    ("起司片", "乳製品", 89, 60, 5),
    ("茶葉蛋", "熟食", 13, 6, 40),
    ("御飯糰", "熟食", 35, 22, 28),
    ("微波便當", "熟食", 85, 55, 20),
    ("關東煮組合", "熟食", 60, 33, 9),
    ("美式咖啡", "飲料", 45, 15, 35),
    ("拿鐵", "飲料", 60, 22, 25),
    ("無糖綠茶 600ml", "飲料", 25, 14, 22),
    ("運動飲料", "飲料", 29, 17, 10),
    ("礦泉水 600ml", "飲料", 20, 9, 18),
    ("可樂 600ml", "飲料", 35, 21, 8),
    ("吐司", "麵包糕點", 45, 28, 15),
    ("菠蘿麵包", "麵包糕點", 30, 16, 9),
    ("蛋糕捲", "麵包糕點", 55, 32, 4),
    ("洋芋片", "零食", 39, 24, 11),
    ("巧克力", "零食", 45, 28, 6),
    ("餅乾禮盒", "零食", 199, 130, 2),
    ("牛肉乾", "零食", 120, 78, 2),
    ("衛生紙 12入", "日用品", 159, 115, 5),
    ("洗碗精", "日用品", 69, 42, 2),
    ("牙膏", "日用品", 89, 55, 2),
    ("垃圾袋", "日用品", 49, 30, 3),
    ("電池 4入", "日用品", 129, 80, 1),
    ("冷凍水餃", "冷凍食品", 129, 85, 6),
    ("冰淇淋", "冷凍食品", 49, 28, 7),
    ("冷凍披薩", "冷凍食品", 169, 110, 2),
    ("雞蛋 10入", "生鮮", 75, 58, 10),
    ("香蕉", "生鮮", 35, 20, 8),
]

# 一天中各時段的來客比例（7 點到 22 點）：早餐、午餐、下班後是高峰
HOUR_WEIGHTS = {
    7: 8, 8: 9, 9: 5, 10: 3, 11: 5, 12: 8, 13: 5, 14: 3,
    15: 3, 16: 4, 17: 7, 18: 9, 19: 8, 20: 5, 21: 3,
}


# ---------- 讀取檔案 ----------

def read_table(uploaded_file, log: RunLog | None = None) -> pd.DataFrame:
    """讀取上傳的 CSV 或 Excel 檔。

    台灣常見的 CSV 是 Excel 存的 Big5 編碼，所以會依序嘗試幾種編碼。
    讀不了就丟出 ValueError，讓 app.py 顯示友善的錯誤訊息。
    """
    log = log or RunLog()
    name = getattr(uploaded_file, "name", str(uploaded_file))
    if hasattr(uploaded_file, "read"):
        if hasattr(uploaded_file, "seek"):
            uploaded_file.seek(0)  # 畫面重新整理時，確保從檔案開頭讀起
        raw = uploaded_file.read()
    else:
        with open(uploaded_file, "rb") as f:
            raw = f.read()

    if name.lower().endswith((".xlsx", ".xls")):
        try:
            df = pd.read_excel(io.BytesIO(raw))
        except Exception as e:  # noqa: BLE001
            log.error(MODULE, f"無法讀取 Excel 檔 {name}：{e}")
            raise ValueError(f"無法讀取 Excel 檔「{name}」，請確認檔案沒有損壞。") from e
        log.info(MODULE, f"讀取 Excel 檔 {name}，共 {len(df)} 列")
        return df

    for encoding in ("utf-8-sig", "cp950", "big5"):
        try:
            df = pd.read_csv(io.BytesIO(raw), encoding=encoding)
            log.info(MODULE, f"讀取 CSV 檔 {name}（編碼 {encoding}），共 {len(df)} 列")
            return df
        except UnicodeDecodeError:
            continue
        except Exception as e:  # noqa: BLE001
            log.error(MODULE, f"無法解析 CSV 檔 {name}：{e}")
            raise ValueError(f"無法解析「{name}」，請確認它是 CSV 格式。") from e

    log.error(MODULE, f"{name} 的文字編碼無法辨識")
    raise ValueError(f"「{name}」的文字編碼無法辨識，請用 Excel 另存成「CSV UTF-8」後再上傳。")


def to_csv_bytes(df: pd.DataFrame) -> bytes:
    """轉成 CSV 位元組，加上 BOM 讓 Excel 打開時中文不會變亂碼。"""
    return df.to_csv(index=False).encode("utf-8-sig")


# ---------- 範例資料 ----------

def generate_sample_sales(days: int = 90, seed: int = 42, add_errors: bool = False,
                          log: RunLog | None = None) -> pd.DataFrame:
    """產生社區雜貨店的銷售明細範例資料。

    設計重點（讓分析結果看得出東西）：
    - 少數商品賣得特別好 → ABC 分析會有明顯的 A 類
    - 會員有忠誠客、新客、流失客 → RFM 分群有意義
    - 週末人比較多、早晚有尖峰 → 時段熱度圖有變化
    """
    log = log or RunLog()
    rng = np.random.default_rng(seed)

    end = pd.Timestamp("2026-11-30")
    dates = pd.date_range(end=end, periods=days, freq="D")

    names = [p[0] for p in SAMPLE_PRODUCTS]
    info = {p[0]: p for p in SAMPLE_PRODUCTS}
    # 取 1.8 次方讓熱門商品更集中，貼近真實店家「少數商品賺大部分錢」的狀況
    popularity = np.array([p[4] for p in SAMPLE_PRODUCTS], dtype=float) ** 1.8
    popularity /= popularity.sum()

    hours = np.array(list(HOUR_WEIGHTS.keys()))
    hour_p = np.array(list(HOUR_WEIGHTS.values()), dtype=float)
    hour_p /= hour_p.sum()

    # 200 位會員：每人來店的頻率不同，另有一部分已流失或剛加入
    n_customers = 200
    customer_ids = [f"C{i:04d}" for i in range(1, n_customers + 1)]
    loyalty = rng.gamma(shape=0.8, scale=1.0, size=n_customers)
    life_type = rng.choice(["regular", "churned", "new"], size=n_customers, p=[0.7, 0.15, 0.15])

    rows = []
    for day_idx, day in enumerate(dates):
        weekend = day.dayofweek >= 5
        n_orders = int(rng.poisson(55 * (1.3 if weekend else 1.0) * (1 + day_idx / days * 0.1)))

        # 今天哪些會員可能出現
        active = np.ones(n_customers, dtype=bool)
        active[(life_type == "churned") & (day_idx > days * 0.45)] = False
        active[(life_type == "new") & (day_idx < days * 0.7)] = False
        weights = loyalty * active
        weights = weights / weights.sum()

        for seq in range(1, n_orders + 1):
            order_id = f"O{day:%Y%m%d}-{seq:04d}"
            hour = int(rng.choice(hours, p=hour_p))
            minute = int(rng.integers(0, 60))
            ts = day + pd.Timedelta(hours=hour, minutes=minute)
            is_member = rng.random() < 0.65
            customer = customer_ids[rng.choice(n_customers, p=weights)] if is_member else ""

            n_items = int(rng.choice([1, 2, 3, 4], p=[0.45, 0.3, 0.17, 0.08]))
            chosen = rng.choice(len(names), size=n_items, replace=False, p=popularity)
            for idx in chosen:
                name, category, price, cost, _ = info[names[idx]]
                qty = int(rng.choice([1, 2, 3], p=[0.75, 0.2, 0.05]))
                rows.append([order_id, ts.strftime("%Y-%m-%d %H:%M"), customer,
                             name, category, qty, price, cost])

    df = pd.DataFrame(rows, columns=SALES_COLUMNS)
    log.info(MODULE, f"產生範例銷售資料：{days} 天、{df['order_id'].nunique()} 筆訂單、{len(df)} 列明細")

    if add_errors:
        df = _inject_errors(df, rng, log)
    return df


def _inject_errors(df: pd.DataFrame, rng, log: RunLog) -> pd.DataFrame:
    """故意加入常見的髒資料，用來展示 validator 的清理能力。"""
    df = df.astype({"quantity": "object", "unit_price": "object", "datetime": "object"})
    bad = df.sample(n=12, random_state=1).copy()
    bad.iloc[0:3, df.columns.get_loc("datetime")] = ["2026-13-45 10:00", "昨天下午", ""]
    bad.iloc[3:5, df.columns.get_loc("quantity")] = ["三", ""]
    bad.iloc[5:7, df.columns.get_loc("quantity")] = [-1, -2]          # 退貨
    bad.iloc[7:9, df.columns.get_loc("unit_price")] = ["", "免費"]
    bad.iloc[9:12, df.columns.get_loc("product")] = ["", "  鮮奶 936ml ", "鮮奶 936ml  "]
    bad.iloc[9:12, df.columns.get_loc("category")] = "乳製品"
    bad.iloc[9:12, df.columns.get_loc("unit_price")] = 95
    bad.iloc[9:12, df.columns.get_loc("unit_cost")] = 72
    bad["order_id"] = [f"ERR-{i:03d}" for i in range(len(bad))]
    duplicates = df.sample(n=8, random_state=2)                         # 重複上傳的列
    df = pd.concat([df, bad, duplicates], ignore_index=True)
    log.warning(MODULE, "已加入 12 列錯誤資料與 8 列重複資料（展示資料清理用）")
    return df


def generate_sample_inventory(sales: pd.DataFrame, seed: int = 7,
                              log: RunLog | None = None) -> pd.DataFrame:
    """依照範例銷售量，產生一份「有的快缺貨、有的太多」的庫存表。"""
    log = log or RunLog()
    rng = np.random.default_rng(seed)
    clean = sales.copy()
    clean["quantity"] = pd.to_numeric(clean["quantity"], errors="coerce")
    clean["date"] = pd.to_datetime(clean["datetime"], errors="coerce").dt.date
    n_days = max(clean["date"].nunique(), 1)
    daily = clean.groupby("product")["quantity"].sum() / n_days

    rows = []
    for name, *_ in SAMPLE_PRODUCTS:
        avg = float(daily.get(name, 0))
        days_cover = float(rng.choice([2, 6, 9, 14, 20, 60, 90], p=[0.14, 0.14, 0.16, 0.2, 0.18, 0.1, 0.08]))
        rows.append([name, int(round(avg * days_cover)), int(rng.integers(2, 6))])
    rows.append(["中秋月餅禮盒", 36, 10])  # 季節商品，完全沒賣 → 會被標成庫存過多
    inv = pd.DataFrame(rows, columns=INVENTORY_COLUMNS)
    log.info(MODULE, f"產生範例庫存資料：{len(inv)} 項商品")
    return inv


if __name__ == "__main__":
    # 自我測試：在專案資料夾執行  python -m modules.data_loader
    log = RunLog()
    sales = generate_sample_sales(log=log)
    inv = generate_sample_inventory(sales, log=log)
    print(sales.head(), "\n")
    print(inv.head(), "\n")
    assert list(sales.columns) == SALES_COLUMNS
    assert sales["order_id"].nunique() > 3000

    dirty = generate_sample_sales(add_errors=True, log=log)
    assert len(dirty) == len(sales) + 20

    # 測試讀檔：把資料存成 Big5 再讀回來
    buf = io.BytesIO(inv.to_csv(index=False).encode("cp950"))
    buf.name = "test.csv"
    back = read_table(buf, log=log)
    assert back.shape == inv.shape
    print("✅ data_loader 模組測試通過")
