import configparser, csv, html, json, os, re, subprocess, sys, threading, time, webbrowser
import tkinter as tk
from tkinter import ttk, messagebox, font as tkfont
from urllib import request, parse
from html.parser import HTMLParser
from email.utils import parsedate_to_datetime
import websocket  # websocket-client

BASE = "https://api.kiwoom.com"
WS = "wss://api.kiwoom.com:10000/api/dostk/websocket"
DIR = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
cfg = configparser.ConfigParser(interpolation=None)

def http(url, headers, body=None):
    data = json.dumps(body).encode() if body is not None else None
    with request.urlopen(request.Request(url, data, headers), timeout=10) as r:
        return json.load(r)

def token():
    r = http(BASE + "/oauth2/token", {"Content-Type": "application/json;charset=UTF-8"},
             {"grant_type": "client_credentials", "appkey": cfg["kiwoom"]["appkey"].strip(),
              "secretkey": cfg["kiwoom"]["secretkey"].strip()})
    if not r.get("token"):
        raise RuntimeError("키움 로그인 실패: %s" % r.get("return_msg"))
    return r["token"]

def api(tk_, path, api_id, body):
    time.sleep(0.4)  # 호출 제한 방지
    return http(BASE + path, {"Content-Type": "application/json;charset=UTF-8",
                "authorization": "Bearer " + tk_, "api-id": api_id}, body)

def recv(ws, name):
    while True:
        m = json.loads(ws.recv())
        if m.get("trnm") == "PING":
            ws.send(json.dumps(m))
        elif m.get("trnm") == name:
            if str(m.get("return_code", 0)) != "0":
                raise RuntimeError("%s 오류: %s" % (name, m.get("return_msg")))
            return m

def is_today(item):
    """기사 게시일이 오늘인지 (PC 시간 기준)"""
    try:
        d = parsedate_to_datetime(item["pubDate"]).astimezone()
    except Exception:
        return False
    return d.strftime("%Y%m%d") == time.strftime("%Y%m%d")

def day(item):
    try:
        return parsedate_to_datetime(item["pubDate"]).strftime("%m/%d")
    except Exception:
        return "--/--"

def priority(items):
    """특징주 기사를 맨 위로 (나머지는 최신순 유지)"""
    return sorted(items, key=lambda x: "특징주" not in x[0])

KIND = "https://kind.krx.co.kr/corpgeneral/corpList.do?method=download&searchType=13"
COLS = ["종목코드", "회사명", "시장구분", "업종", "주요제품"]

class Table(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.cell = [], None
    def handle_starttag(self, tag, attrs):
        if tag == "tr": self.rows.append([])
        elif tag in ("td", "th"): self.cell = []
    def handle_data(self, data):
        if self.cell is not None: self.cell.append(data)
    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None and self.rows:
            self.rows[-1].append("".join(self.cell).strip())
            self.cell = None

def parse_list(raw):
    """KIND 상장법인목록(.xls, 실제로는 HTML) -> {코드: 행}"""
    t = Table()
    t.feed(raw.decode("cp949", "replace"))
    head = t.rows[0]
    out = {}
    for r in t.rows[1:]:
        if len(r) != len(head): continue
        d = dict(zip(head, r))
        d["종목코드"] = d["종목코드"].zfill(6)
        d["주요제품"] = d["주요제품"] or "-"
        out[d["종목코드"]] = {c: d[c] for c in COLS}
    if len(out) < 2000:  # 잘못 받은 파일로 덮어쓰지 않기
        raise ValueError("목록이 비정상입니다 (%d건)" % len(out))
    return out

def products():
    """하루 한 번 KIND에서 갱신하고 달라진 내용을 기록"""
    path = os.path.join(DIR, "products.csv")
    old, fresh = {}, False
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig", newline="") as f:
            old = {r["종목코드"]: r for r in csv.DictReader(f)}
        fresh = time.strftime("%Y%m%d", time.localtime(os.path.getmtime(path))) == time.strftime("%Y%m%d")
    new, note = old, ""
    if not fresh:
        try:
            req = request.Request(KIND, headers={"User-Agent": "Mozilla/5.0"})
            with request.urlopen(req, timeout=30) as r:
                new = parse_list(r.read())
            changes = []
            if old:
                for code, d in new.items():
                    if code not in old:
                        changes.append(("신규", code, d["회사명"], "", d["주요제품"]))
                    elif old[code]["주요제품"] != d["주요제품"]:
                        changes.append(("제품변경", code, d["회사명"], old[code]["주요제품"], d["주요제품"]))
                changes += [("목록제외", c, d["회사명"], d["주요제품"], "") for c, d in old.items() if c not in new]
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, COLS)
                w.writeheader()
                w.writerows(new.values())
            if changes:
                log = os.path.join(DIR, "변경내역.csv")
                first = not os.path.exists(log)
                with open(log, "a", encoding="utf-8-sig" if first else "utf-8", newline="") as f:
                    w = csv.writer(f)
                    if first: w.writerow(["날짜", "구분", "종목코드", "회사명", "이전", "현재"])
                    w.writerows((time.strftime("%Y-%m-%d"),) + c for c in changes)
                note = "목록 변경 %d건" % len(changes)
        except Exception as e:
            note = "목록 갱신 실패(기존 목록 사용): %s" % e
    return {c: d["주요제품"] for c, d in new.items()}, note

