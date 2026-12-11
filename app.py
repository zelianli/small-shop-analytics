"""小店數據軍師：銷售分析與補貨決策支援系統

app.py 只負責「畫面」：接收使用者的操作、呼叫各個模組、把結果顯示出來。
所有的計算都放在 modules/ 資料夾裡，這樣畫面和運算可以分開修改、分開測試。

啟動方式（在終端機）：streamlit run app.py
"""

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from modules.analytics import (SEGMENT_ACTIONS, abc_analysis, abc_summary, category_summary,
                               compute_kpis, daily_trend, filter_dates, hourly_heatmap,
                               peak_slots, prepare, rfm_analysis, rfm_summary)
from modules.data_loader import (generate_sample_inventory, generate_sample_sales,
                                 read_table, to_csv_bytes)
from modules.inventory import STATUS_ORDER, reorder_suggestions
from modules.logger import RunLog
from modules.report import build_excel, zh_columns
from modules.validator import validate_inventory, validate_sales

AUTHOR = "李澤廉｜S14240011"  

# 圖表顏色：ABC 三類用三個容易分辨（色盲也看得出差異）的顏色，其他圖表用單一藍色
ABC_COLORS = {"A": "#257de0", "B": "#f47230", "C": "#00b894"}
MAIN_COLOR = "#257de0"
CONTEXT_COLOR = "#b5b5b5"

MONEY = "{:,.0f}"
PCT = "{:.1%}"
ONE_DECIMAL = "{:,.1f}"

st.set_page_config(page_title="小店數據軍師", page_icon="🏪", layout="wide")
log = RunLog()  # 每次操作畫面都會建立新的紀錄


# ---------- 小工具 ----------

@st.cache_data(show_spinner="正在產生範例資料…")
def load_sample(add_errors: bool):
    """範例資料只需要產生一次，之後直接用快取，畫面會比較快。"""
    sample_log = RunLog()
    sales = generate_sample_sales(add_errors=add_errors, log=sample_log)
    inventory = generate_sample_inventory(sales, log=sample_log)
    return sales, inventory, sample_log.records


def show_table(df: pd.DataFrame, formats: dict | None = None, height: int | None = None):
    """把表格欄位換成中文、套上數字格式後顯示。formats 的 key 用中文欄名。"""
    view = zh_columns(df)
    styler = view.style.format(formats or {}, na_rep="—")
    kwargs = {"height": height} if height else {}
    st.dataframe(styler, hide_index=True, **kwargs)


def show_messages(messages):
    for level, text in messages:
        {"success": st.success, "info": st.info, "warning": st.warning, "error": st.error}[level](text)


def tidy(fig, height=380):
    """統一圖表外觀：細格線、圖例在上方、留白一致。"""
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=40, b=10),
                      legend=dict(orientation="h", y=1.08, x=0, title_text=""),
                      hoverlabel=dict(font_size=13))
    return fig


# ---------- 側邊欄：資料來源 ----------

st.sidebar.title("🏪 小店數據軍師")
st.sidebar.header("① 資料來源")
source = st.sidebar.radio("選擇資料來源", ["使用範例資料", "上傳我的資料"], label_visibility="collapsed")

if source == "使用範例資料":
    add_errors = st.sidebar.checkbox("加入錯誤資料（展示資料清理功能）", value=False)
    raw_sales, raw_inventory, records = load_sample(add_errors)
    log.records.extend(records)
    st.sidebar.caption("範例：社區雜貨店 2026/9～11 月的銷售與庫存資料（虛構）。")
