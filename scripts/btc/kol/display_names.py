"""/btckol 公開輸出的分析師名稱（Daniel 2026-12-31）：一律用 kol_accounts.json 的 name。"""
import json, os, re

HERE = os.path.dirname(os.path.abspath(__file__))
ACCOUNTS = os.path.join(HERE, "kol_accounts.json")
FORBIDDEN = ("鋒哥", "街哥", "托尼老師", "锋哥", "托尼老师")
AT_HANDLE = re.compile(r"[@＠][A-Za-z0-9_]+")
DECOR = re.compile(
    "[\U0001F000-\U0001FAFF\U0001F1E6-\U0001F1FF\u2600-\u27BF\u2B00-\u2BFF"
    "\u2190-\u21FF\u2300-\u23FF\uFE0E\uFE0F\u200D\u20E3★☆✦✧❤]+"
)

def roster():
    with open(ACCOUNTS, encoding="utf-8") as f:
        return json.load(f)

def clean_name(name):
    n = str(name or "").strip()
    n = re.split(r"\s*[|｜丨]\s*", n, maxsplit=1)[0]
    # 名稱後的宣傳或括號附註，例如「（YT同名）」
    n = re.sub(r"\s*[（(【\[][^（）()【】\[\]]*[）)】\]]\s*$", "", n)
    n = DECOR.sub("", n)
    n = n.strip().lstrip("@＠").strip()
    n = re.sub(r"\s+", " ", n)
    return n.rstrip(" .。·•,，:：;；-_~～")

def forbidden(text):
    return [b for b in FORBIDDEN if b in (text or "")]

def account_name(a):
    raw = str(a.get("name") or "")
    n = clean_name(raw)
    username = a["username"]
    if not n or forbidden(raw) or forbidden(n):
        return username
    return n

def _maps():
    names = {}
    aliases = {}
    displays = set()
    acc = roster()
    for a in acc:
        u = a["username"]
        n = account_name(a)
        names[u.lower()] = n
        aliases[u.lower()] = u
        displays.add(n)
        for al in a.get("aliases") or []:
            au = al.get("username") if isinstance(al, dict) else al
            if au:
                names[au.lower()] = n
                aliases[au.lower()] = u
    # 舊文中常用的簡稱，仍輸出名單目前的顯示名稱
    legacy = {"Cowen": "benjamincowen", "SailorMan": "SailorManCrypto", "Murphy": "Murphychen888"}
    for k, u in legacy.items():
        if u.lower() in names:
            aliases.setdefault(k.lower(), u)
    return names, aliases, displays

def display_name(h):
    h = str(h or "")
    names, aliases, _ = _maps()
    key = h.lstrip("@＠").lower()
    if key in names:
        return names[key]
    if key in aliases:
        return names[aliases[key]]
    return h.lstrip("@＠")

def replace_names(text):
    if not text:
        return text
    names, aliases, displays = _maps()
    lookup = {k: names[u.lower()] for k, u in aliases.items()}

    def term(k):
        left = r"(?<![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9_]", k) else ""
        right = r"(?![A-Za-z0-9_])" if re.search(r"[A-Za-z0-9_]$", k) else ""
        return left + re.escape(k) + right

    # 先保護已是顯示名稱的文字；同一個字串一次替換，避免重複轉換
    keys = sorted(set(aliases) | {d.lower() for d in displays}, key=len, reverse=True)
    pattern = re.compile("|".join(term(k) for k in keys if k), re.I)
    display_lower = {d.lower(): d for d in displays}

    def sub(m):
        s = m.string
        start = m.start()
        token = m.group(0)
        low = token.lower()
        has_at = start > 0 and s[start - 1] in "@＠"
        if low in lookup:
            out = lookup[low]
        elif low in display_lower:
            out = display_lower[low]
        else:
            return token
        return out

    # 將已知 @帳號先處理掉 @，未知的 @ 保留給發布檢查擋下
    def known_at(m):
        token = m.group(1)
        return token if token.lower() in lookup or token.lower() in display_lower else m.group(0)
    text = re.sub(r"[@＠]([A-Za-z0-9_]+)", known_at, text)
    return pattern.sub(sub, text)

def public_issues(text):
    text = text or ""
    issues = []
    ats = sorted(set(AT_HANDLE.findall(text)))
    if ats:
        issues.append("不得出現 @帳號 " + "、".join(ats))
    bad = forbidden(text)
    if bad:
        issues.append("不得出現已移除分析師 " + "、".join(bad))
    return issues
