# img

관리자 지도(TT-123)에 쓰는 그림.

## arena_v7_a1.png

- 원본: `tools/real_pode/maps/arena_v7_a1.pgm` (md5 `e3e950d3bddcafbdf340039339666e9b`)
- 변환 명령: `~/venv/iponic/bin/python -c "from PIL import Image; Image.open('tools/real_pode/maps/arena_v7_a1.pgm').save('pc/service_bridge/service_bridge/web/static/img/arena_v7_a1.png', optimize=True)"`
- 확인 1: 원본 md5가 위 값과 같다.
- 확인 2: 228 × 128, 값은 0(3885칸)과 254(25299칸)뿐이다(`Image.open(...).getcolors()`).
- 확인 3: 파일 크기 255바이트(단순한 두 값 그림이라 매우 작다).