else:
    template_sales, template_inv, _ = load_sample(False)
    sales_file = st.sidebar.file_uploader("銷售明細（必填）", type=["csv", "xlsx"])
    inv_file = st.sidebar.file_uploader("庫存資料（選填，補貨建議需要）", type=["csv", "xlsx"])
    with st.sidebar.expander("📄 下載範例格式"):
        st.caption("照著範例的欄位名稱整理你的資料，再上傳。")
        st.download_button("銷售明細範例.csv", to_csv_bytes(template_sales.head(100)),
                           "sales_template.csv", "text/csv")
        st.download_button("庫存資料範例.csv", to_csv_bytes(template_inv),
                           "inventory_template.csv", "text/csv")

    if sales_file is None:
        st.title("🏪 小店數據軍師")
        st.subheader("銷售分析與補貨決策支援系統")
        st.info("👈 請在左側上傳銷售明細，或切換成「使用範例資料」直接試用。")
        st.markdown(
            """
            **銷售明細需要的欄位**

            | 欄位 | 說明 | 必填 |
            |---|---|---|
            | order_id | 訂單編號 | ✅ |
            | datetime | 交易時間，例如 2026-11-30 18:25 | ✅ |
            | product | 商品名稱 | ✅ |
            | quantity | 數量 | ✅ |
            | unit_price | 售價 | ✅ |
            | customer_id | 會員編號（非會員留空） | 選填，RFM 分群需要 |
            | category | 商品類別 | 選填 |
            | unit_cost | 進貨成本 | 選填，計算毛利需要 |

            **庫存資料需要的欄位**：product（商品名稱）、stock（目前庫存）、lead_time_days（到貨天數）
            """
        )
        st.stop()

    try:
        raw_sales = read_table(sales_file, log)
        raw_inventory = read_table(inv_file, log) if inv_file is not None else None
    except ValueError as e:
        st.error(str(e))
        st.stop()


# ---------- 資料檢查 ----------

sales_check = validate_sales(raw_sales, log)
inv_check = validate_inventory(raw_inventory, log) if raw_inventory is not None else None

if not sales_check.ok:
    st.title("🏪 小店數據軍師")
    st.error("資料有問題，無法進行分析：")
    show_messages(sales_check.messages)
    st.stop()

sales_all = prepare(sales_check.df)
inventory = inv_check.df if inv_check is not None and inv_check.ok else None


# ---------- 側邊欄：分析設定 ----------

st.sidebar.header("② 分析期間")
min_d, max_d = sales_all["date"].min().date(), sales_all["date"].max().date()
picked = st.sidebar.date_input("分析期間", value=(min_d, max_d), min_value=min_d, max_value=max_d,
                               label_visibility="collapsed")
start, end = picked if isinstance(picked, (tuple, list)) and len(picked) == 2 else (min_d, max_d)
sales = filter_dates(sales_all, start, end)
log.info("app", f"分析期間 {start} ～ {end}，{len(sales)} 列明細")
if sales.empty:
    st.warning("這段期間沒有銷售資料，請換一個日期範圍。")
    st.stop()

st.sidebar.header("③ 補貨參數")
safety_days = st.sidebar.slider("安全庫存天數", 0, 14, 3,
                                help="多準備幾天的量，以防銷量突然變多或到貨延遲。")
cover_days = st.sidebar.slider("每次備貨天數", 3, 30, 7,
                               help="補貨時要準備幾天份的量。天數越多，下單次數越少，但壓的錢越多。")
overstock_days = st.sidebar.slider("庫存過多門檻（天）", 30, 120, 45,
                                   help="目前庫存可以賣超過這麼多天，就視為庫存過多。")

with st.sidebar.expander("ℹ️ 關於本系統"):
    st.markdown(f"**作者**：{AUTHOR}\n\n"
                "Vibe Coding 課程期末專題。以 Python + Streamlit 開發，"
                "程式依功能拆成資料讀取、檢查清理、分析、補貨、報告、紀錄六個模組。")


# ---------- 計算 ----------

kpi = compute_kpis(sales, has_cost=sales_check.has_cost, log=log)
trend = daily_trend(sales)
categories = category_summary(sales)
abc = abc_analysis(sales, log=log)
abc_sum = abc_summary(abc)
rfm = rfm_analysis(sales, log=log) if sales_check.has_customer else pd.DataFrame()
rfm_sum = rfm_summary(rfm) if not rfm.empty else pd.DataFrame()
heat_orders = hourly_heatmap(sales, "orders")
if inventory is not None:
    reorder, missing_products = reorder_suggestions(sales, inventory, safety_days, cover_days,
                                                    overstock_days, abc=abc, log=log)
