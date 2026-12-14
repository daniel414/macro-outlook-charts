# 鏈上日報寫作規則（routine 只讀資料包 pack_onchain.txt 與本檔）

資料包：packs/runner.py prepare onchain 產生。內容有 draft_text（onchain_six 產生並通過自檢的草稿）、previous_text（上一版）、state、alert_state（成本線穿越）、checks_before。

## 做法
1. 鏈上文字由程式產生並自檢。以 draft_text 為準，不改數字、不改段落結構。
2. 若 draft_rc 不是 0 或出現 self-check FAIL，不發布，回報原因。
3. 只有 draft 的敘述和 state 裡的實際位置不符時，才改寫該句，並依實際走勢寫：價格在哪幾條成本線的上面或下面、是否穿越。不套固定句子。
4. alert_state 的 crossed 有內容時，代表成本線穿越，照原本規則通知 Manager。
5. fresh 為 False 代表資料日沒有更新，照原本規則處理並註明資料日。

## 文字規則
- 全部繁體中文，口語，不用 emoji，不加免責聲明。
- 時間寫「MM/DD HH:MM (UTC+8)」，月日補零。不寫「台北時間」。
- 不寫距離、來源名稱、帳號、網址，不寫「現價來源」。不寫 CheckOnChain、Bitview、Coin Metrics、Glassnode、CoinGlass 等來源名。
- 均線寫 MA120。
- 不寫「數天」「數週」。
- 同一個數字在全文只出現一次。
- 不加括號註解。
- 不寫 OKX、CryptoQuant、CQ、Hyperliquid、「已移除」。不寫街哥、鋒哥。
- 不寫死的敘述句；沒有真正的新聞來源，不把內容歸因於新聞。
