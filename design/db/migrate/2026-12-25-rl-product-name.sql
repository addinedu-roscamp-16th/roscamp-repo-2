-- 상품 box_blue의 이름을 '파란 상자'에서 '고래밥'으로 바꾼다 (사용자 12-25: 고객 · 재고 화면에 "고래밥"이 보이도록).
-- 이미 있는 DB용이다(정상 · _test DB 둘 다). 새 DB는 order_db_extra.sql에 이미 '고래밥'으로 들어 있다.
-- 순서: 2026-12-21-rl-product.sql 뒤(그 파일이 box_blue를 넣음). 표 · 칸 · CHECK는 바꾸지 않고 이름 한 칸만 바꾼다.
-- 배포 순서는 상관없다(브리지 · fleet은 이름이 아니라 kind · handling으로 고래밥을 가린다).
-- 두 번 돌려도 된다. 이름이 아직 '파란 상자'일 때만 바꾸므로, 사람이 그 뒤에 다른 이름으로 고쳤으면 그대로 둔다.
-- 주문 · 원장은 product_id로 상품을 가리키므로 지난 주문도 화면에서 새 이름으로 보인다.
BEGIN;
UPDATE product SET name = '고래밥' WHERE kind = 'box_blue' AND name = '파란 상자';
COMMIT;
