IF OBJECT_ID(N'dbo.caizhuang_diaoyan_suoyin', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.caizhuang_diaoyan_suoyin (
        id VARCHAR(36) NOT NULL PRIMARY KEY,
        json_lujing NVARCHAR(256) NOT NULL UNIQUE,
        tijiao_shijian DATETIME2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
        gengxin_shijian DATETIME2(3) NULL
    );
END;
