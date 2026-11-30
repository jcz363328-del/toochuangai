IF OBJECT_ID(N'dbo.LiuHeng', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.LiuHeng (
        ID BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        OperationID VARCHAR(36) NOT NULL,
        [LineNo] INT NOT NULL,
        OperationAt DATETIME2(3) NOT NULL,
        CompletedAt DATETIME2(3) NULL,
        Module NVARCHAR(64) NOT NULL,
        Action NVARCHAR(64) NOT NULL,
        UserID NVARCHAR(128) NOT NULL,
        UserName NVARCHAR(128) NOT NULL,
        SourceSKU NVARCHAR(255) NOT NULL,
        SKU NVARCHAR(255) NOT NULL,
        Store NVARCHAR(128) NOT NULL,
        Purchaser NVARCHAR(128) NOT NULL,
        Quantity BIGINT NOT NULL,
        Warehouse NVARCHAR(128) NOT NULL,
        Status VARCHAR(20) NOT NULL,
        Reused BIT NOT NULL DEFAULT 0,
        FileName NVARCHAR(260) NULL,
        SnapshotName NVARCHAR(260) NULL,
        ResultMessage NVARCHAR(2000) NULL,
        RemoteResult NVARCHAR(MAX) NULL,
        CONSTRAINT UQ_LiuHeng_Operation_Line UNIQUE (OperationID, [LineNo]),
        CONSTRAINT CK_LiuHeng_Quantity CHECK (Quantity > 0),
        CONSTRAINT CK_LiuHeng_Status CHECK (Status IN ('pending','success','failed','uncertain'))
    );
    CREATE INDEX IX_LiuHeng_User_Time ON dbo.LiuHeng(UserID, OperationAt DESC);
    CREATE INDEX IX_LiuHeng_SKU_Time ON dbo.LiuHeng(SKU, OperationAt DESC);
END;
