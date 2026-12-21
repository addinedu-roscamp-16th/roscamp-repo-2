"""관리자 스토리보드 생성. usage: python3 admin_build.py [out.drawio] [--fresh]

2 · 3 · 4번 탭은 draw.io에서 손으로 고친 배치(화살표 경로 등)가 있다 (설계 9절 v1.3 "만드는 법").
그래서 기본으로 out 파일이 이미 있으면 그 탭들의 <diagram>은 기존 파일에서 가져와 좌표 · 화살표는 그대로 두고,
글(value)만 장면 명세로 새로 그린 탭의 같은 자리 셀 값으로 덮는다 (v1.6). 버전 라벨은 VER로,
'n회차 구현과 다른 점' 노트는 지우고 새 노트를 오른쪽에 붙인다. 장면 명세(admin_scenes.py)로 다시 그리려면 --fresh.

같은 자리 셀: 구현 노트를 뺀 셀을 문서 순서대로 짝짓는다 (탭 2 · 3은 id가 같고, 탭 4는 지난 판에서 id가
몇 칸씩 밀려 있어 순서로만 맞음). 그래서 손 배치 탭은 장면 · 장면 안 칸 수를 바꾸면 안 된다: 칸 수나 셀 종류가
다르면 멈춘다. 글이 길어져 칸을 넘치면 admin_check.py가 잡는다 (칸 크기는 그대로이므로 글을 줄인다).
"""
import os
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from admin_scenes import IMPL_TITLES, TABS  # noqa: E402
from admin_screen import screen  # noqa: E402
from sb_core import build_tab, write  # noqa: E402

OUT = os.path.join(HERE, '..', 'diagrams', '관리자_스토리보드.drawio')
VER = 'v1.6 · 2026-12-21'
HAND_EDITED = ('2.', '3.', '4.')  # 탭 이름 앞부분
# 손 배치 탭에도 장면 명세와 같은 용어 바꿈을 건다 (v1.5, 5회차 용어). 차례대로 바꿈.
# v1.6: 글은 장면 명세에서 오므로(copy_text) 옛 용어가 남지 않는다. 명세 글 안의 '재시작'(관제 재시작 등)을 바꾸지 않게
# 단어 '재시작' 바꿈은 뺐다.
TERMS = (('⏸ 서비스 일시 정지', '⏸ 서비스 정지'), ('▶ 재시작', '▶ 작업 시작'), ('서비스 일시 정지', '서비스 정지'),
         ('팔 재개', '복구'), ('[재시작]', '[작업 시작]'))


def fix_terms(s):
    for a, b in TERMS:
        s = s.replace(a, b)
    return s


def is_impl(c):
    """구현과 다른 점 노트 셀 (지난 판의 '5회차 …' 포함)."""
    return (c.get('id') or '').startswith('impl') or c.get('value', '').startswith(tuple(f'<b>{t}' for t in IMPL_TITLES))


def add_impl_note(keep, fresh):
    """새로 그린 탭의 '7회차 구현과 다른 점' 노트를 손 배치 탭 오른쪽 위에 붙인다 (옛 노트는 지움)."""
    root = keep.find('mxGraphModel/root')
    for c in list(root):
        if is_impl(c):
            root.remove(c)
    src = [c for c in fresh.iter('mxCell') if is_impl(c)]
    if not src:
        return
    right = 0
    for c in root.iter('mxCell'):
        g = c.find('mxGeometry')
        if c.get('vertex') == '1' and g is not None and float(g.get('y', 0)) >= 100:  # 제목 · 부제 줄 빼고
            right = max(right, float(g.get('x', 0)) + float(g.get('width', 0)))
    y = 100
    for i, c in enumerate(src):
        n = ET.fromstring(ET.tostring(c))
        n.set('id', f'impl7-{i}')
        g = n.find('mxGeometry')
        g.set('x', str(int(right + 60)))
        g.set('y', str(y))
        y += int(float(g.get('height'))) + 20
        root.append(n)
    m = keep.find('mxGraphModel')
    m.set('pageWidth', str(max(int(m.get('pageWidth', 1600)), int(right + 60 + 540 + 60))))


def tidy_points(d):
    """화살표 꺾는 점 좌표를 정수로 (draw.io가 저장한 모양과 같게: 1570.0 → 1570)."""
    for p in d.iter('mxPoint'):
        for k in ('x', 'y'):
            v = p.get(k)
            if v is not None and float(v) == int(float(v)):
                p.set(k, str(int(float(v))))
    return d


def copy_text(keep, fresh, name):
    """손 배치 탭(keep)의 셀 글을 새로 그린 탭(fresh)의 같은 자리 셀 글로 덮는다. 좌표 · 화살표 점 · 스타일은 그대로."""
    kc = [c for c in keep.iter('mxCell') if not is_impl(c)]
    fc = [c for c in fresh.iter('mxCell') if not is_impl(c)]
    kind = lambda c: ('edge' if c.get('edge') else 'vertex' if c.get('vertex') else 'root')
    if len(kc) != len(fc) or any(kind(a) != kind(b) for a, b in zip(kc, fc)):
        sys.exit(f'{name}: 손 배치 탭과 장면 명세의 칸 수 · 종류가 다름 ({len(kc)} / {len(fc)}). '
                 '장면을 더하거나 빼지 말고 글만 고치거나, --fresh로 다시 그린 뒤 draw.io에서 손보세요')
    for a, b in zip(kc, fc):
        if a.get('id') == 'version-label':
            a.set('value', VER)
        elif b.get('value') is not None:
            a.set('value', fix_terms(b.get('value')))


def splice(old_path, tabs):
    """손으로 고친 탭은 기존 파일의 배치를 쓰고 글만 장면 명세로 바꾼다."""
    old = {d.get('name'): d for d in ET.parse(old_path).getroot().findall('diagram')}
    out = []
    for d in tabs:
        name = d.get('name')
        if name.startswith(HAND_EDITED) and name in old:
            keep = old[name]
            copy_text(keep, d, name)
            add_impl_note(keep, d)
            print('kept from existing file:', name)
            out.append(keep)
        else:
            out.append(d)
    return out


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    path = args[0] if args else OUT
    tabs = [tidy_points(build_tab(s, VER, screen)) for s in TABS]
    if '--fresh' not in sys.argv and os.path.exists(path):
        tabs = splice(path, tabs)
    write(path, tabs)
    print('written', len(tabs), 'tabs')
