#!/usr/bin/env python3
"""鏈上 watch 監控：條件進出或資料過期時通知 Manager。不推播 LINE。
金鑰只從程序環境變數讀取；沒有金鑰時保留待送事件，由有金鑰的環境補送。
用法：watch_notify.py [--dry-run] [--local] [--state-dir DIR]
"""
import argparse, contextlib, copy, datetime as dt, fcntl, json, math, os, sys, tempfile, time
import urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN_ROOT = "/workspace/btc-sentiment"
IS_MAIN = os.path.abspath(HERE) == os.path.join(MAIN_ROOT, "onchain")
ROOT = MAIN_ROOT if IS_MAIN else os.path.dirname(HERE)
SECRET_ENV = "ROUTINE_WEBHOOK_SECRET_95C626E320C9"
WEBHOOK = "https://api2.cursor.sh/automations/webhook/95c626e3-20c9-5a11-a405-d208cd0f5ba8"
MEDIA_URL = "https://api.github.com/repos/daniel414/macro-outlook-media/contents/btc/onchain_latest.json?ref=main"
CONDITIONS = ("aviv_extreme_cheap", "risk_below_0_1")
TZ = dt.timezone(dt.timedelta(hours=8))
STALE_DAYS = 3


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def now_tw():
    return dt.datetime.now(TZ)


class HTTPFailure(Exception):
    def __init__(self, status):
        self.status = status
        super().__init__(f"HTTP {status}")


def error_text(e):
    # 不記錄例外原文或回應內容，避免敏感資料進入紀錄。
    if isinstance(e, HTTPFailure):
        return f"HTTP {e.status}"
    if isinstance(e, urllib.error.HTTPError):
        return f"HTTP {e.code}"
    return type(e).__name__


def request(url, headers, data=None, timeout=20):
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    opener = urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as r:
            status = r.status
            body = r.read() if data is None else b""
    except urllib.error.HTTPError as e:
        code = e.code
        e.close()
        raise HTTPFailure(code) from None
    if not 200 <= status < 300:
        raise HTTPFailure(status)
    return status, body


def fetch_remote():
    token = os.environ.get("MEDIA_REPO_TOKEN")
    if not token:
        raise RuntimeError("missing media token")
    _, body = request(MEDIA_URL, {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github.raw+json",
        "User-Agent": "onchain-watch",
        "Cache-Control": "no-cache",
    })
    return json.loads(body.decode("utf-8"))


def send(body, secret):
    data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
    status, _ = request(WEBHOOK, {
        "Authorization": "Bearer " + secret,
        "Content-Type": "application/json",
        "User-Agent": "onchain-watch",
    }, data=data)
    if not 200 <= status < 300:
        raise HTTPFailure(status)
    return status


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def atomic_write(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".watch-", suffix=".tmp", dir=os.path.dirname(os.path.abspath(path)))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1, allow_nan=False)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def validate(w):
    if not isinstance(w, dict):
        raise ValueError("missing watch")
    d = w["data_date"]
    if not isinstance(d, str) or dt.date.fromisoformat(d).isoformat() != d:
        raise ValueError("invalid data_date")
    for c in CONDITIONS:
        if type(w[c]) not in (int, bool) or w[c] not in (0, 1):
            raise ValueError("invalid condition")
    for k in ("risk", "aviv", "btc_close"):
        if type(w[k]) not in (int, float) or not math.isfinite(w[k]):
            raise ValueError("invalid number")
    if not isinstance(w["aviv_zone"], str):
        raise ValueError("invalid zone")
    out = {k: w[k] for k in ("data_date", "risk", "aviv", "aviv_zone", *CONDITIONS, "btc_close")}
    for c in CONDITIONS:
        out[c] = int(out[c])
    return out


def document(d):
    if not isinstance(d, dict):
        raise ValueError("invalid document")
    return {"watch": validate(d.get("watch")), "date": str(d.get("date") or "")}


def payload(w, event, condition=None):
    return {
        "event": event,
        "condition": condition,
        "both": bool(w["aviv_extreme_cheap"] == 1 and w["risk_below_0_1"] == 1),
        "risk": w["risk"],
        "aviv": w["aviv"],
        "aviv_zone": w["aviv_zone"],
        "data_date": w["data_date"],
        "btc_close": w["btc_close"],
    }


