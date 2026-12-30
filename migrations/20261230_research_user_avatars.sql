-- 可在部署时预建。应用首次保存头像时也会在档案写锁和事务内执行本脚本。
-- 每份档案一条覆盖记录。无记录时沿用首张客户照片，空图片表示已手动移除头像。
IF OBJECT_ID(N'dbo.research_user_avatars', N'U') IS NULL
BEGIN
  CREATE TABLE dbo.research_user_avatars (
    user_id char(32) NOT NULL PRIMARY KEY REFERENCES dbo.research_users(id),
    image_id char(64) NULL,
    image_cipher varbinary(max) NULL,
    updated_by nvarchar(128) NOT NULL,
    updated_at datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
    CHECK ((image_id IS NULL AND image_cipher IS NULL) OR
           (image_id IS NOT NULL AND image_cipher IS NOT NULL))
  );
  CREATE UNIQUE INDEX IX_research_avatar_image ON dbo.research_user_avatars(image_id)
    WHERE image_id IS NOT NULL;
END;
