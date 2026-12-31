#!/usr/bin/python3
"""收集器看門狗：獨立常駐，每 15 分鐘檢查 collect_loop.sh 是否存在、資料是否仍在寫入；停擺時重啟並寫 mech 告警。
用法（只用標準函式庫；不讀 .env、不連網、不推播）：
  collector_watchdog.py install              確保背景 daemon 在跑（可重複執行；卡住的會換掉）
  collector_watchdog.py check                立即檢查一次，必要時重啟收集器並告警
  collector_watchdog.py check --dry-run      只輸出將採取的動作；可加 --simulate-last-write EPOCH
  collector_watchdog.py status               顯示看門狗狀態，不改檔
  collector_watchdog.py daemon               前景執行 daemon（供 install、boot-check 呼叫）
環境：一律先清理。唯一例外是 check --source selfheal：這個短生命程序把呼叫者環境只轉交給 ensure_collector.sh，
讓收集器保有每小時 onchain watch 所需的變數；收集器缺這些變數且閒置時，也由它更換。daemon 與 install 永遠不持有。
共用選項 --root DIR 指向隔離測試目錄；--test-* 只能用在非正式目錄。
第一行輸出固定為「CHECK <結果> …」或「INSTALL <結果> …」，供 selfheal.sh 解析。
exit：0 正常或已恢復；1 收集器在跑但尚未確認新資料，或看門狗沒在跑（status）；2 參數錯誤；3 失敗。
"""
import argparse, contextlib, datetime as dt, fcntl, json, os, signal, sqlite3, subprocess, sys, time, traceback

FORMAL_ROOT = "/workspace/btc-sentiment"
SCRIPT = os.path.realpath(__file__)
NAME = "collector_watchdog.py"
JOB = "collector_watchdog"
SYS_PY = "/usr/bin/python3"
SAFE_ENV = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "SHELL", "TZ")
WATCH_ENV = ("MEDIA_REPO_TOKEN", "ROUTINE_WEBHOOK_SECRET_95C626E320C9")   # onchain/watch_notify.py 需要；這裡只比對名稱
CLK = os.sysconf("SC_CLK_TCK")
LOG_MAX = 2_000_000
FUTURE_TOL = 600     # 超過現在這麼多秒的資料時間視為無效，避免一筆壞值讓停擺永遠偵測不到
# 測試參數：名稱 -> (預設秒數, 說明)
TUNABLES = {
    "stale": (45 * 60, "資料過期門檻"),
    "interval": (15 * 60, "檢查間隔"),
    "poll": (25, "daemon 短睡眠"),
    "wait_data": (60, "重啟後等待新資料"),
    "term_wait": (8, "SIGTERM 後等待"),
    "fail_after": (10 * 60, "重啟後多久仍無新資料即視為失敗"),
    "realert": (60 * 60, "持續失敗再告警間隔"),
    "jump": (5 * 60, "判定 box 曾暫停的時間跳躍"),
    "grace": (10 * 60, "box 暫停後寬限"),
    "grace_recheck": (150, "寬限期間複查間隔"),
    "hb_stale": (45 * 60, "心跳過期門檻"),
    "hb_wait": (40, "等待心跳恢復"),
}


class WatchdogError(Exception):
    pass


# ---------- 環境、時間、檔案 ----------
def clean_env():
    env = {k: os.environ[k] for k in SAFE_ENV if os.environ.get(k)}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env["TZ"] = "Asia/Taipei"
    return env


def reexec_clean():
    """環境不乾淨就以乾淨環境重新 exec 自己；exec 後 /proc/<pid>/environ 也不再含密鑰。"""
    env = clean_env()
    if dict(os.environ) != env:
        os.execve(SYS_PY, [SYS_PY, "-I", SCRIPT] + sys.argv[1:], env)
    time.tzset()


def take_caller_env():
    """取出呼叫者環境（只留在記憶體），並把本程序的 os.environ 換成乾淨的，其他子行程不會繼承到。"""
    caller, env = dict(os.environ), clean_env()
    os.environ.clear()
    os.environ.update(env)
    time.tzset()
    return caller


def fmt(ts):
    return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts is not None else "未知"


def write_atomic(path, text):
    tmp = "%s.tmp.%d" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def flocked(path, timeout):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o644)
    try:
        end = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= end:
                    raise WatchdogError("等待鎖逾時：%s" % path)
                time.sleep(0.1)
        yield
    finally:
        os.close(fd)