else:
    reorder, missing_products = None, []


# ---------- 頁首 ----------

st.title("🏪 小店數據軍師")
st.caption(f"銷售分析與補貨決策支援系統｜分析期間：{start} ～ {end}（{kpi['days']} 天）")

has_issue = any(level in ("warning", "error") for level, _ in sales_check.messages)
with st.expander("🔍 資料檢查結果" + ("（有資料被清理，點開查看）" if has_issue else "：資料正常"),
                 expanded=has_issue):
    show_messages(sales_check.messages)
    if inv_check is not None:
        show_messages(inv_check.messages)

tabs = st.tabs(["📊 營運總覽", "🏷️ 商品 ABC 分析", "👥 顧客 RFM 分群", "⏰ 時段熱度",
                "📦 補貨建議", "📥 下載報告", "🛠️ 系統紀錄"])


# ---------- 1. 營運總覽 ----------

with tabs[0]:
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("總營收", f"${kpi['revenue']:,.0f}", help="數量 × 售價的加總")
    c2.metric("訂單數", f"{kpi['orders']:,}")
    c3.metric("客單價", f"${kpi['aov']:,.0f}", help="平均每張訂單的金額 = 總營收 ÷ 訂單數")
    c4.metric("毛利率", PCT.format(kpi["gross_margin"]) if kpi["gross_margin"] is not None else "—",
              help="(營收 − 成本) ÷ 營收")

    # 自動產生的重點摘要：把數字翻譯成老闆看得懂的一句話
    st.subheader("💡 重點摘要")
    a_row = abc_sum[abc_sum["abc_class"] == "A"].iloc[0]
    top_cat = categories.iloc[0]
    day, hour, _ = peak_slots(heat_orders, 1)[0]
    insights = [
        f"**{int(a_row['products'])} 項 A 類商品**（占全部商品 {a_row['product_share']:.0%}）"
        f"貢獻了 **{a_row['revenue_share']:.0%} 的營收**，這些商品絕對不能缺貨。",
        f"營收最高的類別是 **{top_cat['category']}**，占總營收 {top_cat['share']:.0%}。",
        f"最忙的時段是 **{day} {hour}:00～{hour + 1}:00**，可以優先安排人力。",
    ]
    if not rfm_sum.empty and "流失風險" in set(rfm_sum["segment"]):
        n_risk = int(rfm_sum.loc[rfm_sum["segment"] == "流失風險", "customers"].iloc[0])
        insights.append(f"有 **{n_risk} 位會員**以前常來、最近卻沒出現（流失風險），建議盡快發送回流優惠。")
    if reorder is not None:
        n_red = int((reorder["status"] == STATUS_ORDER[0]).sum())
        if n_red:
            insights.append(f"有 **{n_red} 項商品需要立即補貨**，否則在貨到之前就會賣完。")
    for text in insights:
        st.markdown(f"- {text}")

    left, right = st.columns([3, 2])
    with left:
        st.subheader("每日營收趨勢")
        fig = go.Figure()
        fig.add_scatter(x=trend["date"], y=trend["revenue"], name="每日營收", mode="lines",
                        line=dict(color=CONTEXT_COLOR, width=1.5),
                        hovertemplate="%{x|%Y-%m-%d}<br>營收 $%{y:,.0f}<extra></extra>")
        fig.add_scatter(x=trend["date"], y=trend["revenue_7d"], name="7 日平均", mode="lines",
                        line=dict(color=MAIN_COLOR, width=2.5),
                        hovertemplate="%{x|%Y-%m-%d}<br>7 日平均 $%{y:,.0f}<extra></extra>")
        fig.update_yaxes(title="營收（元）", tickformat=",")
        st.plotly_chart(tidy(fig))
    with right:
        st.subheader("各類別營收")
        cat_view = categories.sort_values("revenue").assign(label=lambda d: d["share"].map("{:.0%}".format))
        fig = px.bar(cat_view, x="revenue", y="category", orientation="h", text="label")
        fig.update_traces(marker_color=MAIN_COLOR, textposition="outside", cliponaxis=False,
                          hovertemplate="%{y}<br>營收 $%{x:,.0f}<extra></extra>")
        fig.update_layout(xaxis_title="營收（元）", yaxis_title=None)
        st.plotly_chart(tidy(fig))


