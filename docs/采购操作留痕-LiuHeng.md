# 采购操作留痕：dbo.LiuHeng

从功能上线后的新操作开始记录，不推测或补造历史操作人。每次操作生成独立 OperationID，每条商品一行，同一操作的所有行共享时间、操作人和结果。

## 覆盖范围

- 亚马逊补货：生成 Excel 导入模板，包括确认弹窗 POST 及原 GET 导出入口。
- 亚马逊补货：通过系统调用赛狐创建采购计划，包括成功、接口拒绝、超时结果未确认、重复请求复用已有结果。
- TK 补货：既有采购计划 Excel 导出入口。

不记录普通页面浏览或尚未通过校验的无效明细；不通过测试调用真实赛狐接口创建采购计划。

## 字段

| 字段 | 含义 |
| --- | --- |
| ID / OperationID / LineNo | 数据库行号、一次操作的 UUID、该操作的明细序号 |
| OperationAt / CompletedAt | 操作开始与完成时间，均为北京时间 |
| Module / Action | 亚马逊或 TK 补货；生成 Excel 或赛狐创建计划 |
| UserID / UserName | 服务端登录会话中的飞书账号与操作人，不接受浏览器传入的操作人冒用 |
| SourceSKU / SKU | 原成品 SKU 与实际下单 SKU（含既有下单 SKU 映射） |
| Store / Purchaser / Quantity / Warehouse | 店铺、明细采购方、最终确认数量、实际模板或接口中的仓库；TK 模板无仓库列时为空 |
| Status | pending：操作前已留痕，尚无最终结果；success：已生成文件或收到创建成功回执；failed：操作失败或接口明确拒绝；uncertain：赛狐结果未确认 |
| Reused | 是否复用了此前成功结果；重复点击仍独立留痕，不冒记为新增采购计划 |
| FileName / SnapshotName | 导出文件名、使用的快照文件名 |
| ResultMessage / RemoteResult | 结果说明、赛狐回执 JSON（不保存接口凭据） |

生成 Excel 成功仅表示服务器生成了文件，不证明用户已下载到本机或已在赛狐手动导入。数据库留痕不承诺追踪系统之外的手动导入结果。

## 一致性与异常

亚马逊补货每次打开采购确认窗口生成独立的 `request_id`。相同商品和数量可以通过新的确认创建新计划，计划号由赛狐生成。同一次确认的重试复用成功回执；正在处理或结果未确认的请求不会再次发送，跨日重试也保留此保护。已发送请求不能在同一标识下更换明细，需核对原单后重新确认。此标识仅用于本系统请求账本，不传给赛狐。

赛狐访问凭证采用有界缓存，明确返回 `40001`（访问凭证失效）时，清理对应缓存、重新签名并最多重发一次。该明确授权拒绝不视为采购已创建；重发仍属于同一次确认和留痕操作。网络超时、断网或回执不明仍标记 `uncertain`，禁止自动重发，也不借用查询接口的通用重试规则。详见 [智能补货赛狐授权失效修复](智能补货赛狐授权失效修复.md)。

未提供确认标识的旧页面及其他调用方继续使用原有的同日同明细防重复规则。页面刷新或重新打开确认窗口代表一次新确认，结果未确认时应先核对原单。

先在 SQL Server 事务中批量写入所有 pending 明细，成功后才生成文件或调用赛狐。批次写入失败整体回滚，不执行外部操作。每批最多 100 行，避免逐条数据库往返与 SQL Server 参数数量上限。

操作完成后更新所有关联行。如果最终状态暂时无法回写，初始明细仍在数据库；最终结果原子保存到持久化目录 `_留痕补偿`。下次采购操作时补写，亦可调用 `integrations.purchase_audit.flush_results(queue_dir)` 补写。补写只更新结果，不重复调用赛狐。已经创建成功的操作不因留痕回写失败而误报为创建失败。

若进程在外部调用期间终止，记录可能停留 pending，需核对赛狐后处理，不能据此认定未创建。

## 建表与查询

幂等建表脚本：`migrations/20261128_liuheng_purchase_audit.sql`，部署时执行 `integrations.purchase_audit.ensure_table()`。不在每次用户请求中执行建表。

```sql
SELECT OperationAt, OperationID, Module, Action, UserName, UserID,
       SourceSKU, SKU, Store, Purchaser, Quantity, Warehouse,
       Status, Reused, FileName, ResultMessage
FROM dbo.LiuHeng
ORDER BY OperationAt DESC, ID DESC;

-- 查一次操作中的全部商品
SELECT * FROM dbo.LiuHeng
WHERE OperationID = '对应操作ID'
ORDER BY [LineNo];
```

已在实际数据库创建表，并在可回滚事务中验证明细插入及状态更新；验证记录已回滚，不保留测试业务数据。
