-- 用户管理图片索引。先执行 20261219_research_workbench.sql。图片保存在非公开目录。
SET XACT_ABORT ON;
BEGIN TRY
 BEGIN TRANSACTION;
 DECLARE @lock int;
 EXEC @lock=sys.sp_getapplock @Resource=N'research_user_images_schema', @LockMode='Exclusive', @LockTimeout=10000;
 IF @lock<0 THROW 51000, N'未取得图片表迁移锁', 1;
 DECLARE @path_note nvarchar(1000)=N'相对存储根目录的文件路径，以私域客户资产库V1_附件/开头，禁止直接作为公开网址。';
 IF OBJECT_ID(N'dbo.research_user_images', N'U') IS NULL
 BEGIN
  CREATE TABLE dbo.research_user_images (
    id char(64) NOT NULL PRIMARY KEY,
    user_id char(32) NULL REFERENCES dbo.research_users(id),
    image_kind varchar(12) NOT NULL CHECK (image_kind IN ('portrait','product')),
    relative_path nvarchar(300) NOT NULL UNIQUE,
    file_sha256 char(64) NOT NULL,
    source_sha256 char(64) NOT NULL,
    archive_entry int NOT NULL CHECK(archive_entry>0),
    source_rows nvarchar(max) NOT NULL CHECK(ISJSON(source_rows)=1),
    match_status varchar(20) NOT NULL CHECK(match_status IN
        ('linked','duplicate_name','account_conflict','unmatched','invalid_image','shared_photo')),
    created_at datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
    CHECK ((user_id IS NULL AND match_status<>'linked') OR (user_id IS NOT NULL AND match_status='linked')),
    UNIQUE(source_sha256, archive_entry)
  );
  CREATE INDEX IX_research_image_user ON dbo.research_user_images(user_id,image_kind,id) INCLUDE(file_sha256);
  EXEC sys.sp_addextendedproperty N'MS_Description',N'用户档案和产品图片的私有文件索引。待核对记录不归属用户，不向页面提供文件。',N'SCHEMA',N'dbo',N'TABLE',N'research_user_images';
  DECLARE @docs TABLE (col sysname, note nvarchar(1000));
  INSERT @docs VALUES
    (N'id',N'不含账号的图片编号，按来源批次和压缩包内条目位置生成，可安全重复执行同一批次。'),
    (N'user_id',N'关联的有效用户档案编号，归属不明或文件无法解码时留空，合并档案时随主档案转移。'),
    (N'image_kind',N'图片用途，portrait 为客户照片，product 为产品图片，不可混作头像。'),
    (N'relative_path',@path_note),
    (N'file_sha256',N'解压文件原始字节的 SHA-256 摘要，用于完整性核对与同档案重复图片识别。'),
    (N'source_sha256',N'本次导入的原 ZIP 文件 SHA-256 摘要，与条目序号一起定位来源。'),
    (N'archive_entry',N'从 1 开始的 ZIP 中央目录条目序号，含目录项，仅用于追溯原文件，不推断表格顺序。'),
    (N'source_rows',N'导出工作表中引用该文件名的候选行号 JSON 数组，含表头偏移，同名文件可有多个候选行。'),
    (N'match_status',N'linked 已关联，duplicate_name 同名归属不明，account_conflict 账号冲突，unmatched 未匹配，invalid_image 无法解码，shared_photo 跨档案同图。'),
    (N'created_at',N'首次登记图片路径的 UTC 时间，重跑相同批次不修改。');
  DECLARE @c sysname, @note nvarchar(1000);
  WHILE EXISTS (SELECT 1 FROM @docs)
  BEGIN
   SELECT TOP(1) @c=col,@note=note FROM @docs;
   EXEC sys.sp_addextendedproperty N'MS_Description',@note,N'SCHEMA',N'dbo',N'TABLE',N'research_user_images',N'COLUMN',@c;
   DELETE FROM @docs WHERE col=@c;
  END;
 END
 ELSE IF EXISTS (
  SELECT 1 FROM sys.fn_listextendedproperty(N'MS_Description',N'SCHEMA',N'dbo',N'TABLE',N'research_user_images',N'COLUMN',N'relative_path')
  WHERE CONVERT(nvarchar(1000),value)=N'相对项目根目录的文件路径，使用正斜杠分隔，禁止直接作为公开网址。'
 )
  EXEC sys.sp_updateextendedproperty N'MS_Description',@path_note,N'SCHEMA',N'dbo',N'TABLE',N'research_user_images',N'COLUMN',N'relative_path';
 COMMIT;
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK;
 THROW;
END CATCH;
