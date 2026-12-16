-- 在首次确认导入的事务中执行，也可以由 DBA 提前执行。
IF OBJECT_ID(N'dbo.TK_MCF_ImportBatch', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.TK_MCF_ImportBatch (
        ID BIGINT IDENTITY PRIMARY KEY,
        Dian INT NOT NULL,
        FileName NVARCHAR(255) NOT NULL,
        UserID NVARCHAR(128) NOT NULL,
        DaoRuRen NVARCHAR(128) NOT NULL,
        DaoRuShiJian DATETIME2(0) NOT NULL DEFAULT SYSDATETIME(),
        Total INT NOT NULL, Imported INT NOT NULL, Skipped INT NOT NULL,
        Details NVARCHAR(MAX) NOT NULL,
        UndoneAt DATETIME2(0) NULL
    );
END;

IF OBJECT_ID(N'dbo.TK_MCF_Tracking', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.TK_MCF_Tracking (
        ID BIGINT IDENTITY PRIMARY KEY,
        BatchID BIGINT NOT NULL REFERENCES dbo.TK_MCF_ImportBatch(ID),
        Dian INT NOT NULL,
        FaYangDingDanHao NVARCHAR(50) NOT NULL,
        GenZongHao NVARCHAR(128) NOT NULL,
        FaHuoShiJian DATETIME2(0) NULL,
        GoodsID NVARCHAR(100) NULL,
        SellerName NVARCHAR(200) NULL,
        Replaces BIT NOT NULL,
        IsActive BIT NOT NULL DEFAULT 0
    );
    CREATE UNIQUE INDEX UX_TK_MCF_Package ON dbo.TK_MCF_Tracking
        (Dian, FaYangDingDanHao, GenZongHao) WHERE IsActive = 1;
    CREATE INDEX IX_TK_MCF_Batch ON dbo.TK_MCF_Tracking(BatchID);
    CREATE INDEX IX_TK_MCF_Order ON dbo.TK_MCF_Tracking(FaYangDingDanHao, Dian, BatchID);
END;
