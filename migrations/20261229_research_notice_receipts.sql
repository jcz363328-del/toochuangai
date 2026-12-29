-- 先执行 20261219_research_workbench.sql。只创建回执表，不修改已有项目。
SET XACT_ABORT ON;
BEGIN TRY
 BEGIN TRANSACTION;
 DECLARE @lock int;
 EXEC @lock=sys.sp_getapplock @Resource=N'research_notice_receipts_schema', @LockMode='Exclusive', @LockTimeout=10000;
 IF @lock<0 THROW 51000, N'未取得用研回执迁移锁', 1;
 IF OBJECT_ID(N'dbo.research_notice_receipts', N'U') IS NULL
 BEGIN
  CREATE TABLE dbo.research_notice_receipts (
    project_id char(32) NOT NULL REFERENCES dbo.research_projects(id),
    delivery_key char(32) NOT NULL,
    accepted_at datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
    PRIMARY KEY(project_id,delivery_key)
  );
  EXEC sys.sp_addextendedproperty N'MS_Description',N'调研提报飞书通知回执。重试时跳过已成功的收件人。',N'SCHEMA',N'dbo',N'TABLE',N'research_notice_receipts';
  EXEC sys.sp_addextendedproperty N'MS_Description',N'对应的工作台调研项目编号。',N'SCHEMA',N'dbo',N'TABLE',N'research_notice_receipts',N'COLUMN',N'project_id';
  EXEC sys.sp_addextendedproperty N'MS_Description',N'按项目和飞书收件人生成的稳定消息 UUID，不存明文账号。',N'SCHEMA',N'dbo',N'TABLE',N'research_notice_receipts',N'COLUMN',N'delivery_key';
  EXEC sys.sp_addextendedproperty N'MS_Description',N'飞书接口确认发送成功的 UTC 时间，不代表已读。',N'SCHEMA',N'dbo',N'TABLE',N'research_notice_receipts',N'COLUMN',N'accepted_at';
 END;
 COMMIT TRANSACTION;
END TRY
BEGIN CATCH
 IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
 THROW;
END CATCH;