# ---------- 2. ABC 分析 ----------

with tabs[1]:
    with st.expander("❓ 什麼是 ABC 分析？"):
        st.markdown(
            "把商品依營收由高到低排序，計算累積占比：\n"
            "- **A 類**：累積到前 80% 營收的商品 → 重點管理，**絕不能缺貨**，放在最好的陳列位置\n"
            "- **B 類**：80%～95% → 定期檢查即可\n"
            "- **C 類**：最後 5% → 考慮減少進貨量，或用新商品替換\n\n"
            "背後是「帕累托法則」：通常少數商品就貢獻了大部分的營收。"
        )
    cols = st.columns(3)
    for col, (_, row) in zip(cols, abc_sum.iterrows()):
        col.metric(f"{row['abc_class']} 類商品", f"{int(row['products'])} 項",
                   f"貢獻 {row['revenue_share']:.0%} 營收", delta_color="off")

    st.subheader("各商品營收（依 ABC 分類）")
    fig = px.bar(abc, x="product", y="revenue", color="abc_class",
                 color_discrete_map=ABC_COLORS, category_orders={"abc_class": ["A", "B", "C"]},
                 labels={"abc_class": "分類", "product": "", "revenue": "營收（元）"},
                 custom_data=["abc_class", "share"])
    fig.update_traces(hovertemplate="%{x}<br>%{customdata[0]} 類｜營收 $%{y:,.0f}"
                                    "（占 %{customdata[1]:.1%}）<extra></extra>")
    fig.update_xaxes(categoryorder="total descending", tickangle=-45)
    st.plotly_chart(tidy(fig, 420))

    st.subheader("累積營收占比")
    fig = px.line(abc.assign(cum_pct=abc["cum_share"] * 100), x="product", y="cum_pct", markers=True,
                  labels={"product": "", "cum_pct": "累積占比（%）"})
    fig.update_traces(line=dict(color=MAIN_COLOR, width=2), marker=dict(size=8),
                      hovertemplate="%{x}<br>累積到這個商品：%{y:.1f}%<extra></extra>")
    fig.add_hline(y=80, line_dash="dash", line_color=CONTEXT_COLOR,
                  annotation_text="80%（A 類界線）", annotation_position="bottom right")
    fig.update_yaxes(range=[0, 105])
    fig.update_xaxes(tickangle=-45)
    st.plotly_chart(tidy(fig, 360))

    st.subheader("明細")
    show_table(abc, {"營收": MONEY, "營收占比": PCT, "累積占比": PCT, "銷售數量": "{:,.0f}"}, height=420)


# ---------- 3. RFM 分群 ----------

