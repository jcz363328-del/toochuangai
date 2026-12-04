-- Open the three replenishment platforms to every authenticated employee.
-- Shop visibility and write access continue to come from DianQuanXian.
SET XACT_ABORT ON;
SET NOCOUNT ON;
SET LOCK_TIMEOUT 10000;

BEGIN TRY
    BEGIN TRANSACTION;

    IF (SELECT COUNT(DISTINCT LTRIM(RTRIM(GongNeng))) FROM dbo.quanxian
        WHERE LTRIM(RTRIM(GongNeng)) IN
          (N'daily_replenishment_operation', N'daily_replenishment_tiktok', N'walmart_replenishment')) <> 3
        THROW 51000, N'Replenishment permission rows are missing; no permissions changed.', 1;

    UPDATE dbo.quanxian
       SET BuMen=N'all', FuJiGongNeng=N'', QiYong=1, GengXinShiJian=SYSDATETIME()
     WHERE LTRIM(RTRIM(GongNeng)) IN
       (N'daily_replenishment_operation', N'daily_replenishment_tiktok', N'walmart_replenishment');

    -- A public child would otherwise make its unrelated parent workspace visible.
    -- Keep these permissions independent of the AI and content factory menus.
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
