# 晨報 BTC 段寫作規則（routine 只讀資料包 pack_btc2.txt 與本檔）

資料包：packs/runner.py prepare btc2 產生。內容有 report_slim.txt、report_btc.txt（short_model 輸出）、levels.json、short_model.json、midlong_forecast、btc_summary_draft（大戶、未平倉量、資金費率、Ahr999）、main_range_before／after、previous_btc_md（上一版 btc.md）、onchain_state。

## 做法
1. 依 previous_btc_md 的版面寫 /home/box/shared/morning-report/btc.md：日期一行「YYYY.MM.DD」，【/report 精簡版】區塊，接著完整區塊，最後是大戶持倉、大戶帳戶、未平倉量、資金費率、Ahr999 五行。
2. 現價、時間、關鍵價位一律取資料包，不自己算。main_range_before 與 after 不同代表區間重畫，敘述要反映這件事。
3. 短線方向要給方向判斷，並依實際走勢寫：價格在主區間的位置、是否跌破或站回關鍵價位、MA120 與 MACD 的狀態。不要套固定句子，也不要沿用上一版已經不成立的說法。
4. 不寫「投行目標」那一行（上一版 btc.md 沒有）。
5. 只寫 /home/box/shared/morning-report/btc.md，不動 /report，也不動 Market Analysis 的其他檔案。

## 文字規則
- 全部繁體中文，口語，不用 emoji，不加免責聲明。
- 時間寫「MM/DD HH:MM」，月日補零，自己補寫的行也一樣。一律用台北時間換算，但不寫任何時區標示（UTC+8、GMT、台北時間等都不寫）；previous_btc_md 若有也不要沿用。
- 不寫距離、來源名稱、帳號、網址，不寫「現價來源」。
- 均線寫 MA120。
- 不寫「數天」「數週」。
- 同一個數字在同一區塊只出現一次。
- 不加括號註解。
- 不寫 OKX、CryptoQuant、CQ、Hyperliquid、「已移除」。不寫街哥、鋒哥。
- 不寫死的敘述句；沒有真正的新聞來源，不把內容歸因於新聞。
- 每次執行只抓一次價格。
