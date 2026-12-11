"""analytics.py — 分析運算模組

這個模組只做計算、不管畫面，所以可以單獨測試，也可以換成別的介面使用。

包含四種分析：
1. 營運 KPI：營收、毛利率、訂單數、客單價
2. ABC 分析：找出貢獻大部分營收的關鍵商品（帕累托 80/20 法則）
3. RFM 分群：依「最近消費、消費頻率、消費金額」把會員分群
4. 時段熱度：哪一天、哪個時段最忙

輸入：validator 清理過的銷售 DataFrame
輸出：各種統計表（DataFrame 或 dict）
"""

import numpy as np
import pandas as pd

from modules.logger import RunLog

MODULE = "analytics"
WEEKDAYS = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    """加上後面分析都會用到的欄位：營收、成本、毛利、日期、星期、小時。"""
    out = df.copy()
    out["revenue"] = out["quantity"] * out["unit_price"]
    out["cost"] = out["quantity"] * out["unit_cost"]
    out["profit"] = out["revenue"] - out["cost"]
    out["date"] = out["datetime"].dt.normalize()
    out["weekday"] = out["datetime"].dt.dayofweek
    out["hour"] = out["datetime"].dt.hour
    return out


def filter_dates(df: pd.DataFrame, start, end) -> pd.DataFrame:
    """只保留指定日期區間（含頭尾）的資料。"""
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    return df[(df["date"] >= start) & (df["date"] <= end)]


# ---------- 1. KPI ----------

def compute_kpis(df: pd.DataFrame, has_cost: bool = True, log: RunLog | None = None) -> dict:
    log = log or RunLog()
    revenue = float(df["revenue"].sum())
    orders = int(df["order_id"].nunique())
    days = int(df["date"].nunique())
    kpi = {
        "revenue": revenue,
        "orders": orders,
        "items": int(df["quantity"].sum()),
        "aov": revenue / orders if orders else 0.0,          # 客單價
        "days": days,
        "daily_revenue": revenue / days if days else 0.0,
        "gross_margin": None,
        "profit": None,
    }
    if has_cost:
        with_cost = df.dropna(subset=["cost"])
        if len(with_cost) and with_cost["revenue"].sum() > 0:
            kpi["profit"] = float(with_cost["profit"].sum())
            kpi["gross_margin"] = kpi["profit"] / float(with_cost["revenue"].sum())
    log.info(MODULE, f"KPI 計算完成：營收 {revenue:,.0f}、訂單 {orders}、客單價 {kpi['aov']:,.1f}")
    return kpi


def daily_trend(df: pd.DataFrame) -> pd.DataFrame:
    out = df.groupby("date").agg(revenue=("revenue", "sum"), orders=("order_id", "nunique")).reset_index()
    out["revenue_7d"] = out["revenue"].rolling(7, min_periods=1).mean()  # 7 日移動平均，看趨勢
    return out


def category_summary(df: pd.DataFrame) -> pd.DataFrame:
    out = (df.groupby("category")
             .agg(revenue=("revenue", "sum"), quantity=("quantity", "sum"), profit=("profit", "sum"))
             .sort_values("revenue", ascending=False)
             .reset_index())
    out["share"] = out["revenue"] / out["revenue"].sum()
    return out


# ---------- 2. ABC 分析 ----------

def abc_analysis(df: pd.DataFrame, a_cut: float = 0.8, b_cut: float = 0.95,
                 log: RunLog | None = None) -> pd.DataFrame:
    """依營收由高到低排序，累積到 80% 的商品是 A 類，80%～95% 是 B 類，其餘是 C 類。"""
    log = log or RunLog()
    # 用商品名稱分組；同一商品若被標成不同類別，取最常出現的那個
    out = (df.groupby("product")
             .agg(category=("category", lambda s: s.mode().iat[0]),
                  quantity=("quantity", "sum"), revenue=("revenue", "sum"))
             .sort_values("revenue", ascending=False)
             .reset_index())
    total = out["revenue"].sum()
    out["share"] = out["revenue"] / total
    out["cum_share"] = out["share"].cumsum()
    # 用「這個商品之前的累積比例」判斷，確保跨過 80% 的那個商品也算 A 類
    before = out["cum_share"] - out["share"]
    out["abc_class"] = np.select([before < a_cut, before < b_cut], ["A", "B"], default="C")
    out.insert(0, "rank", range(1, len(out) + 1))
    counts = out["abc_class"].value_counts().to_dict()
    log.info(MODULE, f"ABC 分析完成：A 類 {counts.get('A', 0)} 項、B 類 {counts.get('B', 0)} 項、C 類 {counts.get('C', 0)} 項")
    return out


def abc_summary(abc: pd.DataFrame) -> pd.DataFrame:
    out = (abc.groupby("abc_class")
              .agg(products=("product", "count"), revenue=("revenue", "sum"))
              .reindex(["A", "B", "C"]).fillna(0).reset_index())
    out["products"] = out["products"].astype(int)
    out["product_share"] = out["products"] / out["products"].sum()
    out["revenue_share"] = out["revenue"] / out["revenue"].sum()
    return out


# ---------- 3. RFM 分群 ----------

