# -*- coding: utf-8 -*-
"""키움 REST API 급등종목 브리핑
등락률 상위(ka10027) -> 7%이상/거래대금 5억이상 필터 -> 키움 테마(ka90001) + 네이버 뉴스 헤드라인"""
import sys, os, time, datetime, configparser
import requests
from bs4 import BeautifulSoup

BASE_DIR = os.path.dirname(os.path.abspath(sys.argv[0]))
CFG = os.path.join(BASE_DIR, "config.ini")
TEMPLATE = """[kiwoom]
appkey = 여기에_앱키
secretkey = 여기에_시크릿키
; 모의투자 서버 사용: 1, 실전: 0
mock = 0
; 거래소 구분 1:KRX 2:NXT 3:통합
stex_tp = 1

[filter]
min_rate = 7
; 거래대금 최소값 (억원)
min_amount_eok = 5

[news]
count = 5
"""
HEAD = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.naver.com/"}


def num(s):
    s = str(s or "").replace(",", "").replace("+", "").strip()
    try:
        return float(s)
    except ValueError:
        return 0.0


class Kiwoom:
    def __init__(self, appkey, secret, mock, stex):
        self.host = "https://mockapi.kiwoom.com" if mock else "https://api.kiwoom.com"
        self.stex = stex
        r = requests.post(self.host + "/oauth2/token",
                          json={"grant_type": "client_credentials", "appkey": appkey, "secretkey": secret},
                          headers={"Content-Type": "application/json;charset=UTF-8"}, timeout=10)
        d = r.json()
        if not d.get("token"):
            raise RuntimeError("토큰 발급 실패: %s %s" % (d.get("return_code"), d.get("return_msg")))
        self.token = d["token"]

    def post(self, path, api_id, body, cont="N", nxt=""):
        r = requests.post(self.host + path, json=body, timeout=10, headers={
            "Content-Type": "application/json;charset=UTF-8",
            "authorization": "Bearer " + self.token,
            "api-id": api_id, "cont-yn": cont, "next-key": nxt})
        d = r.json()
        if d.get("return_code") not in (0, None):
            raise RuntimeError("%s 오류 %s: %s" % (api_id, d.get("return_code"), d.get("return_msg")))
        time.sleep(0.25)  # 조회 TR 초당 5회 제한
        return d, r.headers.get("cont-yn", "N"), r.headers.get("next-key", "")

    def risers(self, min_rate, min_amount):
        """ka10027 전일대비등락률상위 -> 조건에 맞는 종목"""
        body = {"mrkt_tp": "000", "sort_tp": "1", "trde_qty_cnd": "0000", "stk_cnd": "0",
                "crd_cnd": "0", "updown_incls": "1", "pric_cnd": "0", "trde_prica_cnd": "0",
                "stex_tp": self.stex}
        out, cont, nxt = [], "N", ""
        for _ in range(10):
            d, cont, nxt = self.post("/api/dostk/rkinfo", "ka10027", body, cont, nxt)
            rows = d.get("pred_pre_flu_rt_upper") or []
            for x in rows:
                rate = num(x.get("flu_rt"))
                if rate < min_rate:
                    continue
                # 거래대금 = 현재가 x 누적거래량 (근사값)
                vol = x.get("now_trde_qty")
                amount = abs(num(x.get("cur_prc"))) * num(vol) if vol is not None else None
                if amount is not None and amount < min_amount:
                    continue
                out.append({"code": str(x.get("stk_cd", "")).split("_")[0], "name": x.get("stk_nm", ""),
                            "rate": rate, "price": abs(num(x.get("cur_prc"))), "amount": amount})
            if cont != "Y" or not rows or num(rows[-1].get("flu_rt")) < min_rate:
                break
        return out

    def themes(self, code):
        """ka90001 종목검색(qry_tp=2): 종목이 속한 테마"""
        body = {"qry_tp": "2", "stk_cd": code, "date_tp": "10", "thema_nm": "",
                "flu_pl_amt_tp": "1", "stex_tp": self.stex}
        try:
            d, _, _ = self.post("/api/dostk/thme", "ka90001", body)
            return [t.get("thema_nm", "") for t in d.get("thema_grp") or [] if t.get("thema_nm")]
        except Exception as e:
            return ["테마 조회 실패(%s)" % e]


def news(code, n):
    url = "https://finance.naver.com/item/news_news.naver?code=%s&page=1&sm=title_entity_id.basic&clusterId=" % code
    out = []
    try:
        r = requests.get(url, headers=HEAD, timeout=10)
        r.encoding = "euc-kr"
        for tr in BeautifulSoup(r.text, "html.parser").select("table.type5 tr"):
            t = tr.select_one("td.title a")
            if t:
                src, dt = tr.select_one("td.info"), tr.select_one("td.date")
                out.append("%s (%s %s)" % (t.text.strip(), src.text.strip() if src else "", dt.text.strip() if dt else ""))
            if len(out) >= n:
                break
    except Exception as e:
        out.append("뉴스 수집 실패: %s" % e)
    return out


def main():
    if not os.path.exists(CFG):
        open(CFG, "w", encoding="utf-8").write(TEMPLATE)
        print("config.ini 파일을 만들었습니다. 앱키/시크릿키를 입력하고 다시 실행하세요.\n위치:", CFG)
        return
    c = configparser.ConfigParser()
    c.read(CFG, encoding="utf-8")
    k = Kiwoom(c["kiwoom"]["appkey"].strip(), c["kiwoom"]["secretkey"].strip(),
               c["kiwoom"].get("mock", "0").strip() == "1", c["kiwoom"].get("stex_tp", "1").strip())
    min_rate = float(c["filter"].get("min_rate", 7))
    min_amount = float(c["filter"].get("min_amount_eok", 5)) * 1e8
    cnt = int(c["news"].get("count", 5))

    items = k.risers(min_rate, min_amount)
    lines = ["[%s] 등락률 %.1f%% 이상 / 거래대금 %.0f억 이상 / %d종목\n" %
             (datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), min_rate, min_amount / 1e8, len(items))]
    for it in items:
        th = ", ".join(k.themes(it["code"])[:4]) or "테마 정보 없음"
        amt = "%.0f억" % (it["amount"] / 1e8) if it["amount"] is not None else "-"
        lines.append("■ %s (%s)  +%.2f%%  %s원  거래대금 약 %s\n  테마: %s\n  관련 뉴스:" %
                     (it["name"], it["code"], it["rate"], format(int(it["price"]), ","), amt, th))
        ns = news(it["code"], cnt)
        lines += ["   - " + n for n in ns] if ns else ["   - 최근 뉴스 없음"]
        lines.append("")
    text = "\n".join(lines)
    print(text)
    fn = os.path.join(BASE_DIR, "브리핑_%s.txt" % datetime.date.today().strftime("%Y%m%d"))
    open(fn, "w", encoding="utf-8").write(text)
    print("저장됨:", fn)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("오류:", e)
    input("\n엔터를 누르면 종료합니다.")