class Ctx:
    """一個根目錄的路徑、參數與狀態檔。"""

    def __init__(self, root, tun, source="manual"):
        self.root, self.t, self.source = root, tun, source
        self.caller_env = None      # 只有 check --source selfheal 會設定；不可寫入檔案、參數或日誌
        self.state_dir = os.path.join(root, "state")
        self.logs = os.path.join(root, "logs")
        self.status_path = os.path.join(self.state_dir, "collector_watchdog.json")
        self.lock_path = os.path.join(self.state_dir, "collector_watchdog.lock")
        self.log_path = os.path.join(self.logs, "collector_watchdog.log")
        self.alerts = os.path.join(self.state_dir, "mech_alerts.json")
        self.flag = os.path.join(self.state_dir, "mech_alerts.flag")
        self.alerts_lock = os.path.join(self.state_dir, "mech_alerts.lock")
        self.db = os.path.join(root, "data", "positioning2.db")

    def ensure_dirs(self):
        os.makedirs(self.state_dir, exist_ok=True)
        os.makedirs(self.logs, exist_ok=True)

    def log(self, msg):
        line = "[%s] [%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), self.source, msg)
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError as e:
            print("看門狗日誌寫入失敗：%s；%s" % (e, line), file=sys.stderr)

    def rotate_log(self):
        """只在持有 check 鎖時呼叫。"""
        with contextlib.suppress(OSError):
            if os.path.getsize(self.log_path) > LOG_MAX:
                os.replace(self.log_path, self.log_path + ".1")

    def load(self):
        try:
            with open(self.status_path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def update(self, **kw):
        with flocked(os.path.join(self.state_dir, "collector_watchdog_state.lock"), 20):
            d = self.load()
            d.update(kw)
            write_atomic(self.status_path, json.dumps(d, ensure_ascii=False, indent=1))

    def try_update(self, **kw):
        """狀態檔寫不進去（例如磁碟滿）只記錄，不可因此擋住重啟與告警。"""
        try:
            self.update(**kw)
        except Exception as e:
            self.log("錯誤：狀態檔寫入失敗：%s" % e)


# ---------- 行程 ----------
def proc_stat(pid):
    """回傳 (state, ppid, sid, starttime)；行程不存在則 None。"""
    try:
        with open("/proc/%d/stat" % pid, encoding="utf-8", errors="replace") as f:
            a = f.read().rsplit(")", 1)[1].split()
        return a[0], int(a[1]), int(a[3]), int(a[19])
    except (OSError, IndexError, ValueError):
        return None


def proc_argv(pid):
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            return [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
    except OSError:
        return []


def proc_cwd(pid):
    try:
        return os.readlink("/proc/%d/cwd" % pid)
    except OSError:
        return None


def all_procs():
    out = {}
    for d in os.listdir("/proc"):
        if d.isdigit():
            st = proc_stat(int(d))
            if st and st[0] not in "ZX":
                out[int(d)] = st
    return out


def proc_age(start):
    return max(0.0, time.clock_gettime(time.CLOCK_BOOTTIME) - start / CLK)


def is_collector(pid, root):
    """必須是 shell 直接執行 collect_loop.sh 且 cwd 為 root；vim／tail／bash -n 等不算。"""
    argv = proc_argv(pid)
    if len(argv) < 2 or os.path.basename(argv[0]).lstrip("-") not in ("bash", "sh", "dash"):
        return False
    script = None
    for a in argv[1:]:
        if a.startswith("--"):
            continue
        if a.startswith("-"):
            if "c" in a or "n" in a:
                return False
            continue
        script = a
        break
    if not script or os.path.basename(script) != "collect_loop.sh" or proc_cwd(pid) != root:
        return False
    return not os.path.isabs(script) or os.path.realpath(script) == os.path.realpath(os.path.join(root, "collect_loop.sh"))


def find_collectors(root):
    """回傳 [(pid, starttime)]，舊的在前。迴圈暫時 fork 的子 shell 有相同 cmdline，以 ppid 排除。"""
    tbl = all_procs()
    hit = {p for p in tbl if is_collector(p, root)}
    return sorted(((p, tbl[p][3]) for p in hit if tbl[p][1] not in hit), key=lambda x: x[1])


def find_daemons(root):
    """已取得鎖的 daemon 才會把 cwd 設為 root。"""
    out = []
    for p, st in all_procs().items():
        argv = proc_argv(p)
        for i, a in enumerate(argv[:3]):
            if os.path.basename(a) == NAME:
                if p != os.getpid() and argv[i + 1:i + 2] == ["daemon"] and proc_cwd(p) == root:
                    out.append((p, st[3]))
                break
    return sorted(out, key=lambda x: x[1])


def alive(pid, start):
    st = proc_stat(pid)
    return bool(st and st[0] not in "ZX" and st[3] == start)


def send_signal(pid, start, sig):
    """先取得 pidfd 再核對啟動時間，PID 被重用時不會誤殺。"""
    try:
        fd = os.pidfd_open(pid)
    except OSError:
        return
    try:
        if alive(pid, start):
            signal.pidfd_send_signal(fd, sig)
    except OSError:
        pass
    finally:
        os.close(fd)


def kill_verified(victims, sig_wait, refresh=None):
    """TERM -> 等待 -> KILL。victims {pid: start}；refresh 可在等待期間補進新的子孫。回傳仍存活的 pid。"""
    signaled = set()

    def sweep(sig):
        if refresh:
            refresh(victims)
        for p, s in list(victims.items()):
            if (p, s, sig) not in signaled:
                signaled.add((p, s, sig))
                send_signal(p, s, sig)
                if sig == signal.SIGTERM:
                    send_signal(p, s, signal.SIGCONT)      # 被 STOP 的行程要先繼續才會處理 TERM
        return [p for p, s in victims.items() if alive(p, s)]

    left = list(victims)
    for sig, secs in ((signal.SIGTERM, sig_wait), (signal.SIGKILL, 5)):
        end = time.monotonic() + secs
        while True:
            left = sweep(sig)
            if not left:
                time.sleep(0.2)          # 再掃一次，抓收尾瞬間才出現的子孫
                left = sweep(sig)
                if not left:
                    return []
            if time.monotonic() >= end:
                break
            time.sleep(0.2)
    return left


def kill_collectors(root, procs, term_wait):
    tbl = all_procs()
    protected, p = {1}, os.getpid()
    while p and p not in protected:
        protected.add(p)
        p = tbl[p][1] if p in tbl else 0
    victims = {}
    for pid, start in procs:
        if pid in protected:
            raise WatchdogError("收集器 %d 是看門狗的上層行程，不終止" % pid)
        if alive(pid, start) and is_collector(pid, root):    # 動手前再驗證一次
            victims[pid] = start
    # 收集器自成 session（setsid）時，同 session 且 cwd 相同的孤兒也屬於它
    sids = {q for q in victims if q in tbl and tbl[q][2] == q}

    def refresh(v):
        t = all_procs()
        grew = True
        while grew:
            grew = False
            for q, st in t.items():
                if q in v or q in protected:
                    continue
                parent_ok = st[1] in v and st[1] in t and t[st[1]][3] == v[st[1]]
                if parent_ok or (st[2] in sids and proc_cwd(q) == root):
                    v[q] = st[3]
                    grew = True

    return kill_verified(victims, term_wait, refresh)


def env_names(pid):
    """行程啟動環境的變數名稱集合；值立即丟棄，不保存也不輸出。讀不到則 None。"""
    try:
        with open("/proc/%d/environ" % pid, "rb") as f:
            return {e.split(b"=", 1)[0].decode("utf-8", "replace") for e in f.read().split(b"\0") if e}
    except OSError:
        return None


def is_idle(pid):
    """收集器正在等下一輪：有子行程，且全部是 sleep。"""
    kids = [p for p, st in all_procs().items() if st[1] == pid]
    return bool(kids) and all(os.path.basename((proc_argv(p) or [""])[0]) == "sleep" for p in kids)


# ---------- 資料 ----------
def read_last(db, now, tries=3, dry=False):
    """回傳 (最新寫入 epoch 或 None, 錯誤說明或 None)。唯讀。
    正式檢查使用正常 WAL 讀取；dry-run 在沒有 -wal 時用 immutable，避免產生檔案，並確認讀取期間資料庫沒有變動。"""
    def fingerprint():
        out = []
        for name in (db, db + "-wal"):
            try:
                st = os.stat(name)
                out.append((st.st_ino, st.st_size, st.st_mtime_ns))
            except FileNotFoundError:
                out.append(None)
        return out

    err = None
    for i in range(max(tries, 3) if dry else tries):
        if i:
            time.sleep(1)
        con = None
        try:
            if not os.path.isfile(db):
                err = "資料庫檔案不存在"
                continue
            before = fingerprint()
            immutable = dry and before[1] is None
            q = "?mode=ro&immutable=1" if immutable else "?mode=ro"
            con = sqlite3.connect("file:" + db.replace("%", "%25").replace("?", "%3f").replace("#", "%23") + q, uri=True, timeout=10)
            vals = []
            for src in ("bitget", "deribit"):
                v = con.execute("SELECT MAX(ts) FROM series WHERE src=? AND metric='oi_usd' AND tf='snap' AND ts<=?",
                                (src, int(now) + FUTURE_TOL)).fetchone()[0]
                if isinstance(v, (int, float)) and v > 0:
                    vals.append(float(v))
            if immutable and fingerprint() != before:
                err = "資料庫讀取期間有變動"
                continue
            return (max(vals), None) if vals else (None, "沒有 bitget／deribit 快照資料")
        except (sqlite3.Error, OSError) as e:
            err = "資料庫無法讀取（%s）" % e
        finally:
            if con is not None:
                con.close()
    return None, err


def is_new_data(last, before, since):
    """deribit 的 ts 是 15 分鐘桶起點，所以下限取重啟時刻所在的桶。"""
    return last is not None and last >= since // 900 * 900 and (before is None or last > before)


# ---------- 告警 ----------
def write_alert(ctx, msg):
    """與 mech_jobs.add_alert 同格式、同鎖。既有檔損毀時不覆蓋，直接拋錯。"""
    with flocked(ctx.alerts_lock, 20):
        try:
            with open(ctx.alerts, encoding="utf-8") as f:
                a = json.load(f)
        except FileNotFoundError:
            a = {"open": []}
        except (ValueError, OSError) as e:
            raise WatchdogError("mech_alerts.json 無法解析，保留原檔、未寫入告警（%s）" % e)
        if not isinstance(a, dict) or not isinstance(a.get("open"), list):
            raise WatchdogError("mech_alerts.json 結構不符，保留原檔、未寫入告警")
        key = "%s|%s" % (JOB, msg)
        if not any(isinstance(x, dict) and x.get("key") == key for x in a["open"]):
            a["open"].append({"key": key, "job": JOB, "at": dt.datetime.now().strftime("%m/%d %H:%M"),
                              "msg": msg, "detail": ctx.log_path})
            write_atomic(ctx.alerts, json.dumps(a, ensure_ascii=False, indent=1))
        write_atomic(ctx.flag, dt.datetime.now().isoformat())


def alert_msg(ev, result):
    start = ("停擺開始約 %s（以最後一筆資料寫入時間估算）" % fmt(ev["last_ts"]) if ev.get("last_ts") is not None
             else "停擺開始時間未知（沒有可讀的最後一筆資料寫入時間，無法估算）")
    return "收集器停擺：%s；%s；偵測時間 %s；重啟結果：%s" % (ev["reason"], start, fmt(ev["detected"]), result)


def raise_alert(ctx, ev, result, now):
    """寫告警；失敗時留 alert_pending，之後每次檢查重試，不會無聲遺失。回傳是否成功。"""
    msg = alert_msg(ev, result)
    ctx.log(msg)
    try:
        write_alert(ctx, msg)
    except Exception as e:
        ev["alert_pending"] = True
        ctx.log("錯誤：告警寫入失敗，下次檢查重試：%s" % e)
        print("告警寫入失敗：%s" % e, file=sys.stderr)
        return False
    ev["alert_pending"] = False
    ev["last_alert"] = now
    return True


# ---------- 判斷與執行 ----------
def on_hold(root):
    return any(os.path.exists(os.path.join(root, p)) for p in ("data/maint_hold", "maint_hold"))


def decide(ctx, now, last, err, procs, st):
    """純判斷，不改任何東西。回傳 (動作, 原因)。"""
    t = ctx.t
    stale = last is None or now - last > t["stale"]
    if procs and not stale:
        return "ok", "收集器執行中，最後寫入 %s" % fmt(last)
    if not procs:
        reason = "收集器行程不存在"
    elif last is None:
        reason = "收集器行程仍在，但%s" % (err or "沒有資料")
    else:
        reason = "收集器行程仍在，但資料已 %d 分鐘未更新" % ((now - last) // 60)
    if on_hold(ctx.root):
        return "hold", reason
    if not procs:
        return "start", reason
    if 0 < (st.get("grace_until") or 0) - now <= t["grace"]:
        return "grace", reason
    if proc_age(procs[0][1]) < t["stale"]:
        return "wait", reason
    return "restart", reason


ACTION_TEXT = {
    "ok": "正常，不動作", "hold": "維護保留中，不重啟，只記錄", "start": "將執行 ensure_collector.sh 啟動收集器並告警",
    "grace": "box 剛從暫停恢復，寬限中，稍後複查", "wait": "收集器剛啟動，等待寫入資料，不終止",
    "restart": "將終止收集器及其子孫行程，再執行 ensure_collector.sh 並告警"}


def run_ensure(ctx):
    """執行 ensure_collector.sh，回傳錯誤說明或 None。"""
    try:
        r = subprocess.run(["/bin/bash", os.path.join(ctx.root, "ensure_collector.sh")], cwd=ctx.root,
                           env=clean_env() if ctx.caller_env is None else ctx.caller_env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        return "ensure_collector.sh 執行失敗（%s）" % type(e).__name__
    if r.returncode != 0:
        return "ensure_collector.sh exit %d：%s" % (r.returncode, (r.stderr or r.stdout).strip()[-200:])
    return None


def restore_env(ctx, procs):
    """收集器缺 onchain watch 變數、而呼叫者（selfheal）兩個都有時，趁閒置換成帶呼叫者環境的收集器。
    不需更換回傳 None，否則回傳 (結果碼, 說明)。這是主動更換，不算停擺、不寫告警。"""
    if not ctx.caller_env or not all(ctx.caller_env.get(k) for k in WATCH_ENV) or len(procs) != 1:
        return None
    pid, start = procs[0]
    names = env_names(pid)
    if names is None or names.issuperset(WATCH_ENV):
        return None
    if on_hold(ctx.root):
        return "envbusy", "收集器缺少 onchain watch 環境變數；維護保留中，不更換"
    for _ in range(5):              # 兩次 sleep 之間會短暫執行 date，多看幾次
        if is_idle(pid):
            break
        time.sleep(0.2)
    else:
        return "envbusy", "收集器缺少 onchain watch 環境變數，但正在忙碌，等下次 selfheal 更換"
    # 先暫停再確認一次，避免判斷後、終止前剛好開始新一輪
    send_signal(pid, start, signal.SIGSTOP)
    try:
        end = time.monotonic() + 1
        while (proc_stat(pid) or "Z")[0] not in "TZ" and time.monotonic() < end:
            time.sleep(0.02)
        if not is_idle(pid):
            return "envbusy", "收集器缺少 onchain watch 環境變數，但剛開始忙碌，等下次 selfheal 更換"
        left = kill_collectors(ctx.root, procs, ctx.t["term_wait"])
    finally:
        send_signal(pid, start, signal.SIGCONT)
    problem = "無法終止舊行程 %s" % left if left else run_ensure(ctx) and run_ensure(ctx)    # 啟動失敗時再試一次
    now = find_collectors(ctx.root)
    if problem or not now:
        text = "更換缺少 onchain watch 環境變數的收集器失敗：%s" % (problem or "找不到新收集器")
        ctx.log("錯誤：" + text)
        return "failed", text
    if not (env_names(now[0][0]) or set()).issuperset(WATCH_ENV):
        return "envbusy", "更換時收集器已由其他程序啟動，仍缺少 onchain watch 環境變數，等下次 selfheal"
    text = "已更換閒置的收集器 pid %d -> %d，補回 onchain watch 環境變數" % (pid, now[0][0])
    ctx.log(text)
    return "replaced", text


def wait_new_data(ctx, before, since):
    """等到新資料、收集器結束或逾時。回傳 (結果碼, 結果文字)。"""
    end = time.monotonic() + ctx.t["wait_data"]
    while True:
        last, _ = read_last(ctx.db, time.time(), tries=1)
        if not find_collectors(ctx.root):
            time.sleep(0.3)
            if not find_collectors(ctx.root):
                return "failed", "失敗（收集器啟動後又結束）"
        if is_new_data(last, before, since):
            return "restarted", "成功恢復寫入（最新資料 %s）" % fmt(last)
        if time.monotonic() >= end:
            return "nodata", "行程已啟動但尚未寫入資料"
        time.sleep(min(2, max(0.2, ctx.t["wait_data"] / 10)))


def do_check(ctx, simulate=None):
    """執行一次檢查，回傳 (結果碼, 說明)。結果碼：ok replaced envbusy hold grace waiting restarted nodata failed。"""
    ctx.ensure_dirs()
    with flocked(os.path.join(ctx.state_dir, "collector_watchdog_check.lock"), 180):
        ctx.rotate_log()
        code, text = _check_locked(ctx, simulate)
        ctx.try_update(last_check={"at": time.time(), "at_text": time.strftime("%Y-%m-%d %H:%M:%S"),
                               "source": ctx.source, "result": code, "text": text})
        return code, text


def _check_locked(ctx, simulate):
    now, st = time.time(), ctx.load()
    last, err = (simulate, None) if simulate is not None else read_last(ctx.db, now)
    procs = find_collectors(ctx.root)
    if not procs:
        time.sleep(0.5)      # 排除單次掃描漏看
        procs = find_collectors(ctx.root)
    prev = (st.get("last_check") or {}).get("result")
    ev = st.get("event")
    if not (isinstance(ev, dict) and "reason" in ev and isinstance(ev.get("detected"), (int, float))):
        ev = None
    action, reason = decide(ctx, now, last, err, procs, st)
    if len(procs) > 1:
        ctx.log("注意：同一目錄有 %d 個收集器行程 %s" % (len(procs), [p for p, _ in procs]))

    # 事件之後已有新資料，代表該次停擺已結束（之後若又停擺，另計新事件）
    if ev and (action == "ok" or is_new_data(last, ev.get("last_ts"), ev.get("restart_at") or ev["detected"])):
        done = True
        if ev.get("alert_pending"):
            done = raise_alert(ctx, ev, "成功恢復寫入（最新資料 %s）" % fmt(last), now)
        if done or action != "ok":
            ctx.log("停擺事件結束：最後寫入 %s" % fmt(last))
            ctx.try_update(event=None)
            ev = None
        else:
            ctx.try_update(event=ev)
    if action == "ok":
        if ev:
            return "failed", "收集器已恢復，但停擺告警尚未寫入，下次重試"
        return restore_env(ctx, procs) or ("ok", reason)
    if action == "hold":
        if not procs or prev != "hold":
            ctx.log("維護保留中，不重啟：%s" % reason)
        return "hold", "維護保留中，不重啟：%s" % reason
    if action == "grace":
        ctx.log("box 剛從暫停恢復，寬限至 %s，不終止：%s" % (fmt(st["grace_until"]), reason))
        return "grace", reason

    first = ev is None
    if first:
        ev = {"reason": reason, "last_ts": last, "detected": now, "restart_at": None, "last_alert": None, "attempts": 0}
    ev["alert_pending"] = first or bool(ev.get("alert_pending"))

    if action == "wait":
        age = proc_age(procs[0][1])
        if first:
            # 停擺後由看門狗以外的程序（例如 boot-check）先拉起：不動它，但仍要留下告警
            ev["restart_at"] = now - age
            ev["reason"] = "資料已中斷，收集器約於 %s 由其他程序重新啟動" % fmt(now - age)
            if last is None:
                ev["reason"] += "（%s）" % (err or "沒有資料")
            ctx.try_update(event=ev)
            code, result = wait_new_data(ctx, last, ev["restart_at"])
        elif age < ctx.t["fail_after"]:
            code, result = "waiting", "行程已啟動但尚未寫入資料"
        else:
            code, result = "failed", "失敗（重啟後 %d 分鐘仍未寫入新資料）" % (age // 60)
    else:
        # 先存事件再動手：即使看門狗中途被終止，下次檢查仍會補告警
        ev.update(restart_at=now, attempts=ev.get("attempts", 0) + 1)
        ctx.try_update(event=ev)
        ctx.log("%s；第 %d 次重啟" % (reason, ev["attempts"]))
        problem = None
        if action == "restart":
            try:
                left = kill_collectors(ctx.root, procs, ctx.t["term_wait"])
                problem = "無法終止舊行程 %s" % left if left else None
            except Exception as e:
                problem = "終止舊行程時發生錯誤：%s" % e
        kill_failed = problem is not None
        if not kill_failed:
            problem = run_ensure(ctx)
        if kill_failed or (problem and not find_collectors(ctx.root)):
            code, result = "failed", "失敗（%s）" % problem
        else:
            if problem:
                ctx.log("注意：%s，但收集器行程存在" % problem)
            code, result = wait_new_data(ctx, last, now)

    due = ev.get("last_alert") is None or not 0 <= now - ev["last_alert"] < ctx.t["realert"]
    sent = True
    if ev["alert_pending"] or due:
        if not first:
            ev["reason"], ev["detected"] = (reason if action != "wait" else ev["reason"]), now
        sent = raise_alert(ctx, ev, result, now)
    else:
        ctx.log("停擺未解除（距上次告警未滿間隔，不重複告警）：%s；結果：%s" % (reason, result))
    if code == "restarted" and sent:
        ctx.log("停擺事件結束：資料已恢復寫入")
        ctx.try_update(event=None)
    else:
        ctx.try_update(event=ev)
    return (code if sent else "failed"), "%s；%s%s" % (reason, result, "" if sent else "；告警寫入失敗")


# ---------- daemon ----------
def heartbeat_of(ctx, pid, start):
    """daemon 的有效心跳時間；尚未寫心跳時以啟動時間代替。"""
    st = ctx.load()
    hb = st.get("heartbeat")
    began = time.time() - proc_age(start)
    return hb if st.get("pid") == pid and isinstance(hb, (int, float)) else began


def heartbeat_ok(ctx, limit):
    """檢查 daemon 心跳；過期或時間異常時先等一下，box 剛恢復時健康的 daemon 會很快更新。
    回傳 (daemon 清單, 是否正常)。"""
    end = time.monotonic() + ctx.t["hb_wait"]
    while True:
        ds = find_daemons(ctx.root)
        if not ds:
            return ds, False
        if any(-300 <= time.time() - heartbeat_of(ctx, p, s) <= limit for p, s in ds):
            return ds, True
        if time.monotonic() >= end:
            return ds, False
        time.sleep(0.5)


def cmd_daemon(ctx, detach=False):
    if detach:
        # install 可能由收集器（mech_jobs tick）呼叫；fork 後立刻脫離，daemon 不會留在收集器的行程樹內
        if os.fork():
            os._exit(0)
        os.setsid()
    ctx.ensure_dirs()
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    fd = os.open(ctx.lock_path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("看門狗已在執行，本次不重複啟動")
        return 0
    os.chdir(ctx.root)     # 取得鎖後才切到根目錄；boot-check 與 install 以此辨識
    t = ctx.t
    ctx.log("看門狗啟動 pid=%d" % os.getpid())
    next_check, last_err = 0.0, None
    beat = {"pid": os.getpid(), "started_at": time.time()}
    hb_failed = False
    while True:
        now = time.time()
        try:
            ctx.update(heartbeat=now, heartbeat_text=time.strftime("%Y-%m-%d %H:%M:%S"), **beat)
            hb_failed = False
        except Exception as e:           # 心跳寫不進去仍要繼續檢查
            if not hb_failed:
                ctx.log("錯誤：心跳寫入失敗，看門狗繼續執行：%s" % e)
            hb_failed = True
        try:
            if now >= next_check or next_check - now > t["interval"]:
                next_check = now + t["interval"]
                code, _ = do_check(ctx)
                if code == "grace":
                    next_check = now + t["grace_recheck"]
            last_err = None
        except Exception as e:
            if repr(e) != last_err:      # 同一錯誤不每 25 秒重複記
                last_err = repr(e)
                ctx.log("錯誤：檢查例外，看門狗繼續執行：%s" % traceback.format_exc().strip().replace("\n", " | "))
        before = time.time()
        time.sleep(t["poll"])
        # 單次檢查正常最多約 6 分鐘；明顯超過也視為檢查途中被暫停
        if time.time() - before - t["poll"] > t["jump"] or before - now > max(600, 2 * t["jump"]):
            ctx.log("偵測到 box 曾暫停約 %d 分鐘，立即複查" % ((time.time() - now) // 60))
            beat["grace_until"] = time.time() + t["grace"]
            next_check = 0.0


def tun_args(t):
    out = []
    for k, (d, _) in TUNABLES.items():
        if t[k] != d:
            out += ["--test-" + k.replace("_", "-"), str(t[k])]
    return out


def cmd_install(ctx):
    ctx.ensure_dirs()
    with flocked(os.path.join(ctx.state_dir, "collector_watchdog_install.lock"), 120):
        ds, ok = heartbeat_ok(ctx, ctx.t["hb_stale"])
        if ok:
            print("INSTALL already 看門狗已在執行 pid=%d" % ds[0][0])
            return 0
        word, note = "started", "看門狗已啟動"
        if ds:
            left = kill_verified(dict(ds), 5)
            ctx.log("看門狗心跳過期，已終止舊行程 %s" % [p for p, _ in ds])
            if left:
                ctx.log("錯誤：卡住的看門狗無法終止 %s" % left)
                print("INSTALL failed 卡住的看門狗無法終止 %s" % left)
                return 3
            word, note = "replaced", "看門狗心跳過期，已重啟"
        with open(ctx.log_path, "a", encoding="utf-8") as err:
            subprocess.run([SYS_PY, "-I", SCRIPT, "daemon", "--detach", "--root", ctx.root] + tun_args(ctx.t), cwd="/",
                           env=clean_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err, timeout=30)
        end = time.monotonic() + 15
        while time.monotonic() < end:
            ds = find_daemons(ctx.root)
            if ds and ctx.load().get("pid") == ds[0][0]:
                print("INSTALL %s %s pid=%d" % (word, note, ds[0][0]))
                return 0
            time.sleep(0.2)
    ctx.log("錯誤：看門狗啟動後未確認到心跳")
    print("INSTALL failed 看門狗啟動後未確認到心跳，見 %s" % ctx.log_path)
    return 3


def cmd_status(ctx):
    ds, st = find_daemons(ctx.root), ctx.load()
    lc = st.get("last_check") or {}
    ok = False
    if ds:
        age = time.time() - heartbeat_of(ctx, *ds[0])
        ok = age <= ctx.t["hb_stale"]
        print("看門狗執行中 pid=%d，心跳 %d 秒前%s" % (ds[0][0], age, "" if ok else "（過期，可能卡住）"))
    else:
        print("看門狗沒有在執行，最後心跳 %s" % (st.get("heartbeat_text") or "無"))
    print("最近檢查 %s：%s %s" % (lc.get("at_text", "無"), lc.get("result", ""), lc.get("text", "")))
    procs = find_collectors(ctx.root)
    print("收集器 %s" % ("執行中 pid=%s" % ",".join(str(p) for p, _ in procs) if procs else "沒有在執行"))
    if st.get("event"):
        print("停擺事件未解除，偵測時間 %s" % fmt(st["event"].get("detected")))
    if on_hold(ctx.root):
        print("維護保留中")
    return 0 if ok else 1


def cmd_check(ctx, dry, simulate):
    if dry:
        now = time.time()
        last, err = (simulate, None) if simulate is not None else read_last(ctx.db, now, dry=True)
        procs = find_collectors(ctx.root)
        action, reason = decide(ctx, now, last, err, procs, ctx.load())
        print("CHECK dry-run 動作=%s（%s）" % (action, ACTION_TEXT[action]))
        print("原因：%s；最後寫入 %s%s；收集器 pid=%s" % (
            reason, fmt(last), "（模擬）" if simulate is not None else "", ",".join(str(p) for p, _ in procs) or "無"))
        return 0
    # box 剛恢復時先讓 daemon 更新心跳並設定寬限，避免誤殺正在恢復的收集器
    heartbeat_ok(ctx, ctx.t["jump"])
    code, text = do_check(ctx, simulate)
    print("CHECK %s %s" % (code, text))
    return {"ok": 0, "replaced": 0, "envbusy": 0, "hold": 0, "grace": 0, "restarted": 0, "waiting": 1, "nodata": 1}.get(code, 3)


def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["daemon", "install", "check", "status"])
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(SCRIPT)), help="根目錄（預設依腳本位置推導）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--simulate-last-write", type=float, metavar="EPOCH")
    ap.add_argument("--source", default="manual", help="記在日誌的呼叫來源；check 用 selfheal 時會把呼叫者環境轉交給收集器")
    for k, (d, h) in TUNABLES.items():
        ap.add_argument("--test-" + k.replace("_", "-"), dest="t_" + k, type=float, default=d, help="僅限測試：%s（秒）" % h)
    ap.add_argument("--detach", action="store_true", help="daemon 脫離父行程（install 使用）")
    a = ap.parse_args()
    caller_env = None
    if a.cmd == "check" and a.source == "selfheal" and not a.dry_run:
        caller_env = take_caller_env()
    else:
        reexec_clean()
    root = os.path.realpath(a.root)
    if not os.path.isdir(root) or root == "/":
        ap.error("根目錄不存在或不合法：%s" % root)
    t = {k: getattr(a, "t_" + k) for k in TUNABLES}
    formal = root == os.path.realpath(FORMAL_ROOT)
    if formal and any(t[k] != d for k, (d, _) in TUNABLES.items()):
        ap.error("正式目錄不接受 --test-* 參數")
    if (a.dry_run or a.simulate_last_write is not None) and a.cmd != "check":
        ap.error("--dry-run 與 --simulate-last-write 只能搭配 check")
    if a.simulate_last_write is not None and formal and not a.dry_run:
        ap.error("正式目錄的 --simulate-last-write 只能搭配 --dry-run")
    os.chdir("/")          # 只有 daemon 的 cwd 是根目錄，避免 boot-check 把 check／install 當成重複的 daemon
    ctx = Ctx(root, t, "daemon" if a.cmd == "daemon" else a.source)
    ctx.caller_env = caller_env
    if a.cmd == "daemon":
        return cmd_daemon(ctx, a.detach)
    if a.cmd == "install":
        return cmd_install(ctx)
    if a.cmd == "status":
        return cmd_status(ctx)
    return cmd_check(ctx, a.dry_run, a.simulate_last_write)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print("看門狗錯誤：%s：%s" % (type(e).__name__, e), file=sys.stderr)
        sys.exit(3)
