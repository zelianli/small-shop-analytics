"""logger.py — 系統紀錄模組

用途：把每一步「做了什麼、結果如何」記下來。
程式出錯時，打開畫面上的「系統紀錄」分頁，就能看出是哪一步出問題。

每次使用者操作網頁時，app.py 會建立一個新的 RunLog，
再把它傳給各個模組使用，所以不同使用者的紀錄不會混在一起。
"""

import logging
from datetime import datetime

# 同時把紀錄印到終端機（Streamlit Cloud 的 Manage app → Logs 也看得到）
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
_console = logging.getLogger("small_shop")


class RunLog:
    """收集單次執行過程中的紀錄。"""

    LEVELS = {"INFO": "ℹ️", "WARNING": "⚠️", "ERROR": "❌"}

    def __init__(self):
        self.records = []  # 每筆是 dict: time, level, module, message

    def _add(self, level, module, message):
        self.records.append(
            {
                "time": datetime.now().strftime("%H:%M:%S"),
                "level": level,
                "module": module,
                "message": message,
            }
        )
        _console.log(getattr(logging, level), f"[{module}] {message}")

    def info(self, module, message):
        self._add("INFO", module, message)

    def warning(self, module, message):
        self._add("WARNING", module, message)

    def error(self, module, message):
        self._add("ERROR", module, message)

    def as_rows(self):
        """轉成可以直接顯示成表格的格式。"""
        return [
            {
                "時間": r["time"],
                "等級": f"{self.LEVELS[r['level']]} {r['level']}",
                "模組": r["module"],
                "訊息": r["message"],
            }
            for r in self.records
        ]

    def count(self, level):
        return sum(1 for r in self.records if r["level"] == level)


if __name__ == "__main__":
    # 自我測試：在專案資料夾執行  python -m modules.logger
    log = RunLog()
    log.info("logger", "這是一般訊息")
    log.warning("logger", "這是警告")
    log.error("logger", "這是錯誤")
    for row in log.as_rows():
        print(row)
    assert log.count("WARNING") == 1
    print("✅ logger 模組測試通過")
