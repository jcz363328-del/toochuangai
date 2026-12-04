-- 2026-12-04: grant every registered store to the current Feishu members of
-- 流程与AI部 and 董事会. The user explicitly authorized read AND write access.
-- Both permission types are necessary: some legacy clients read LeiXing=2
-- directly, while replenishment treats LeiXing=1 as read/write.
-- This migration is additive and repeatable; it does not grant unrelated tools.
SET XACT_ABORT ON;
SET NOCOUNT ON;
SET LOCK_TIMEOUT 10000;

BEGIN TRY
    BEGIN TRANSACTION;

    DECLARE @Members TABLE (YunYing NVARCHAR(100) PRIMARY KEY);
    INSERT INTO @Members (YunYing)
    VALUES (N'周俊成'), (N'陈子烨'), (N'李鹏'),
           (N'孙军'), (N'陶晓飞'), (N'李昌瀚');

    DECLARE @Stores TABLE (Dian INT PRIMARY KEY);
    INSERT INTO @Stores (Dian)
    SELECT DISTINCT Dian FROM dbo.PinPaiDianPu WHERE Dian > 0
    UNION
    SELECT DISTINCT CONVERT(INT, Dian) FROM dbo.DianQuanXian WHERE Dian > 0;

    IF NOT EXISTS (SELECT 1 FROM @Stores)
        THROW 51000, N'No registered stores found; no permissions changed.', 1;

    -- The old tinyint column cannot hold Walmart 601 and stores 502/503/506/507.
    -- This existing single-column nonunique index was checked before migration.
    IF EXISTS (
        SELECT 1 FROM sys.columns
        WHERE object_id = OBJECT_ID(N'dbo.DianQuanXian')
          AND name = N'Dian' AND TYPE_NAME(user_type_id) = N'tinyint'
    )
    BEGIN
        DROP INDEX IF EXISTS [BJCIndex_DianQuanXian_Dian] ON dbo.DianQuanXian;
        ALTER TABLE dbo.DianQuanXian ALTER COLUMN Dian INT NULL;
        CREATE NONCLUSTERED INDEX [BJCIndex_DianQuanXian_Dian]
            ON dbo.DianQuanXian (Dian ASC) ON [PRIMARY];
    END;

    IF NOT EXISTS (
        SELECT 1 FROM sys.columns
        WHERE object_id = OBJECT_ID(N'dbo.DianQuanXian')
          AND name = N'Dian' AND TYPE_NAME(user_type_id) = N'int'
    )
        THROW 51001, N'Unexpected store column type; no permissions changed.', 1;

    -- Refresh the inline table-valued function's result metadata as well;
    -- otherwise its advertised Dian type remains tinyint after the widening.
    IF OBJECT_ID(N'dbo.get_Dian', N'IF') IS NOT NULL
        EXEC sys.sp_refreshsqlmodule N'dbo.get_Dian';

    INSERT INTO dbo.DianQuanXian (Dian, YunYing, LeiXing)
    SELECT stores.Dian, members.YunYing, types.LeiXing
    FROM @Members members
    CROSS JOIN @Stores stores
    CROSS JOIN (VALUES (1), (2)) types(LeiXing)
    WHERE NOT EXISTS (
        SELECT 1 FROM dbo.DianQuanXian existing WITH (UPDLOCK, HOLDLOCK)
        WHERE existing.Dian = stores.Dian
          AND LTRIM(RTRIM(existing.YunYing)) = members.YunYing
          AND existing.LeiXing = types.LeiXing
    );
    DECLARE @Inserted INT = @@ROWCOUNT;

    -- Amazon and TikTok already allow both departments. Add the board to
    -- Walmart's entry grant while preserving every existing department grant.
    IF NOT EXISTS (
        SELECT 1 FROM dbo.quanxian
        WHERE GongNeng = N'walmart_replenishment' AND (QiYong = 1 OR QiYong IS NULL)
    )
        THROW 51002, N'Walmart permission entry is missing or disabled.', 1;

    UPDATE dbo.quanxian
       SET BuMen = CASE WHEN NULLIF(LTRIM(RTRIM(BuMen)), N'') IS NULL
                        THEN N'董事会' ELSE RTRIM(BuMen) + N'；董事会' END
     WHERE GongNeng = N'walmart_replenishment'
       AND (QiYong = 1 OR QiYong IS NULL)
       AND LOWER(LTRIM(RTRIM(ISNULL(BuMen, N'')))) NOT IN
           (N'all', N'*', N'全部', N'登录用户', N'全体已登录用户')
       AND CHARINDEX(N'；董事会；', N'；' + REPLACE(ISNULL(BuMen, N''), N';', N'；') + N'；') = 0;
    DECLARE @FeatureUpdates INT = @@ROWCOUNT;

    IF EXISTS (
        SELECT 1 FROM @Members members CROSS JOIN @Stores stores
        CROSS JOIN (VALUES (1), (2)) types(LeiXing)
        WHERE NOT EXISTS (
            SELECT 1 FROM dbo.DianQuanXian existing
            WHERE existing.Dian = stores.Dian
              AND LTRIM(RTRIM(existing.YunYing)) = members.YunYing
              AND existing.LeiXing = types.LeiXing
        )
    )
        THROW 51003, N'Incomplete store permissions; migration rolled back.', 1;

    COMMIT TRANSACTION;
    SELECT @Inserted AS InsertedPermissionRows,
           @FeatureUpdates AS UpdatedFeatureRows,
           (SELECT COUNT(*) FROM @Members) AS MemberCount,
           (SELECT COUNT(*) FROM @Stores) AS StoreCount;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
