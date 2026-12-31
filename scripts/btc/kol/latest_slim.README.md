# kol/latest_slim.json（/btckol 精簡版內容，btc-3 每次更新 latest_view.json 後一併寫）

- as_of：必須與 latest_view.json 的 updated_at 完全相同（YYYY-MM-DD HH:MM），不同就視為過期，kol_chart.py 改用自動精簡並印 SLIM_WARN。
- common_levels：最多 6 條，由高到低，格式「壓 64–65K｜KillaXBT：說明；SailorManCrypto：說明」。每條說明 ≤ 2 個人、每人一句完整短句，不截斷。
- divergence：一段 ≤ 90 字的主要分歧。
- accounts：只放立場為偏多／偏空／中性、且 7 天內有談 BTC 的人；未談 BTC 的人不要放。
  - handle：與 latest_view.json 相同。
  - line：一句立場，≤ 16 字。
  - points：2–4 條重點，每條 ≤ 30 字，只留近 3 天仍有效的價位；不寫舊日誌、個股、標的不明的貼文、重複內容。
  - omit：true 表示這次不顯示此人（選填）。
- 禁用字（出現就整組圖不發）：未談、標的無法確認、無法確認、不列入、不列為、屬個股、未註明、未給 BTC、數天、數週、數日、網址、距今、距離、距現價。
- 價位寫 K（例 58.4–58.7K），文字訊息會自動轉成 58,400–58,700。分析師一律寫顯示名稱，由 kol/kol_accounts.json 的 name 讀取，例如 CryptoCon；不寫 @帳號。輸出時 kol_chart.py 與 publish_btc.py 會透過 kol/display_names.py 自動轉換，並去除 emoji 與標語尾巴。圖片或文字出現 @英數字，或出現鋒哥、街哥、托尼老師，就不會發布。accounts[].handle 仍保留 X 帳號，只供內部對應。

## common_levels 改為程式計算（2026-11-26，Daniel：要公正）
- slim 的 common_levels 不再由 routine 判讀後手寫。kol_chart.py 每次出圖／出文字時，用 kol/consensus_levels.py 從 latest_view.json 每位分析師的 price_levels 重算（一人一票、±1.5% 合併、至少 3 人）。
- routine 只需要維護每位分析師的 price_levels（見 kol/README.md）；slim 裡的 common_levels 可留空或照舊，會被覆蓋。
- 沒有任何帳號有 price_levels 時才退回 slim 原本的清單，並印 SLIM_WARN consensus_no_price_levels。
- 手動同步檔案：python3 kol/consensus_levels.py --apply（寫 latest_slim.json、latest_view.json 的 common_levels、latest_view.md 共同價位）。查各價位有誰提：python3 kol/consensus_levels.py --explain

## overview：第一頁直接總結（2026-12-09，Manager 轉 Daniel）
- 新欄位 `overview`：一段 2–4 句白話總結，約 120–150 字，圖上最多 6 行，超過會 LAYOUT_CHECK FAIL（ov:too_long）。
- 內容依 latest_view.json／latest_slim.json 裡的實際貼文寫：多空中性怎麼分布、大家最近主要在講什麼（見底、築底、反彈、投降等）、提到的關鍵價位。不要套固定句子；沒有人提到價位就不寫價位。
- 上方比例條已列出偏多／中性／偏空人數，總結裡不要再重複寫這些數字；整頁每個數字只出現一次。
- 輸出規則照舊：不寫 OKX、CryptoQuant、CQ、Hyperliquid、已移除的分析師名稱、距離、網址、數天、數週，不加括號、不用 emoji。overview 也會進 banned_hits 檢查。
- 開關：kol/kol_layout.json 的 `page1_summary`（true 開、false 關；2026-12-09 14:4x 起已開，true）。環境變數 `KOL_PAGE1_SUMMARY=1`／`0` 可暫時覆蓋，不改存檔設定，用來出預覽。
- 開啟時：第一頁「共同價位」區塊換成「整體總結」＋overview，且不再另外畫「主要分歧」（內容併入總結，避免同一價位重複出現）。overview 空白時整組圖不出（no_overview）。
- 關閉時：第一頁照舊畫共同價位與主要分歧，輸出與改版前完全相同。
- 預覽：`KOL_PAGE1_SUMMARY=1 .venv/bin/python kol_chart.py --layout slim --out-prefix <路徑前綴>`
- 補充（2026-12-09 14:2x，Manager 看過預覽後決定）：開關打開時，第一頁時間寫「更新 12/09 14:13」，不寫任何時區；第一頁頁尾改成「4dan.app · 整理分析師近期談到 BTC 的重點 · 1/3」（拿掉人數），上方「本期談到 BTC 共 19 位」保留；「主要分歧」不另外畫，併入總結。第二、三頁時間與頁尾照舊。
- /btckol 文字版（publish_btc.py 的 kol_text）：讀同一個開關。打開時把【共同關注價位】與【主要分歧】換成【整體總結】＋overview，時間同樣寫「更新 12/09 14:13」；關閉時文字版完全照舊。只看文字不發布：`python3 publish_btc.py --kol-text`（可加 KOL_PAGE1_SUMMARY=1 預覽新版）。

## overview_text：文字版整體總結（2026-12-09，Manager 轉 Daniel）
- 新欄位 `overview_text`：內容和 `overview` 同一個總結，但不得含任何阿拉伯數字（價位、人數、百分比都不寫），例如「有人等更低價再接，也有人看反彈有限」。價位只留在各分析師自己那一行。
- 圖片第一頁繼續用有數字的 `overview`；/btckol 文字版（publish_btc.py kol_text）優先用 `overview_text`，缺才退回 `overview` 並印 WARN。
- 若 `overview_text` 含任何數字，文字版不會產出（kol slim text blocked），圖片不受影響。
- overview_text 也會進 banned_hits 檢查（OKX、CryptoQuant、CQ、Hyperliquid、距離、網址、數天、數週、已移除分析師名稱等）。
- 時間寫法（2026-12-29 起，Daniel 12/16 規則）：所有 LINE 輸出都不寫時區，只寫時間，例如「更新 12/09 14:13」；(UTC+8)、GMT、台北時間等都不寫。時間仍以台北時間為準。line、points、overview、overview_text 也不要夾帶時區；若有，kol_chart.py 與 publish_btc.py 會自動拿掉，/btckol 文字發布前由 verify_kol 再檢查一次，仍有時區就不發。