KEYWORDS = """스페이스X 우주항공 위성 방산 조선 원전 SMR 전력설비 전선 신재생에너지 태양광 풍력 수소
2차전지 전고체 폐배터리 리튬 전기차 자율주행 로봇 휴머노이드 AI 인공지능 데이터센터 액침냉각 반도체 HBM
유리기판 PCB FPCB CXL 온디바이스 뉴로모픽 양자 6G 통신장비 광통신 사이버보안 클라우드 SI 스마트팩토리
메타버스 게임 웹툰 엔터 드라마 화장품 미용기기 의료기기 바이오 제약 비만치료제 치매 줄기세포 오가노이드
임상 진단키트 마스크 창투사 STO 토큰증권 스테이블코인 가상화폐 핀테크 지주사 밸류업 건설 재건 네옴
철강 구리 희토류 비료 사료 식품 여행 카지노 면세점 항공 해운 LNG 석유 가스 남북경협 대선 총선 세종시
야놀자 두나무 폴더블 애플 삼성전자 LG전자 현대차 테슬라 엔비디아 카메라모듈 OLED 자동차부품""".split()

def blog(name):
    """블로그에서 '종목명 테마' 검색"""
    url = "https://naverapihub.apigw.ntruss.com/search/v1/blog?" + parse.urlencode(
        {"query": name + " 테마", "display": 50, "sort": "sim"})
    r = http(url, {"X-NCP-APIGW-API-KEY-ID": cfg["naver"]["id"].strip(),
                   "X-NCP-APIGW-API-KEY": cfg["naver"]["secret"].strip()})
    clean = lambda x: html.unescape(re.sub("<.*?>", "", x))
    out = []
    for i in r.get("items", []):
        title, desc = clean(i["title"]), clean(i.get("description", ""))
        if name in title + desc:
            out.append((title, desc, i["link"]))
    return out

def classify(name, posts):
    """키워드가 나온 글 수로 상위 4개 (2건 이상)"""
    count = {}
    for title, desc, _ in posts:
        text = (title + " " + desc).replace(name, " ")
        for k in KEYWORDS:
            pat = re.escape(k)
            if k.isascii():
                pat = "(?<![A-Za-z])" + pat + "(?![A-Za-z])"
            if re.search(pat, text):
                count[k] = count.get(k, 0) + 1
    top = sorted(count.items(), key=lambda x: -x[1])[:4]
    return ["%s(%d)" % (k, n) for k, n in top if n >= 2]

def news(name):
    url = "https://naverapihub.apigw.ntruss.com/search/v1/news?" + parse.urlencode(
        {"query": name, "display": 30, "sort": "date"})
    r = http(url, {"X-NCP-APIGW-API-KEY-ID": cfg["naver"]["id"].strip(),
                   "X-NCP-APIGW-API-KEY": cfg["naver"]["secret"].strip()})
    clean = lambda s: html.unescape(re.sub("<.*?>", "", s))
    return [(day(i) + " " + clean(i["title"]), i.get("originallink") or i["link"]) for i in r.get("items", [])
            if name in clean(i["title"]) and is_today(i)]

def apply_event(order, m):
    """실시간 편입(I)은 맨 위로, 이탈(D)은 제거. 새 편입 코드를 돌려줌"""
    added = []
    for d in m.get("data") or []:
        v = d.get("values") or {}
        code, flag = v.get("9001", "").lstrip("A"), v.get("843")
        if not code or flag not in ("I", "D"):
            continue
        had = next((x for x in order if x[0] == code), None)
        if had:
            order.remove(had)
        if flag == "I":
            t = v.get("20") or time.strftime("%H%M%S")
            order.insert(0, (code, "%s:%s:%s" % (t[:2], t[2:4], t[4:6])))
            if not had:
                added.append(code)
    return added