with tabs[2]:
    if rfm.empty:
        st.info("資料中沒有會員編號（customer_id），無法進行 RFM 顧客分群。")
    else:
        with st.expander("❓ 什麼是 RFM 分群？"):
            st.markdown(
                "用三個指標替每位會員打 1～5 分（依排名切成五等分）：\n"
                "- **R（Recency）**：距離上次消費幾天，越近分數越高\n"
                "- **F（Frequency）**：消費次數，越多分數越高\n"
                "- **M（Monetary）**：消費總金額，越多分數越高\n\n"
                "再依 R 和 F 分數把會員分成六群，每一群用不同的行銷方式對待，"
                "比「全部會員都發一樣的優惠券」更省錢也更有效。"
            )
        c1, c2, c3 = st.columns(3)
        c1.metric("會員人數", f"{len(rfm):,} 位")
        member_rev = rfm["monetary"].sum()
        c2.metric("會員貢獻營收", PCT.format(member_rev / kpi["revenue"]))
        c3.metric("會員平均消費次數", f"{rfm['frequency'].mean():.1f} 次")

        left, right = st.columns(2)
        with left:
            st.subheader("各群人數")
            fig = px.bar(rfm_sum, x="segment", y="customers",
                         labels={"segment": "", "customers": "人數"}, text="customers")
            fig.update_traces(marker_color=MAIN_COLOR, textposition="outside", cliponaxis=False,
                              hovertemplate="%{x}：%{y} 位<extra></extra>")
            st.plotly_chart(tidy(fig, 340))
        with right:
            st.subheader("各群營收占比")
            seg_view = rfm_sum.assign(pct=rfm_sum["revenue_share"] * 100,
                                      label=rfm_sum["revenue_share"].map("{:.0%}".format))
            fig = px.bar(seg_view, x="segment", y="pct", text="label",
                         labels={"segment": "", "pct": "占會員營收（%）"})
            fig.update_traces(marker_color=MAIN_COLOR, textposition="outside", cliponaxis=False,
                              hovertemplate="%{x}：%{y:.1f}%<extra></extra>")
            st.plotly_chart(tidy(fig, 340))

        st.subheader("各群特徵與建議行動")
        show_table(rfm_sum.drop(columns=["revenue"]),
                   {"平均距今天數": "{:.1f}", "平均消費次數": "{:.1f}", "營收占比": PCT})

        st.subheader("會員名單")
        segment = st.selectbox("選擇要查看的分群", list(rfm_sum["segment"]))
        members = rfm[rfm["segment"] == segment].sort_values("monetary", ascending=False)
        st.caption(f"{segment}：{SEGMENT_ACTIONS[segment]}")
        show_table(members, {"最後消費日": "{:%Y-%m-%d}", "消費金額 (M)": MONEY}, height=300)
        st.download_button(f"下載「{segment}」名單 CSV（可用來發送優惠）",
                           to_csv_bytes(zh_columns(members)), f"members_{segment}.csv", "text/csv")


# ---------- 4. 時段熱度 ----------

with tabs[3]:
    metric = st.radio("顯示", ["平均訂單數", "平均營收"], horizontal=True)
    heat = heat_orders if metric == "平均訂單數" else hourly_heatmap(sales, "revenue")
    st.subheader(f"星期 × 時段：每天{metric}")
    fig = px.imshow(heat, color_continuous_scale="Blues", aspect="auto",
                    text_auto=".1f" if metric == "平均訂單數" else ",.0f",
                    labels=dict(x="時段（幾點）", y="", color=metric))
    fig.update_traces(hovertemplate="%{y} %{x}:00<br>" + metric + "：%{z:,.1f}<extra></extra>")
    fig.update_xaxes(dtick=1, side="top")
    st.plotly_chart(tidy(fig, 420))

    peaks = peak_slots(heat, 3)
    st.markdown("**最忙的三個時段**")
    for i, (d, h, v) in enumerate(peaks, 1):
        st.markdown(f"{i}. {d} {h}:00～{h + 1}:00（每天{metric}約 {v:,.1f}）")
    st.caption("排班建議：尖峰時段增加櫃台人力；顏色最淺的時段可以安排補貨、盤點或清潔。")


# ---------- 5. 補貨建議 ----------