class Monitor:
    def __init__(self, state_dir=None, log_path=None):
        self.dir = state_dir or os.path.join(ROOT, "state")
        self.state_path = os.path.join(self.dir, "onchain_watch_state.json")
        self.pending_path = os.path.join(self.dir, "onchain_watch_pending.json")
        self.published_path = os.path.join(self.dir, "onchain_watch_published.json")
        if log_path:
            self.log_path = log_path
        elif state_dir:
            self.log_path = os.path.join(self.dir, "onchain_watch.log")
        else:
            self.log_path = os.path.join(ROOT, "logs", "onchain_watch.log")
        self.dry = False

    def log(self, msg):
        line = f"[{now_tw():%Y-%m-%d %H:%M:%S}] {msg}"
        for name in (SECRET_ENV, "MEDIA_REPO_TOKEN", "GH_CHARTS_TOKEN"):
            value = os.environ.get(name)
            if value:
                line = line.replace(value, "[已遮蔽]")
        print(line, file=sys.stderr)
        if not self.dry:
            try:
                os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass

    @contextlib.contextmanager
    def locked(self, dry=False):
        if dry:
            yield
            return
        os.makedirs(self.dir, exist_ok=True)
        with open(os.path.join(self.dir, ".onchain_watch.lock"), "a") as f:
            deadline = time.monotonic() + 60
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("watch lock")
                    time.sleep(0.2)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def candidates(self):
        paths = [self.published_path]
        if os.path.abspath(self.dir) == os.path.join(MAIN_ROOT, "state"):
            paths += [
                "/workspace/.insights-publish/macro-outlook-media/btc/onchain_latest.json",
                os.path.join(MAIN_ROOT, "out/repo_state/onchain_latest.json"),
            ]
        result = []
        for p in paths:
            try:
                result.append(document(read_json(p)))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return result

    @staticmethod
    def order(d):
        return (d["watch"]["data_date"], d.get("date") or "")

    def load(self, published=None, local=False):
        if published is not None:
            return document(published)
        locals_ = self.candidates()
        best = max(locals_, key=self.order) if locals_ else None
        if local and best is not None:
            return best
        try:
            remote = document(fetch_remote())
        except Exception as e:
            self.log(f"讀取遠端 watch 失敗：{error_text(e)}；改用本機副本")
            remote = None
        choices = [d for d in (remote, best) if d is not None]
        if choices:
            return max(choices, key=self.order)
        raise RuntimeError("no watch data")

    def check(self, published=None, local=False, dry=False, now=None):
        self.dry = dry
        now = now or now_tw()
        with self.locked(dry):
            state = read_json(self.state_path) if os.path.exists(self.state_path) else None
            pending = read_json(self.pending_path) if os.path.exists(self.pending_path) else None

            if state is not None:
                for c in CONDITIONS:
                    if state[c] not in (0, 1):
                        raise ValueError("invalid state")
                dt.date.fromisoformat(state["data_date"])

            queue = []
            if pending is not None:
                queue = list(pending.get("events", []))
            # state 內的尚未確認事件用於補回兩個檔案之間寫入中斷的情況。
            if state is not None:
                known = {e["id"] for e in queue}
                for e in state.get("outbox", []):
                    if e["id"] not in known:
                        queue.append(e)
                delivered = state.get("last_delivered_id", 0)
                queue = [e for e in queue if e["id"] > delivered]
                queue.sort(key=lambda e: e["id"])

            if state is None and pending is not None and pending.get("events"):
                raise ValueError("pending exists without state")

            doc = None
            read_failed = False
            try:
                doc = self.load(published=published, local=local)
            except Exception as e:
                read_failed = True
                self.log(f"無法讀取 watch：{error_text(e)}；保留原狀態與待送事件")

            def persist():
                if not dry:
                    state["outbox"] = copy.deepcopy(queue)
                    atomic_write(self.state_path, state)
                    # 重新讀取，確保待送檔與實際內容同步。
                    previous = read_json(self.pending_path) if os.path.exists(self.pending_path) else None
                    if previous is None or previous.get("events") != queue:
                        atomic_write(self.pending_path, {
                            "updated_at": now.isoformat(timespec="seconds"),
                            "events": copy.deepcopy(queue),
                        })

            if state is None:
                if doc is None:
                    return 1
                w = doc["watch"]
                state = {
                    "data_date": w["data_date"],
                    **{c: w[c] for c in CONDITIONS},
                    "stale_notified_date": None,
                    "observed": copy.deepcopy(doc),
                    "stale_detected_date": None,
                    "next_id": 1,
                    "last_delivered_id": 0,
                    "outbox": [],
                }
                persist()
                self.log(f"首次執行，建立監控狀態；資料日 {w['data_date']}；不送出")
                return 0

            before = copy.deepcopy(state)
            before_queue = copy.deepcopy(queue)

            def enqueue(w, event, condition=None):
                eid = state["next_id"]
                state["next_id"] += 1
                queue.append({
                    "id": eid,
                    "queued_at": now.isoformat(timespec="seconds"),
                    "body": payload(w, event, condition),
                })

            if doc is not None:
                observed = state["observed"]
                if self.order(doc) < self.order(observed):
                    self.log("讀到的 watch 比上次偵測的舊，忽略此副本")
                    doc = None
                else:
                    w = doc["watch"]
                    old = observed["watch"]
                    if w["data_date"] != old["data_date"]:
                        state["stale_detected_date"] = None
                    for c in CONDITIONS:
                        if w[c] != old[c]:
                            enqueue(w, "enter" if w[c] == 1 else "exit", c)
                    state["observed"] = copy.deepcopy(doc)

            # 即使本次無法讀取資料，已保存的資料仍可用來判斷是否過期。
            current = state["observed"]["watch"]
            lag = (now.astimezone(TZ).date() - dt.date.fromisoformat(current["data_date"])).days
            if lag > STALE_DAYS and state.get("stale_detected_date") != current["data_date"]:
                enqueue(current, "stale", None)
                state["stale_detected_date"] = current["data_date"]

            # 沒有待送事件時，仍更新已確認的資料日期，讓新日期重新計算過期。
            if not queue:
                state["data_date"] = current["data_date"]
                if state.get("stale_notified_date") != current["data_date"]:
                    state["stale_notified_date"] = None

            if state != before or queue != before_queue:
                persist()

            failed = False
            if queue and not dry:
                persist()
                secret = os.environ.get(SECRET_ENV)
                if not secret:
                    self.log(f"未送出：環境沒有金鑰；保留 {len(queue)} 則待送事件")
                else:
                    while queue:
                        e = queue[0]
                        b = e["body"]
                        # 已恢復更新的資料，不再補送先前尚未送出的過期通知。
                        if b["event"] == "stale" and b["data_date"] != current["data_date"]:
                            queue.pop(0)
                            state["last_delivered_id"] = e["id"]
                            if not queue:
                                state["data_date"] = current["data_date"]
                                state["stale_notified_date"] = None
                            persist()
                            self.log("資料日已更新，取消尚未送出的舊過期通知")
                            continue
                        try:
                            status = send(b, secret)
                        except Exception as ex:
                            failed = True
                            self.log(f"送出失敗：{error_text(ex)}；保留 {len(queue)} 則待送事件，下次重試")
                            break
                        c = b["condition"]
                        if c in CONDITIONS:
                            state[c] = 1 if b["event"] == "enter" else 0
                        if b["event"] == "stale":
                            state["stale_notified_date"] = b["data_date"]
                        else:
                            if state.get("stale_notified_date") != b["data_date"]:
                                state["stale_notified_date"] = None
                        state["data_date"] = b["data_date"]
                        state["last_delivered_id"] = e["id"]
                        queue.pop(0)
                        if not queue:
                            state["data_date"] = current["data_date"]
                            if state.get("stale_notified_date") != current["data_date"]:
                                state["stale_notified_date"] = None
                        persist()
                        self.log(f"已送出 event={b['event']} condition={c} data_date={b['data_date']} HTTP {status}")
            elif not queue and not dry and not os.path.exists(self.pending_path):
                persist()
            elif not queue and not dry:
                # 同步可能在成功送出後中斷而留下的待送檔。
                existing = read_json(self.pending_path)
                if existing.get("events", []) != queue:
                    persist()

            if dry:
                self.log(f"試跑：待送 {len(queue)} 則；不送出、不寫入狀態")
                for e in queue:
                    print(json.dumps(e["body"], ensure_ascii=False), file=sys.stderr)
            return 1 if failed or read_failed else 0


def after_publish(j, sha=None):
    """發布成功後呼叫。任何監控錯誤都不得讓已成功的發布失敗。"""
    try:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print("onchain watch：GitHub Actions 備援不送通知；由 box 每小時讀取已發布的 watch 偵測", file=sys.stderr)
            return
        m = Monitor()
        doc = {"date": j.get("date"), "watch": validate(j.get("watch"))}
        if sha:
            doc["sha"] = sha
        atomic_write(m.published_path, doc)
        m.check(published=doc)
    except Exception as e:
        print(f"onchain watch：發布後檢查失敗：{error_text(e)}", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--local", action="store_true", help="優先讀本機最新副本")
    ap.add_argument("--state-dir")
    a = ap.parse_args()
    m = Monitor(a.state_dir)
    m.dry = a.dry_run
    try:
        return m.check(local=a.local, dry=a.dry_run)
    except Exception as e:
        m.log(f"監控檢查失敗：{error_text(e)}；保留狀態，下次重試")
        return 1


if __name__ == "__main__":
    sys.exit(main())