def speak(text):
    """윈도우 음성으로 읽기, 실패하면 경고음"""
    try:
        cmd = ("Add-Type -AssemblyName System.Speech; "
               "(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('%s')" % text)
        subprocess.run(["powershell", "-NoProfile", "-Command", cmd], check=True, timeout=15,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        try:
            import winsound
            winsound.MessageBeep()
        except Exception:
            pass

def news_interval(at, age):
    """검색 후 5분은 15초, 이후 10분 (시작 때 이미 있던 종목은 10분)"""
    return 15 if at != "-" and age < 300 else 600

def sort_rows(rows, col, desc):
    """col: values의 순번. 값이 없는 행은 항상 아래"""
    def key(r):
        v = r[1][col]
        if col in (2, 3):
            try:
                return float(v.replace(",", "").rstrip("%억"))
            except ValueError:
                return None
        return None if v in ("-", "뉴스 조회 중") else v
    have = [r for r in rows if key(r) is not None]
    return sorted(have, key=key, reverse=desc) + [r for r in rows if key(r) is None]

def send_to_hts(code):
    """영웅문 [0101] 현재가 화면에 종목코드를 입력. 실패 사유를 돌려주고 성공이면 빈 문자열"""
    if os.name != "nt":
        return "윈도우에서만 연동됩니다"
    import ctypes
    from ctypes import wintypes as W
    u = ctypes.WinDLL("user32", use_last_error=True)
    proc = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    u.FindWindowW.restype = W.HWND
    u.EnumChildWindows.argtypes = [W.HWND, proc, W.LPARAM]
    u.GetClassNameW.argtypes = u.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
    u.SendMessageTimeoutW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPCWSTR, W.UINT, W.UINT, ctypes.c_void_p]
    u.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]

    def children(parent):
        found = []
        def cb(h, _):
            found.append(h)
            return True
        u.EnumChildWindows(parent, proc(cb), 0)
        return found

    def text(func, h):
        buf = ctypes.create_unicode_buffer(256)
        func(h, buf, 256)
        return buf.value

    main = u.FindWindowW("_NKHeroMainClass", None)
    if not main:
        return "영웅문을 찾지 못했습니다"
    screen = next((h for h in children(main) if text(u.GetWindowTextW, h).startswith("[0101]")), None)
    if not screen:
        return "영웅문에 [0101] 현재가 화면을 열어 주세요"
    edit = next((h for h in children(screen) if text(u.GetClassNameW, h) == "Edit"), None)
    if not edit:
        return "종목코드 입력칸을 찾지 못했습니다"
    if not u.SendMessageTimeoutW(edit, 0x000C, 0, code, 2, 1000, None):  # WM_SETTEXT
        return "입력이 차단됐습니다. 프로그램을 관리자 권한으로 실행해 보세요"
    if not (u.PostMessageW(edit, 0x0100, 0x0D, 0) and u.PostMessageW(edit, 0x0101, 0x0D, 0)):  # Enter
        return "입력이 차단됐습니다. 프로그램을 관리자 권한으로 실행해 보세요"
    return ""