with tabs[4]:
    if reorder is None:
        st.info("請在左側上傳庫存資料（product、stock、lead_time_days）才能產生補貨建議。")
        if inv_check is not None and not inv_check.ok:
            show_messages(inv_check.messages)
    else:
        with st.expander("❓ 補貨建議怎麼算？"):
            st.markdown(
                f"- **平均日銷量** = 分析期間總銷量 ÷ {kpi['days']} 天\n"
                f"- **再訂購點** = 平均日銷量 × (到貨天數 + 安全庫存 {safety_days} 天)\n"
                f"- **建議訂購量** = 平均日銷量 × (到貨天數 + 安全庫存 + 備貨 {cover_days} 天) − 目前庫存\n\n"
                "狀態判斷：\n"
                "- 🔴 **立即補貨**：目前庫存撐不到新貨送達\n"
                "- 🟡 **建議補貨**：庫存已低於再訂購點\n"
                f"- 🔵 **庫存過多**：目前庫存可以賣超過 {overstock_days} 天，資金被壓住了\n"
                "- ⚪ **沒有銷售**：分析期間完全沒賣出，考慮促銷出清\n\n"
                "**限制**：假設未來銷量和過去平均相同，沒有考慮節日、促銷、季節變化。"
            )
        need = reorder[reorder["suggested_qty"] > 0]
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("🔴 立即補貨", f"{(reorder['status'] == STATUS_ORDER[0]).sum()} 項")
        c2.metric("🟡 建議補貨", f"{(reorder['status'] == STATUS_ORDER[1]).sum()} 項")
        c3.metric("預估進貨金額", f"${need['est_cost'].sum():,.0f}" if sales_check.has_cost else "—")
        c4.metric("🔵⚪ 庫存過多／滯銷", f"{reorder['status'].isin(STATUS_ORDER[3:]).sum()} 項")

        if missing_products:
            st.warning(f"以下商品有銷售紀錄，但庫存表裡沒有：{', '.join(missing_products)}")

        chosen = st.multiselect("篩選狀態", STATUS_ORDER, default=STATUS_ORDER)
        view = reorder[reorder["status"].isin(chosen)].copy()
        view["days_of_stock"] = view["days_of_stock"].where(view["days_of_stock"] != float("inf"))  # 沒賣出的商品顯示「—」
        show_table(view, {"平均日銷量": ONE_DECIMAL, "可賣天數": ONE_DECIMAL, "再訂購點": ONE_DECIMAL,
                          "目前庫存": "{:,.0f}", "到貨天數": "{:.0f}", "建議訂購量": "{:,.0f}",
                          "預估進貨金額": MONEY}, height=460)
        st.download_button("下載進貨單 CSV（只含需要補貨的商品）",
                           to_csv_bytes(zh_columns(need[["product", "abc_class", "status", "stock",
                                                         "suggested_qty", "est_cost"]])),
                           f"purchase_order_{end}.csv", "text/csv")


# ---------- 6. 下載報告 ----------

with tabs[5]:
    st.subheader("📥 下載完整分析報告（Excel）")
    st.markdown("報告包含：摘要、每日營收、類別營收、ABC 分析、RFM 分群、會員名單、時段熱度、補貨建議。")
    sheets = {
        "每日營收": trend,
        "類別營收": categories,
        "ABC分析": abc,
        "RFM分群": rfm_sum,
        "會員名單": rfm,
        "時段熱度(平均訂單數)": heat_orders.reset_index(names="星期"),
        "補貨建議": reorder,
    }
    excel = build_excel(sheets, kpi=kpi, period=f"{start} ～ {end}", log=log)
    st.download_button("⬇️ 下載 Excel 報告", excel, f"小店分析報告_{start}_{end}.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       type="primary")


# ---------- 7. 系統紀錄 ----------

with tabs[6]:
    st.subheader("🛠️ 系統紀錄")
    st.caption("記錄這次執行每個模組做了什麼。發生錯誤時，看最後幾行通常就能找到原因。")
    c1, c2, c3 = st.columns(3)
    c1.metric("一般訊息", log.count("INFO"))
    c2.metric("警告", log.count("WARNING"))
    c3.metric("錯誤", log.count("ERROR"))
    st.dataframe(pd.DataFrame(log.as_rows()), hide_index=True)
