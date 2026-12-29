"""스프린트 4회차 연동 테스트 보고서 그림 (비개발자용).

python3 make.py → *.svg · *.html, 그다음 chromium으로 PNG(아래 PNG 줄).
모양 · 색은 design/diagrams/sprint3_report/make.py와 같게 둔다.
"""
from pathlib import Path

OUT = Path(__file__).parent
FONT = "NanumSquare, 'Noto Sans CJK KR', sans-serif"
C = {  # 담당 색: (배경, 테두리, 글자)
    "주문": ("#e8f1fd", "#2f6fd0", "#163f80"),
    "관제": ("#e6f6ec", "#2e9a55", "#165c30"),
    "회색": ("#f3f4f6", "#9aa0a8", "#374151"),
}
OK, HOLD, OUTSIDE, FAIL = "#2e9a55", "#d9822b", "#9aa0a8", "#d03b3b"  # 성공 · 보류 · 범위 밖 · 실패


# ---- 그리기 도우미 ----
def esc(t):
    return t.replace("&", "&amp;").replace("<", "&lt;")


def text(x, y, t, size=16, w="normal", fill="#1f2937", anchor="middle"):
    return (f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{w}" fill="{fill}" '
            f'text-anchor="{anchor}">{esc(t)}</text>')


def group(x, y, w, h, who, label):
    bg, bd, fg = C[who]
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="16" fill="{bg}" stroke="{bd}" '
            f'stroke-width="1.5" stroke-dasharray="6 4"/>' + text(x + 16, y + 26, label, 15, "bold", fg, "start"))


def node(x, y, w, h, who, title, sub="", dashed=False):
    _, bd, fg = C[who]
    dash = ' stroke-dasharray="7 5"' if dashed else ""
    s = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="#fff" stroke="{bd}" stroke-width="2.5"{dash}/>'
    if sub:
        return s + text(x + w / 2, y + h / 2 - 4, title, 18, "bold", fg) + text(x + w / 2, y + h / 2 + 19, sub, 13, "normal", "#4b5563")
    return s + text(x + w / 2, y + h / 2 + 7, title, 18, "bold", fg)


def arrow(x1, y1, x2, y2, label="", color=OK, lx=None, ly=None, anchor="middle", dashed=False):
    mark = {OK: "ok", HOLD: "hold", OUTSIDE: "out", FAIL: "fail"}.get(color, "ok")
    dash = ' stroke-dasharray="8 6"' if dashed else ""
    s = (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="3"{dash} '
         f'marker-end="url(#ah-{mark})"/>')
    if label:
        lx = (x1 + x2) / 2 if lx is None else lx
        ly = (y1 + y2) / 2 - 9 if ly is None else ly
        s += text(lx, ly, label, 14, "bold", color, anchor)
    return s


def chip(x, y, t, color, w=None):
    w = w or (len(t) * 14 + 26)
    return (f'<rect x="{x}" y="{y}" width="{w}" height="28" rx="14" fill="#fff" stroke="{color}" stroke-width="2"/>'
            + text(x + w / 2, y + 19, t, 14, "bold", color))


def page(name, w, h, body, title):
    marks = "".join(
        f'<marker id="ah-{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
        f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{c}"/></marker>'
        for k, c in (("ok", OK), ("hold", HOLD), ("out", OUTSIDE), ("fail", FAIL)))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
           f'font-family="{FONT}"><defs>{marks}</defs><rect width="{w}" height="{h}" fill="#ffffff"/>'
           + text(24, 38, title, 22, "bold", "#111827", "start") + body + "</svg>")
    (OUT / f"{name}.svg").write_text(svg, encoding="utf-8")
    (OUT / f"{name}.html").write_text(
        f'<!doctype html><meta charset="utf-8"><style>html,body{{margin:0}}</style>{svg}', encoding="utf-8")



# ---- 1. 시험 범위와 결과 ----
b = ""
b += group(20, 60, 440, 370, "주문", "주문 처리 담당")
b += node(40, 110, 160, 92, "주문", "고객 화면", "웹 주문 · 진행 표시")
b += node(280, 110, 160, 92, "주문", "브리지", "웹 · DB · ROS 연결")
b += node(40, 270, 160, 92, "주문", "DB", "주문 · 진행 상태")
b += node(280, 270, 160, 92, "주문", "central", "할 일 목록(주문판)")
b += group(500, 60, 580, 370, "관제", "관제 담당 (fleet) · 로봇")
b += node(560, 110, 180, 92, "관제", "관제 (fleet)", "배정 · 담기 · 출고 지시")
b += node(880, 110, 180, 92, "관제", "Pode 2대", "실물 주행, 도킹은 PC 대역")
b += node(560, 270, 180, 92, "관제", "담기 팔", "가짜(11-28) · 실물 양팔(11-30)")
b += node(880, 270, 180, 92, "관제", "출고 팔", "가짜", dashed=True)
b += arrow(200, 135, 278, 135, "T-01")
b += arrow(278, 180, 202, 180, "T-11 · T-13", ly=200)
b += arrow(300, 202, 190, 268, "T-01 · T-09", lx=232, ly=236, anchor="end")
b += arrow(370, 202, 370, 268, "T-02 · T-10", lx=382, ly=240, anchor="start")
b += arrow(440, 300, 558, 196, "T-03", lx=505, ly=300, anchor="start")
b += arrow(558, 150, 442, 150, "T-09 · T-10 보고", ly=140)
b += arrow(740, 135, 878, 135, "T-04 배정 · 주행")
b += arrow(615, 202, 615, 268, "T-05 · T-06", lx=603, ly=240, anchor="end")
b += arrow(690, 202, 690, 268, "T-07 일시 정지", color=HOLD, lx=702, ly=240, anchor="start", dashed=True)
b += arrow(970, 202, 970, 268, "T-08 출고", lx=982, ly=240, anchor="start")
b += chip(40, 380, "T-18 재고 차감", HOLD)
b += chip(280, 380, "T-14~17 재시작", OK)
b += chip(560, 380, "T-19 관리자 처리", HOLD)
b += text(24, 465, "T-12 (예외) 같은 보고 두 번은 중복으로 무시 · T-13 시험 모드면 고객 화면 \"점검 중\", 주문 거절 · T-14~17 central 재시작 · 서버 하나 꺼짐 (한 PC 시험)", 14, "normal", "#374151", "start")
lx = 24
for t, c in (("성공", OK), ("보류", HOLD)):
    b += f'<line x1="{lx}" y1="500" x2="{lx + 44}" y2="500" stroke="{c}" stroke-width="3"/>' + text(lx + 54, 505, t, 15, "bold", c, "start")
    lx += 120
b += text(lx, 505, "이번 범위 밖: 실물 출고 팔 · 실물 도킹 · 디스커버리 서버 두 대", 15, "normal", "#6b7280", "start")
page("1_시험_범위와_결과", 1100, 530, b, "무엇을 시험했고, 결과는 어떤가요 (4회차)")
print("ok")

# PNG: chromium --headless --disable-gpu --hide-scrollbars \
#   --screenshot="$PWD/1_시험_범위와_결과.png" --window-size=1100,530 "file://$PWD/1_시험_범위와_결과.html"