SEGMENT_ACTIONS = {
    "冠軍顧客": "最近常來、買得多。提供會員專屬優惠或新品搶先試吃，維持關係。",
    "忠誠顧客": "穩定回購的主力客群。推出集點或滿額贈，提高每次消費金額。",
    "新顧客": "最近才開始來。第二次消費的優惠券最有效，幫助他們養成習慣。",
    "潛力顧客": "最近有來但次數不多。推薦熱銷 A 類商品，增加回訪理由。",
    "流失風險": "以前常來，最近卻沒出現。盡快用簡訊或 LINE 發送回流優惠。",
    "沉睡顧客": "很久沒來、次數也少。成本有限時可以優先度放低。",
}


def _score(series: pd.Series, higher_is_better: bool = True) -> pd.Series:
    """依排名把數值切成 1～5 分（各約 20% 的人）。"""
    ranked = series.rank(method="first", ascending=higher_is_better, pct=True)
    return np.ceil(ranked * 5).clip(1, 5).astype(int)


def _segment(r: int, f: int) -> str:
    if r >= 4 and f >= 4:
        return "冠軍顧客"
    if r >= 3 and f >= 3:
        return "忠誠顧客"
    if r >= 4:
        return "新顧客"
    if r == 3:
        return "潛力顧客"
    if f >= 3:
        return "流失風險"
    return "沉睡顧客"


def rfm_analysis(df: pd.DataFrame, log: RunLog | None = None) -> pd.DataFrame:
    """R = 距離上次消費幾天（越小越好），F = 消費次數，M = 消費總金額。"""
    log = log or RunLog()
    members = df[df["customer_id"] != ""]
    if members.empty:
        log.warning(MODULE, "沒有會員資料，略過 RFM 分析")
        return pd.DataFrame()
    ref_date = members["date"].max() + pd.Timedelta(days=1)
    out = (members.groupby("customer_id")
                  .agg(last_purchase=("date", "max"),
                       frequency=("order_id", "nunique"),
                       monetary=("revenue", "sum"))
                  .reset_index())
    out["recency_days"] = (ref_date - out["last_purchase"]).dt.days
    out["R"] = _score(out["recency_days"], higher_is_better=False)
    out["F"] = _score(out["frequency"])
    out["M"] = _score(out["monetary"])
    out["segment"] = [_segment(r, f) for r, f in zip(out["R"], out["F"])]
    log.info(MODULE, f"RFM 分析完成：{len(out)} 位會員，基準日 {ref_date:%Y-%m-%d}")
    return out[["customer_id", "last_purchase", "recency_days", "frequency", "monetary",
                "R", "F", "M", "segment"]]


def rfm_summary(rfm: pd.DataFrame) -> pd.DataFrame:
    out = (rfm.groupby("segment")
              .agg(customers=("customer_id", "count"),
                   avg_recency=("recency_days", "mean"),
                   avg_frequency=("frequency", "mean"),
                   revenue=("monetary", "sum"))
              .reindex(list(SEGMENT_ACTIONS)).dropna(subset=["customers"]).reset_index())
    out["customers"] = out["customers"].astype(int)
    out["revenue_share"] = out["revenue"] / out["revenue"].sum()
    out["action"] = out["segment"].map(SEGMENT_ACTIONS)
    return out


# ---------- 4. 時段熱度 ----------

def hourly_heatmap(df: pd.DataFrame, value: str = "orders") -> pd.DataFrame:
    """回傳「星期 × 小時」的表格。value 可選 orders（訂單數）或 revenue（營收）。

    數字是「平均每天」的量，因為資料期間內每個星期幾出現的次數不一定相同。
    """
    if value == "orders":
        base = df.groupby(["date", "weekday", "hour"])["order_id"].nunique()
    else:
        base = df.groupby(["date", "weekday", "hour"])["revenue"].sum()
    base = base.reset_index(name="v")
    n_days = df.groupby("weekday")["date"].nunique()
    total = base.groupby(["weekday", "hour"])["v"].sum().reset_index()
    total["v"] = total["v"] / total["weekday"].map(n_days)
    table = total.pivot(index="weekday", columns="hour", values="v").reindex(range(7)).fillna(0)
    table.index = [WEEKDAYS[i] for i in table.index]
    return table


def peak_slots(heat: pd.DataFrame, top: int = 3) -> list:
    """找出最忙的幾個時段，例如 [("週六", 18, 12.3), ...]。"""
    stacked = heat.stack().sort_values(ascending=False).head(top)
    return [(day, int(hour), float(v)) for (day, hour), v in stacked.items()]


if __name__ == "__main__":
    # 自我測試：在專案資料夾執行  python -m modules.analytics
    from modules.data_loader import generate_sample_sales
    from modules.validator import validate_sales

    log = RunLog()
    df = prepare(validate_sales(generate_sample_sales(log=log), log).df)

    kpi = compute_kpis(df, log=log)
    print({k: round(v, 3) if isinstance(v, float) else v for k, v in kpi.items()})
    assert 0 < kpi["gross_margin"] < 1

    abc = abc_analysis(df, log=log)
    print(abc_summary(abc))
    assert abc["abc_class"].iloc[0] == "A"
    assert abs(abc["share"].sum() - 1) < 1e-9

    rfm = rfm_analysis(df, log=log)
    print(rfm_summary(rfm)[["segment", "customers", "avg_recency", "avg_frequency"]])
    assert rfm["R"].between(1, 5).all()

    heat = hourly_heatmap(df)
    print("最忙時段：", peak_slots(heat))
    assert heat.shape[0] == 7
    print("✅ analytics 模組測試通過")
