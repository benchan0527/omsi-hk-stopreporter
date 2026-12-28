# OMSI 2 香港巴士報站、電牌、DPIP V2.1 及八達通 DDU 一鍵生成器 & 模擬器

**OMSI 2 Hong Kong Bus StopReporter (GPS 6W/8W & CF Card), DPIP V2.1, Octopus DDU & KMB GX HOF All-in-One Builder and Web Simulator.**

## 主要功能 Features

- **自動抓取電牌（Presbc LED Displays）**：自動從 `display-collection.presbc.com` 搜尋路線對應的 Hanover / Gorba 電牌並生成 `[addterminus]`。
- **自動對接香港政府開放數據（HK Gov Open Data）**：讀取 KMB / LWB API 與運輸署 `ROUTE_BUS.xml` / `FARE_BUS.xml`，自動填入 DDU 分段收費與中英文目的地。
- **GPS（新版）與 CF 卡（舊版）嚴格分流**：
  - **GPS 6字 / 8字 (`6WGPS` / `8WGPS`)**：
    - 依 `GPShoilun.osc` 1.0 秒向上滾動時序，以取樣級精準合成 `48kHz` 16-bit PCM WAV（滾動後播放粵語 → 滾動後播放英語 → 滾動後播放普通話，並自動寫入實測 `Engsec Pthsec`）。
    - 自動生成完整 **DPIP V2.1** 七大資料夾貼圖（`8_words_chi`、`3_stop_mon`、`LONG_5_stop`、`LONG_route`、`LONG_stop_list`、`LONG_base_color`、`LONG_dot`），並確保頭站不含 `_`。
  - **CF 卡 6字 (`6WCF`)**：
    - 僅使用舊版 CF 卡報站資料（自動從多日期資料夾揀選最新 CF 版本），頭站自動補齊全形中文路線號（如 `５１`）及半形英文路線號（如 `51`）。
    - 保留原檔三語結構（向上滾動同時播放廣播），自動將舊式 μ-law WAV 1:1 轉為標準 PCM WAV。
- **官方 LED 字庫直讀與 DPIP 正常中文雙軌解碼**：
  - LED 點陣（`6mon/`、`mon/`）直讀 `omsi_builder/data/dispdbcs.bin`（371 個 `16×16` 自訂字模）及 `DispSBCS.bin`（65 個 `5×7` 半形字模）。
  - DPIP V2.1 與 DDU 自動將 `#TWO`、`#TSN`、`#YEN` 等代碼解碼為正常 Unicode 中文及英數。
- **八達通 DDU 中文目的地貼圖**：自動生成 `GX7767_DDUDestination/Light/` 及 `Dark/` `280×44` BMP。
- **Cherryland V6 KMB GX HOF 格式輸出**：直接打包為標準 OMSI 2 `Documents/` 與 `Vehicles/` 目錄結構。
- **內置網頁版報站機 & DDU 模擬器 (`/simulator`)**：支援 16 行點陣 LED 向上滾動動畫、音訊同步鎖定、GPS/CF 模式切換、DPIP V2.1 預覽、八達通 DDU/BCP 操作及電牌檔案完整性檢查。

## 快速開始 Quick Start

```bash
pip install -r requirements.txt
python omsi_builder/app.py
```

或在 Windows 直接雙擊 [`omsi_builder/start.bat`](omsi_builder/start.bat)。啟動後會自動開啟瀏覽器：

- 主生成器：`http://127.0.0.1:8765/`
- 報站機・DDU 模擬器：`http://127.0.0.1:8765/simulator`

> **字型需求**：程式會自動使用 Windows 內置字型（`C:\Windows\Fonts\mingliu.ttc` 及 `msjh.ttc` / `msjhbd.ttc`），無需額外放置 `.ttc` 檔。
