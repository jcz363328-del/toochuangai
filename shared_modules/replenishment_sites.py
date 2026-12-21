"""Amazon inventory and sales sources shared by replenishment and FBA shipping."""

# v_KuCun2 currently labels the European warehouse 英国. A listing can be
# active in several markets, so never join the stock to one row per country.
# Only classify an exact SKU/ASIN/MSKU match once, or use a specific suffix.
SITE_STOCK = """(
 SELECT k.SKU,k.Dian,k.ASIN,k.MSKU,k.Cang,k.KeShou,k.DaiTiaoCang,k.TiaoCangZhong,k.ZaiTu,k.RuCangZhong,
        CASE WHEN k.Cang IN (N'德国',N'德国仓') THEN N'德国'
             WHEN k.Cang IN (N'法国',N'法国仓') THEN N'法国'
             WHEN k.Cang IN (N'欧洲仓',N'英国') THEN
                  CASE WHEN m.Country IN (N'德国',N'法国',N'英国') THEN m.Country
                       WHEN RIGHT(UPPER(RTRIM(k.MSKU)),3)='-DE' THEN N'德国'
                       WHEN RIGHT(UPPER(RTRIM(k.MSKU)),3)='-FR' THEN N'法国'
                       ELSE N'英国' END
             WHEN k.Cang=N'英国仓' THEN N'英国'
             WHEN k.Cang=N'美国仓' THEN N'美国'
             WHEN k.Cang=N'加拿大仓' THEN N'加拿大'
             WHEN k.Cang=N'澳洲仓' THEN N'澳洲'
             ELSE k.Cang END Country
   FROM v_KuCun2 k
   LEFT JOIN (
       SELECT SKU,ASIN,MSKU,CASE WHEN MIN(Guo)=MAX(Guo) THEN MIN(Guo) END Country
         FROM MSKU
        WHERE Guo IN (N'英国',N'德国',N'法国')
        GROUP BY SKU,ASIN,MSKU
   ) m ON m.SKU=k.SKU AND m.ASIN=k.ASIN AND m.MSKU=k.MSKU
)"""

# Without a store/country rule v_XiaoShouLiang emits zero for both streams.
# Keep configured sales intact and use the same paid sales as the view only
# for unconfigured DE/FR stores. No fallback on a configured zero-sales day.
PAID_SALES = """(
 SELECT SKU,Dian,Guo,RiQi,HeSuanXiaoLiang FROM v_XiaoShouLiang
  WHERE Guo IS NULL OR Guo NOT IN (N'德国',N'法国') OR LaiYuan IS NOT NULL
 UNION ALL
 SELECT lr.SKU,lr.Dian,lr.Guo,lr.RiQi,lr.XiaoShouLiang
   FROM LiRun lr
  WHERE lr.Guo IN (N'德国',N'法国') AND lr.XiaoShouLiang>0
    AND NOT EXISTS (SELECT 1 FROM XiaoLiangLaiYuan ly
                     WHERE ly.Dian=lr.Dian AND ly.Guo=lr.Guo AND ly.LaiYuan IS NOT NULL)
)"""

SALES_SOURCES = {
    "付款": (PAID_SALES + " paid_sales", "HeSuanXiaoLiang"),
    "下单": ("GuangGao", "ShuLiang"),
}
