"""report.py — 報告匯出模組

把分析結果整理成一份 Excel 檔，每種分析一個工作表，
欄位名稱翻成中文、自動調整欄寬、凍結標題列，讓店家老闆打開就能看。

這裡也放了「英文欄名 → 中文欄名」的對照表，畫面（app.py）和報告共用同一份，
這樣兩邊的用詞才會一致。

輸入：{工作表名稱: DataFrame} 和 KPI 摘要
輸出：Excel 檔的位元組（給 Streamlit 的下載按鈕使用）
"""

import io

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill

from modules.logger import RunLog

MODULE = "report"

COLUMN_LABELS = {
    "rank": "排名", "product": "商品", "category": "類別", "quantity": "銷售數量",
    "revenue": "營收", "profit": "毛利", "share": "營收占比", "cum_share": "累積占比",
    "abc_class": "ABC 分類", "products": "商品數", "product_share": "商品數占比",
    "revenue_share": "營收占比",
    "customer_id": "會員編號", "last_purchase": "最後消費日", "recency_days": "距今天數 (R)",
    "frequency": "消費次數 (F)", "monetary": "消費金額 (M)", "R": "R 分數", "F": "F 分數",
    "M": "M 分數", "segment": "顧客分群", "customers": "人數", "avg_recency": "平均距今天數",
    "avg_frequency": "平均消費次數", "action": "建議行動",
    "status": "狀態", "stock": "目前庫存", "avg_daily": "平均日銷量", "days_of_stock": "可賣天數",
    "lead_time_days": "到貨天數", "reorder_point": "再訂購點", "suggested_qty": "建議訂購量",
    "est_cost": "預估進貨金額",
    "date": "日期", "orders": "訂單數", "revenue_7d": "7 日平均營收",
}


def zh_columns(df: pd.DataFrame) -> pd.DataFrame:
    """把欄位名稱換成中文（沒有在對照表裡的維持原樣）。"""
    return df.rename(columns=COLUMN_LABELS)


def _display_width(value) -> int:
    """中文字大約佔兩個英文字的寬度。"""
    text = str(value)
    return sum(2 if ord(ch) > 127 else 1 for ch in text)


def _format_sheet(ws):
    header_fill = PatternFill("solid", fgColor="1F4E79")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = "A2"
    for column in ws.columns:
        width = max(_display_width(c.value) for c in column if c.value is not None) if column else 8
        ws.column_dimensions[column[0].column_letter].width = min(max(width + 2, 8), 50)


def build_excel(sheets: dict, kpi: dict | None = None, period: str = "",
                log: RunLog | None = None) -> bytes:
    log = log or RunLog()
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        if kpi:
            margin = f"{kpi['gross_margin']:.1%}" if kpi.get("gross_margin") is not None else "（無成本資料）"
            summary = pd.DataFrame(
                [
                    ("分析期間", period),
                    ("總營收", f"{kpi['revenue']:,.0f}"),
                    ("訂單數", f"{kpi['orders']:,}"),
                    ("客單價", f"{kpi['aov']:,.1f}"),
                    ("平均日營收", f"{kpi['daily_revenue']:,.0f}"),
                    ("毛利率", margin),
                ],
                columns=["項目", "數值"],
            )
            summary.to_excel(writer, sheet_name="摘要", index=False)

        for name, df in sheets.items():
            if df is None or df.empty:
                continue
            out = df.copy()
            for col in out.columns:  # Excel 不支援有時區的時間，也不需要「無限大」
                if pd.api.types.is_datetime64_any_dtype(out[col]):
                    out[col] = out[col].dt.date
                elif pd.api.types.is_float_dtype(out[col]):
                    out[col] = out[col].where(out[col] != float("inf")).round(2)
            zh_columns(out).to_excel(writer, sheet_name=name[:31], index=False)

        for ws in writer.book.worksheets:
            _format_sheet(ws)

    data = buffer.getvalue()
    log.info(MODULE, f"Excel 報告產生完成：{len(writer.book.worksheets)} 個工作表，{len(data) / 1024:.0f} KB")
    return data


if __name__ == "__main__":
    # 自我測試：在專案資料夾執行  python -m modules.report
    from openpyxl import load_workbook

    from modules.analytics import abc_analysis, compute_kpis, prepare, rfm_analysis
    from modules.data_loader import generate_sample_sales
    from modules.validator import validate_sales

    log = RunLog()
    df = prepare(validate_sales(generate_sample_sales(log=log), log).df)
    data = build_excel({"ABC分析": abc_analysis(df, log=log), "RFM分群": rfm_analysis(df, log=log)},
                       kpi=compute_kpis(df, log=log), period="測試期間", log=log)
    wb = load_workbook(io.BytesIO(data))
    print("工作表：", wb.sheetnames)
    assert wb.sheetnames == ["摘要", "ABC分析", "RFM分群"]
    assert wb["ABC分析"]["B1"].value == "商品"
    print("✅ report 模組測試通過")