class App:
    def __init__(self, root):
        self.root, self.rows, self.links = root, {}, []
        self.order, self.lock = [], threading.Lock()
        self.pending, self.alerted, self.popup = set(), {}, None
        self.news, self.names, self.seen = {}, {}, {}
        self.data, self.sort, self.size = [], None, 10
        self.hts = ""
        root.title("급등주 브리핑 (실시간)"); root.geometry("1200x650")
        bar = ttk.Frame(root); bar.pack(pady=4)
        self.btn = ttk.Button(bar, text="실시간 시작", command=self.start); self.btn.pack(side="left", padx=4)
        ttk.Button(bar, text="글자 -", command=lambda: self.zoom(-1)).pack(side="left")
        ttk.Button(bar, text="글자 +", command=lambda: self.zoom(1)).pack(side="left")
        self.tree = ttk.Treeview(root, columns=("s", "n", "r", "a", "w", "t"), show="headings")
        for c, t, w in (("s", "편입", 70), ("n", "종목", 130), ("r", "등락률", 70), ("a", "거래대금", 90),
                        ("w", "상승 이유(뉴스 제목)", 420), ("t", "주요제품", 380)):
            i = ("s", "n", "r", "a", "w", "t").index(c)
            self.tree.heading(c, text=t, command=lambda i=i: self.order_by(i)); self.tree.column(c, width=w)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.pick)
        self.tree.bind("<ButtonRelease-1>", self.link)
        self.list = tk.Listbox(root, height=10); self.list.pack(fill="x")
        self.list.bind("<Double-Button-1>", self.open)
        self.status = ttk.Label(root, text="실시간 시작을 눌러 주세요"); self.status.pack(anchor="w")
        self.titles = [self.tree.heading(c, "text") for c in self.tree["columns"]]
        self.zoom(0)

    def zoom(self, step):
        self.size = min(24, max(8, self.size + step))
        f = tkfont.Font(family="맑은 고딕", size=self.size)
        self.fonts = f
        style = ttk.Style()
        style.configure("Treeview", font=f, rowheight=f.metrics("linespace") + 4)
        style.configure("Treeview.Heading", font=f)
        self.list.config(font=f, height=8)
        self.status.config(font=f)

    def order_by(self, col):
        """제목 클릭: 내림차순/오름차순 전환 (글자 칸은 처음에 가나다순)"""
        if self.sort and self.sort[0] == col:
            self.sort = (col, not self.sort[1])
        else:
            self.sort = (col, col in (0, 2, 3))
        for i, c in enumerate(self.tree["columns"]):
            mark = (" ▼" if self.sort[1] else " ▲") if i == col else ""
            self.tree.heading(c, text=self.titles[i] + mark)
        self.draw()

    def say(self, text):
        self.root.after(0, lambda: self.status.config(text=text))

    def start(self):
        self.btn.config(state="disabled")
        threading.Thread(target=self.listen, daemon=True).start()
        threading.Thread(target=self.refresh, daemon=True).start()
        threading.Thread(target=self.news_loop, daemon=True).start()

    def listen(self):
        """조건검색 실시간 수신 (끊기면 재접속)"""
        while True:
            try:
                t = token()
                ws = websocket.create_connection(WS, timeout=10)
                def call(msg):
                    ws.send(json.dumps(msg))
                    return recv(ws, msg["trnm"])
                call({"trnm": "LOGIN", "token": t})
                conds = call({"trnm": "CNSRLST"}).get("data") or []
                want = cfg["kiwoom"]["condition"].strip()
                seq = next((c[0] for c in conds if c[1].strip() == want), None)
                if seq is None:
                    raise RuntimeError("조건식 '%s' 없음" % want)
                r = call({"trnm": "CNSRREQ", "seq": seq, "search_type": "1", "stex_tp": "K"})
                codes = [(d.get("jmcode") or d.get("9001") or "").lstrip("A") for d in r.get("data") or []]
                with self.lock:
                    old = dict(self.order)
                    kept = [x for x in self.order if x[0] in codes]
                    self.order = kept + [(c, "-") for c in codes if c and c not in old]
                ws.settimeout(180)
                while True:
                    m = json.loads(ws.recv())
                    if m.get("trnm") == "PING":
                        ws.send(json.dumps(m))
                    elif m.get("trnm") == "REAL":
                        with self.lock:
                            self.pending.update(apply_event(self.order, m))
            except Exception as e:
                self.say("실시간 연결 오류, 10초 후 재접속: %s" % e)
                time.sleep(10)

    def refresh(self):
        """2초마다 시세 갱신"""
        info, prods, note, day_, t, t_at = {}, {}, "", "", "", 0
        while True:
            try:
                with self.lock:
                    order = list(self.order)
                if not order:
                    time.sleep(1); continue
                if day_ != time.strftime("%Y%m%d"):
                    prods, note = products(); day_ = time.strftime("%Y%m%d")
                if time.time() - t_at > 3600:
                    t, t_at = token(), time.time()
                codes = [c for c, _ in order]
                for i in range(0, len(codes), 50):
                    r = api(t, "/api/dostk/stkinfo", "ka10095", {"stk_cd": "|".join(codes[i:i + 50])})
                    if str(r.get("return_code", 0)) != "0":
                        t_at = 0
                        raise RuntimeError(r.get("return_msg"))
                    for x in r.get("atn_stk_infr") or []:
                        info[x["stk_cd"].lstrip("A")[:6]] = x
                with self.lock:
                    self.names.update({c: x["stk_nm"] for c, x in info.items()})
                rows = []
                for code, at in order:
                    x = info.get(code)
                    if not x: continue
                    items = self.news.get(code, (0, None))[1]
                    why = "뉴스 조회 중" if items is None else items[0][0] if items else "-"
                    try:
                        rate = "%+.2f%%" % float(x.get("flu_rt") or 0)
                        amount = "{:,.0f}억".format(float(x.get("trde_prica") or 0) / 100)
                    except ValueError:
                        rate, amount = x.get("flu_rt"), "-"
                    rows.append((code, (at, x["stk_nm"], rate, amount, why, prods.get(code, "-")), items or []))
                msg = "%s 갱신, %d종목  %s" % (time.strftime("%H:%M:%S"), len(rows), note)
                self.root.after(0, self.show, rows, msg)
                time.sleep(2)
            except Exception as e:
                self.say("시세 조회 오류: %s" % e)
                time.sleep(5)

    def news_loop(self):
        """종목별 주기에 맞춰 뉴스 검색"""
        while True:
            now = time.time()
            with self.lock:
                order, names = list(self.order), dict(self.names)
            due = []
            for code, at in order:
                if code not in names: continue
                if self.seen.get(code, (None,))[0] != at:  # 새로 편입(재편입)
                    self.seen[code] = (at, now)
                    self.news.pop(code, None)
                last = self.news.get(code, (0, None))[0]
                wait = news_interval(at, now - self.seen[code][1])
                if now - last >= wait:
                    due.append((last + wait if last else 0, code))
            if not due:
                time.sleep(1); continue
            code = min(due)[1]
            try:
                items = priority(news(names[code]))
            except Exception as e:
                items = self.news.get(code, (0, None))[1] or [("뉴스 조회 실패: %s" % e, "")]
            self.news[code] = (time.time(), items)
            time.sleep(0.2)

    def show(self, rows, msg):
        self.data = rows
        self.draw()
        self.status.config(text=msg + self.hts)
        self.alert(rows)

    def draw(self):
        rows = sort_rows(self.data, *self.sort) if self.sort else self.data
        keep = {code for code, _, _ in rows}
        for iid in self.tree.get_children():
            if iid not in keep: self.tree.delete(iid)
        for i, (code, values, items) in enumerate(rows):
            self.rows[code] = items
            if self.tree.exists(code):
                self.tree.item(code, values=values); self.tree.move(code, "", i)
            else:
                self.tree.insert("", i, iid=code, values=values)
        self.pick(None)

    def alert(self, rows):
        """새 편입 종목: 음성 + 맨 위 팝업 (같은 종목은 1분에 한 번)"""
        with self.lock:
            ready = [r for r in rows if r[0] in self.pending]
            self.pending -= {r[0] for r in ready}
        now, lines = time.time(), []
        for code, v, _ in ready:
            if now - self.alerted.get(code, 0) >= 60:
                self.alerted[code] = now
                lines.append("%s  %s  %s" % (v[1], v[2], v[3]))
        if not lines: return
        threading.Thread(target=speak, args=("특징주 검색",), daemon=True).start()
        if self.popup and self.popup.winfo_exists():
            self.popup.destroy()
        self.popup = w = tk.Toplevel(self.root)
        w.title("특징주 검색"); w.attributes("-topmost", True)
        ttk.Label(w, text="\n".join(lines[:10]), font=("맑은 고딕", 16, "bold"), padding=20).pack()
        def go():
            w.destroy()
            self.root.deiconify(); self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(300, lambda: self.root.attributes("-topmost", False))
        ttk.Button(w, text="확인", command=go).pack(pady=8)
        w.lift()
        w.after(10000, w.destroy)

    def link(self, event):
        """종목을 클릭하면 HTS 종목 변경"""
        code = self.tree.identify_row(event.y)
        if not code: return
        def run():
            try:
                error = send_to_hts(code)
            except Exception as e:
                error = str(e)
            self.hts = "  |  HTS 연동 실패: " + error if error else ""
            if error:
                self.say(self.hts)
        threading.Thread(target=run, daemon=True).start()

    def pick(self, _):
        sel = self.tree.selection()
        if not sel: return
        items = self.rows.get(sel[0]) or [("제목에 종목명이 있는 오늘 뉴스 없음", "")]
        links = [u for _, u in items]
        if links == self.links and self.list.size(): return
        self.links = links
        self.list.delete(0, "end")
        for title, _u in items: self.list.insert("end", title)

    def open(self, _):
        s = self.list.curselection()
        if s and self.links[s[0]].startswith("http"): webbrowser.open(self.links[s[0]])

if __name__ == "__main__":
    root = tk.Tk()
    if not cfg.read(os.path.join(DIR, "config.ini"), encoding="utf-8-sig"):
        messagebox.showerror("오류", "exe 옆에 config.ini 파일이 필요합니다.")
    else:
        App(root); root.mainloop()
