# /btc 寫作規則（routine 只讀資料包 pack_btc.txt 與本檔）

資料包：packs/runner.py prepare btc 產生。內容有 draft_summary、draft_forecast（程式產生的草稿）、levels、previous_published（上一版）、short_model_state、onchain_state、checks_before、checks_draft。

## 做法
1. 以草稿為底。/btc 的數字、段落、價位由程式產生，不要改數字，不要自己補價位。
2. 只有在草稿的敘述和資料包裡的實際走勢不符時才改寫該句。敘述要依 previous_published 到現在的實際變化寫：價格相對主區間的位置、是否重畫區間、成本線是否被跌破或站回。不要套用固定句子，也不要沿用上一版已經不成立的說法。
3. 若草稿正常且與實際走勢一致，直接沿用草稿，不重寫。
4. 若 checks_before 出現 WARN、SHORT_FALLBACK、range_breakout_pending，照 routine 原本的處理方式，並在給 Manager 的回報寫出 WARN 原文。

## 文字規則
- 全部繁體中文，口語，不用 emoji，不加免責聲明。
- 時間寫「MM/DD HH:MM」，月日補零，例如「12/09 06:32」。一律用台北時間換算，但不寫任何時區標示（UTC+8、GMT、台北時間等都不寫）；上一版若有也不要沿用。摘要標題的「YYYY.MM.DD HH:MM」照草稿保留。
- 不寫距離、來源名稱、帳號、網址，不寫「現價來源」。
- 均線寫 MA120。
- 不寫「數天」「數週」。
- 同一個數字在全文只出現一次。
- 不加括號註解。
- 不寫 OKX、CryptoQuant、CQ、Hyperliquid、「已移除」。
- 不寫街哥、鋒哥。
- 不寫死的敘述句；沒有真正的新聞來源，不把任何內容歸因於新聞。
- 每次執行只抓一次價格，沿用資料包裡的現價。
- 需要短線方向判斷時，給出短線方向，不只列資料。
