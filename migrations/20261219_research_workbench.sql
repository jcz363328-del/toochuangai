-- 用户洞察工作台，SQL Server 2016+。在目标业务库执行整批脚本。
-- 仅创建缺失的表、索引及内置字典项。发现同名表结构不兼容时回滚。
SET NOCOUNT ON;
SET XACT_ABORT ON;
BEGIN TRY
 BEGIN TRANSACTION;
 DECLARE @lock int;
 EXEC @lock=sys.sp_getapplock @Resource=N'research_workbench_schema_v1', @LockMode='Exclusive', @LockTimeout=10000;
 IF @lock<0 THROW 51000, N'未取得用研迁移锁', 1;
 DECLARE @docs TABLE(t sysname, c sysname, d nvarchar(1000), PRIMARY KEY(t,c));

 -- 调研台账。问卷和深访共用一条项目记录，按提报部门控制可见范围。
 IF OBJECT_ID(N'dbo.research_projects',N'U') IS NULL
 BEGIN
  CREATE TABLE dbo.research_projects (
    id char(32) NOT NULL PRIMARY KEY,
    request_key char(64) NOT NULL UNIQUE,
    title nvarchar(160) NOT NULL,
    details nvarchar(4000) NOT NULL,
    kind nvarchar(8) NOT NULL CHECK(kind IN (N'问卷',N'深访')),
    department nvarchar(80) NOT NULL,
    department_id nvarchar(128) NOT NULL,
    created_by nvarchar(128) NOT NULL,
    budget decimal(15,2) NOT NULL CHECK(budget>=0),
    currency char(3) NOT NULL,
    target_count int NOT NULL CHECK(target_count>0),
    audience nvarchar(500) NULL,
    due_date date NULL,
    file_name nvarchar(255) NULL,
    file_cipher varbinary(max) NULL,
    status varchar(12) NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','active','done')),
    owner_id nvarchar(128) NULL,
    received_count int NOT NULL DEFAULT 0 CHECK(received_count>=0),
    valid_count int NOT NULL DEFAULT 0 CHECK(valid_count>=0),
    source_url nvarchar(1000) NULL,
    conclusion nvarchar(max) NULL,
    notice_status varchar(12) NOT NULL DEFAULT 'pending' CHECK(notice_status IN ('pending','sending','sent','failed')),
    notice_at datetime2(0) NULL,
    created_at datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
    updated_at datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
    completed_at datetime2(0) NULL,
    CHECK(valid_count<=received_count),
    CHECK(kind<>N'问卷' OR (file_name IS NOT NULL AND file_cipher IS NOT NULL)),
    CHECK((status='done' AND completed_at IS NOT NULL AND conclusion IS NOT NULL) OR (status<>'done' AND completed_at IS NULL))
  );
 END;
 INSERT @docs(t,c,d) VALUES
    (N'research_projects',N'',N'调研台账。问卷和深访共用一条项目记录，按提报部门控制可见范围。'),
    (N'research_projects',N'id',N'内部项目编号，服务端生成的 UUID 去掉连接符。'),
    (N'research_projects',N'request_key',N'提报人和客户端提交编号的摘要，用于网络重试去重。'),
    (N'research_projects',N'title',N'需求名称，用于台账搜索和相似项目推荐。'),
    (N'research_projects',N'details',N'需求内容，要解决的业务问题和研究背景，不填写个人联系方式。'),
    (N'research_projects',N'kind',N'调研形式，问卷须附题目文件，深访可附访谈提纲。'),
    (N'research_projects',N'department',N'从本人组织架构解析的业务归属，决定项目、结果及衍生字段的可见权限。'),
    (N'research_projects',N'department_id',N'提报时飞书部门标识，保留原部门以便日后核对组织调整。'),
    (N'research_projects',N'created_by',N'需求提交人的飞书用户标识，由登录态取得。'),
    (N'research_projects',N'budget',N'预计费用总额，单位由 currency 指定，零表示无预算支出。'),
    (N'research_projects',N'currency',N'预算币种代码，例如 CNY 或 USD。'),
    (N'research_projects',N'target_count',N'目标有效答卷份数或计划完成访谈场次，作为进度分母。'),
    (N'research_projects',N'audience',N'期望接触的目标人群描述，空值表示提报时未指定。'),
    (N'research_projects',N'due_date',N'北京时间计划交付日，过当日未完成则提示超期，空值表示待排期。'),
    (N'research_projects',N'file_name',N'题目或提纲附件原文件名，仅用于授权下载，不作为文件路径。'),
    (N'research_projects',N'file_cipher',N'加密后的问卷问题文件或访谈提纲原件，深访可为空。'),
    (N'research_projects',N'status',N'queued 排队中、active 进行中、done 已完成，仅用户部可以接单和结项。'),
    (N'research_projects',N'owner_id',N'用户部接单人的飞书标识，尚未接单时为空。'),
    (N'research_projects',N'received_count',N'最近确认的累计回收量，包括未判定有效的答卷或已进行的访谈。'),
    (N'research_projects',N'valid_count',N'最近确认的有效答卷或完成访谈场次，不可超过累计回收量。'),
    (N'research_projects',N'source_url',N'用户部绑定的飞书多维表格结果表地址，定时任务仅读取该表的记录数。'),
    (N'research_projects',N'conclusion',N'结项时用户部审核的业务结论、适用人群与局限，可供有权人员问答检索。'),
    (N'research_projects',N'notice_status',N'提报提醒投递状态，pending 待发、sending 发送中、sent 已发送、failed 待重试。'),
    (N'research_projects',N'notice_at',N'最近一次通知尝试时间，UTC，超时可重试且复用同一消息去重标识。'),
    (N'research_projects',N'created_at',N'需求进入排队的 UTC 时间。'),
    (N'research_projects',N'updated_at',N'最近一次业务变更或进度同步的 UTC 时间。'),
    (N'research_projects',N'completed_at',N'用户部确认完成的 UTC 时间，未完成时为空。');
 IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.research_projects') AND name=N'IX_research_project_ledger')
  CREATE INDEX IX_research_project_ledger ON dbo.research_projects(department,status,created_at DESC);
 IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.research_projects') AND name=N'IX_research_project_notify')
  CREATE INDEX IX_research_project_notify ON dbo.research_projects(notice_status,notice_at);

 -- 用户档案。一个自然人一条有效档案，合并后保留原编号和操作轨迹。
 IF OBJECT_ID(N'dbo.research_users',N'U') IS NULL
 BEGIN
  CREATE TABLE dbo.research_users (
    id char(32) NOT NULL PRIMARY KEY,
    profile_cipher varbinary(max) NOT NULL,
    merged_into char(32) NULL REFERENCES dbo.research_users(id),
    merged_at datetime2(0) NULL,
    merged_by nvarchar(128) NULL,
    created_by nvarchar(128) NOT NULL,
    created_at datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
    updated_at datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
    revision int NOT NULL DEFAULT 1 CHECK(revision>0),
    CHECK(merged_into IS NULL OR merged_into<>id)
  );
 END;
 INSERT @docs(t,c,d) VALUES
    (N'research_users',N'',N'用户档案。一个自然人一条有效档案，合并后保留原编号和操作轨迹。'),
    (N'research_users',N'id',N'匿名用户编号，内部 UUID，不使用手机号或平台账号作为主键。'),
    (N'research_users',N'profile_cipher',N'加密 JSON，按稳定字段编码保存非空值、来源项目及修改记录，按来源和字段权限过滤后展示。'),
    (N'research_users',N'merged_into',N'合并后的主档案编号，非空表示此档案已停用，历史资料保留。'),
    (N'research_users',N'merged_at',N'档案人工合并的 UTC 时间，未合并时为空。'),
    (N'research_users',N'merged_by',N'确认合并的用户部经办人飞书标识。'),
    (N'research_users',N'created_by',N'首次登记、导入或通过问卷创建档案的经办人飞书标识。'),
    (N'research_users',N'created_at',N'首次建档的 UTC 时间。'),
    (N'research_users',N'updated_at',N'最近一次画像、账号或合并操作的 UTC 时间。'),
    (N'research_users',N'revision',N'并发编辑版本号，每次写入递增，防止旧页面覆盖新资料。');
 IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.research_users') AND name=N'IX_research_user_active')
  CREATE INDEX IX_research_user_active ON dbo.research_users(merged_into,updated_at DESC);

 -- 用户身份索引。区分平台保留多个账号，明文仅由授权用户部经办人解密。
 IF OBJECT_ID(N'dbo.research_user_accounts',N'U') IS NULL
 BEGIN
  CREATE TABLE dbo.research_user_accounts (
    id char(32) NOT NULL PRIMARY KEY,
    user_id char(32) NOT NULL REFERENCES dbo.research_users(id),
    platform varchar(16) NOT NULL CHECK(platform IN ('instagram','tiktok','whatsapp','email','legacy')),
    lookup_key char(64) NOT NULL,
    value_cipher varbinary(max) NOT NULL,
    project_id char(32) NULL REFERENCES dbo.research_projects(id),
    created_at datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
    UNIQUE(platform,lookup_key)
  );
 END;
 INSERT @docs(t,c,d) VALUES
    (N'research_user_accounts',N'',N'用户身份索引。区分平台保留多个账号，明文仅由授权用户部经办人解密。'),
    (N'research_user_accounts',N'id',N'身份记录内部编号，每个有效平台账号一条。'),
    (N'research_user_accounts',N'user_id',N'当前所属用户档案编号，人工合并时改挂主档案。'),
    (N'research_user_accounts',N'platform',N'匹配命名空间，分别为 Instagram、TikTok、WhatsApp、邮箱或历史表记录编号。'),
    (N'research_user_accounts',N'lookup_key',N'平台与规范化账号的带密钥摘要，仅供同平台等值匹配，不保存明文。'),
    (N'research_user_accounts',N'value_cipher',N'加密的原始账号或源表编号，保留原始写法用于人工复核。'),
    (N'research_user_accounts',N'project_id',N'首次获得该账号的项目，手工录入或历史导入为空。'),
    (N'research_user_accounts',N'created_at',N'首次关联此账号的 UTC 时间。');
 IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.research_user_accounts') AND name=N'IX_research_account_user')
  CREATE INDEX IX_research_account_user ON dbo.research_user_accounts(user_id);

 -- 画像字段及标签字典。内置首表定义和自定义标签共用稳定编码，支持题意映射。
 IF OBJECT_ID(N'dbo.research_tags',N'U') IS NULL
 BEGIN
  CREATE TABLE dbo.research_tags (
    code varchar(40) NOT NULL PRIMARY KEY,
    label nvarchar(128) NOT NULL UNIQUE,
    section_name nvarchar(64) NOT NULL,
    value_kind nvarchar(40) NOT NULL,
    is_private bit NOT NULL,
    is_builtin bit NOT NULL,
    options_json nvarchar(max) NOT NULL DEFAULT N'[]' CHECK(ISJSON(options_json)=1),
    aliases_json nvarchar(max) NOT NULL DEFAULT N'[]' CHECK(ISJSON(aliases_json)=1),
    description nvarchar(500) NOT NULL,
    sort_order int NOT NULL,
    updated_by nvarchar(128) NOT NULL,
    updated_at datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME()
  );
 END;
 INSERT @docs(t,c,d) VALUES
    (N'research_tags',N'',N'画像字段及标签字典。内置首表定义和自定义标签共用稳定编码，支持题意映射。'),
    (N'research_tags',N'code',N'稳定字段编码，内置采用首表列字母，自定义采用独立编号，改名不改变引用。'),
    (N'research_tags',N'label',N'档案卡片展示的字段或标签名称，名称不能重复。'),
    (N'research_tags',N'section_name',N'所属展示分区，分区内没有有权查看的非空值时隐藏。'),
    (N'research_tags',N'value_kind',N'字段含义及格式分类，例如平台账号、多值选项或自定义标签。'),
    (N'research_tags',N'is_private',N'1 表示仅用户部可见，0 表示仍须按项目来源过滤，保密等级不可通过改名降低。'),
    (N'research_tags',N'is_builtin',N'1 为历史表固定字段，禁止改写编码或删除，0 为用户部新增标签。'),
    (N'research_tags',N'options_json',N'JSON 字符串数组，字段可用选项，空数组表示未设置枚举。'),
    (N'research_tags',N'aliases_json',N'已确认等价问法或表头的 JSON 数组，匹配不唯一时保留原题待人工确认。'),
    (N'research_tags',N'description',N'业务含义、填写要求、单位与映射注意事项。'),
    (N'research_tags',N'sort_order',N'分区内的展示次序，内置字段采用原表列序。'),
    (N'research_tags',N'updated_by',N'最近维护字典的飞书用户标识，初始字段为 migration。'),
    (N'research_tags',N'updated_at',N'字段定义最近变更的 UTC 时间。');

 -- 问卷答卷与深访记录。无联系方式可匿名统计，含糊题目保留原始问答供用户部复核。
 IF OBJECT_ID(N'dbo.research_responses',N'U') IS NULL
 BEGIN
  CREATE TABLE dbo.research_responses (
    id char(32) NOT NULL PRIMARY KEY,
    project_id char(32) NOT NULL REFERENCES dbo.research_projects(id),
    user_id char(32) NULL REFERENCES dbo.research_users(id),
    source_key char(64) NOT NULL,
    answers_cipher varbinary(max) NOT NULL,
    review_cipher varbinary(max) NOT NULL,
    match_status varchar(12) NOT NULL CHECK(match_status IN ('matched','created','anonymous','conflict')),
    pending_count int NOT NULL DEFAULT 0 CHECK(pending_count>=0),
    created_by nvarchar(128) NOT NULL,
    created_at datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
    updated_at datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
    UNIQUE(project_id,source_key),
    CHECK((match_status IN ('matched','created') AND user_id IS NOT NULL) OR (match_status IN ('anonymous','conflict') AND user_id IS NULL))
  );
 END;
 INSERT @docs(t,c,d) VALUES
    (N'research_responses',N'',N'问卷答卷与深访记录。无联系方式可匿名统计，含糊题目保留原始问答供用户部复核。'),
    (N'research_responses',N'id',N'内部答卷或访谈记录编号。'),
    (N'research_responses',N'project_id',N'所属调研项目编号，决定该记录的汇总统计与访问权限。'),
    (N'research_responses',N'user_id',N'已匹配用户档案，匿名或身份冲突尚未处理时为空。'),
    (N'research_responses',N'source_key',N'外部答卷编号或导入文件摘要与行号的摘要，同一项目重复导入时去重。'),
    (N'research_responses',N'answers_cipher',N'原始问题、答案与联系方式组成的加密 JSON，禁止直接进入通用搜索及模型。'),
    (N'research_responses',N'review_cipher',N'加密 JSON，保存待确认原题、已映射字段、忽略项以及确认人和时间。'),
    (N'research_responses',N'match_status',N'matched 补充既有档案、created 新建档案、anonymous 匿名统计、conflict 身份待核。'),
    (N'research_responses',N'pending_count',N'尚未处理的画像题目数，身份冲突另按匹配状态提示。'),
    (N'research_responses',N'created_by',N'本次答卷或访谈导入经办人的飞书标识。'),
    (N'research_responses',N'created_at',N'原始记录首次进入项目的 UTC 时间。'),
    (N'research_responses',N'updated_at',N'最近一次人工复核或档案合并的 UTC 时间。');
 IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.research_responses') AND name=N'IX_research_response_user')
  CREATE INDEX IX_research_response_user ON dbo.research_responses(user_id,created_at DESC);
 IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.research_responses') AND name=N'IX_research_response_review')
  CREATE INDEX IX_research_response_review ON dbo.research_responses(project_id,match_status,pending_count);

 -- 项目进度快照。每次接单、手动更新、结果导入、同步或结项新增一条，用于比较收集速度。
 IF OBJECT_ID(N'dbo.research_progress',N'U') IS NULL
 BEGIN
  CREATE TABLE dbo.research_progress (
    id bigint IDENTITY(1,1) NOT NULL PRIMARY KEY,
    project_id char(32) NOT NULL REFERENCES dbo.research_projects(id),
    event_type varchar(16) NOT NULL CHECK(event_type IN ('start','manual','import','sync','sync_error','finish')),
    received_count int NOT NULL CHECK(received_count>=0),
    valid_count int NOT NULL CHECK(valid_count>=0),
    note nvarchar(500) NULL,
    actor nvarchar(128) NOT NULL,
    recorded_at datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
    CHECK(valid_count<=received_count)
  );
 END;
 INSERT @docs(t,c,d) VALUES
    (N'research_progress',N'',N'项目进度快照。每次接单、手动更新、结果导入、同步或结项新增一条，用于比较收集速度。'),
    (N'research_progress',N'id',N'自增快照序号，同一秒内按此序号区分采集先后。'),
    (N'research_progress',N'project_id',N'进度所属项目，按此编号回看历次变化。'),
    (N'research_progress',N'event_type',N'start 接单、manual 手动、import 导入、sync 同步成功、sync_error 同步失败、finish 结项。'),
    (N'research_progress',N'received_count',N'快照时累计回收总数，失败时保留上次成功值。'),
    (N'research_progress',N'valid_count',N'快照时确认有效的份数或场次，平台只提供总量时沿用人工核定值。'),
    (N'research_progress',N'note',N'进度说明或脱敏后的同步失败原因，禁止包含账号、密钥和原始答卷。'),
    (N'research_progress',N'actor',N'操作人的飞书标识或定时同步服务名。'),
    (N'research_progress',N'recorded_at',N'本次快照的 UTC 记录时间，供超期、停滞与降速判断使用。');
 IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID(N'dbo.research_progress') AND name=N'IX_research_progress_recent')
  CREATE INDEX IX_research_progress_recent ON dbo.research_progress(project_id,recorded_at DESC,id DESC);

 -- 不覆盖运营人员已调整的选项或题目别名。
 INSERT dbo.research_tags(code,label,section_name,value_kind,is_private,is_builtin,aliases_json,description,sort_order,updated_by)
 SELECT v.code,v.label,v.section_name,v.value_kind,v.is_private,1,v.aliases_json,v.description,v.sort_order,N'migration'
 FROM (VALUES
    (N'A',N'用户记录ID',N'基础信息',N'标识',1,N'[]',N'原始记录 ID 与内部用户 ID 分开存储，重导时定位同一行',1),
    (N'B',N'客户名称/昵称',N'基础信息',N'保密文本',1,N'["昵称","客户名称"]',N'支持别名，不用昵称认定同一人',2),
    (N'C',N'Instagram账号',N'基础信息',N'平台账号',1,N'["Instagram","IG","Instagram用户名"]',N'解析 Instagram 个人页或账号，保留原值和规范化键',3),
    (N'D',N'TikTok账号',N'基础信息',N'平台账号',1,N'["TikTok","TikTok用户名"]',N'解析 TikTok 个人页或账号，视频链接需确认作者归属',4),
    (N'E',N'WhatsApp账号',N'基础信息',N'平台账号',1,N'["WhatsApp","WhatsApp号码"]',N'结合国家区号规范化，无法确认区号时待核对',5),
    (N'F',N'邮箱',N'基础信息',N'邮箱',1,N'["Email","邮箱地址","电子邮箱"]',N'支持多邮箱拆分，手动登记查重，问卷仅有邮箱暂不自动关联',6),
    (N'G',N'职业与用户角色',N'基础信息',N'可多值选项',0,N'[]',N'职业和用户角色分别标记，可保留多个角色',7),
    (N'H',N'国家/地区',N'基础信息',N'地区或时区',0,N'["国家","所在国家","所在地区"]',N'规范为国家或地区，保留历史写法',8),
    (N'I',N'州/省',N'基础信息',N'地区或时区',0,N'[]',N'依赖已确认的国家或地区',9),
    (N'J',N'城市',N'基础信息',N'地区或时区',0,N'[]',N'不从地址反推，限制小群体展示',10),
    (N'K',N'时区',N'基础信息',N'地区或时区',0,N'[]',N'记录原始时区，缺地区时不猜测时差',11),
    (N'L',N'详细地址',N'基础信息',N'保密文本',1,N'[]',N'只在用户部受控界面展示，禁止作为模型证据',12),
    (N'M',N'年龄段',N'基础信息',N'区间或度量',0,N'["年龄范围"]',N'保留年龄区间，不从区间推断生日',13),
    (N'N',N'族裔',N'基础信息',N'分级或单选',1,N'[]',N'只用自报信息，默认限制单人明细及小群体筛选',14),
    (N'O',N'肤色',N'基础信息',N'分级或单选',0,N'[]',N'保留自报色号及来源量表，不根据照片推断',15),
    (N'P',N'发色',N'基础信息',N'分级或单选',0,N'[]',N'区分自报发色与假发偏好',16),
    (N'Q',N'眉色',N'基础信息',N'分级或单选',0,N'[]',N'不从发色类推',17),
    (N'R',N'瞳孔颜色',N'基础信息',N'分级或单选',0,N'[]',N'区分自报瞳色与偏好色',18),
    (N'S',N'眼型',N'基础信息',N'分级或单选',0,N'[]',N'保留自报眼型，允许多特征，选项待核对',19),
    (N'T',N'备注',N'基础信息',N'原文与标签',1,N'[]',N'原始备注隔离，脱敏复核后才可展示摘要',20),
    (N'U',N'睫毛类型偏好',N'假睫毛',N'可多值选项',0,N'[]',N'类型与风格分开，如簇毛归类型',21),
    (N'V',N'睫毛风格偏好',N'假睫毛',N'可多值选项',0,N'["你最喜欢哪种假睫毛风格","你偏好的睫毛风格","Which lash style do you prefer","睫毛风格"]',N'简约、自然等同义选项经审核归并',22),
    (N'W',N'睫毛长度偏好（mm）',N'假睫毛',N'区间或度量',0,N'["睫毛长度偏好","喜欢的睫毛长度（mm）"]',N'允许范围和多段，保留单位，不与佩戴时长混用',23),
    (N'X',N'Lash Map',N'假睫毛',N'原文与标签',0,N'[]',N'保留分段和顺序，不按无序标签拆开',24),
    (N'Y',N'睫毛颜色偏好',N'假睫毛',N'可多值选项',0,N'["喜欢的假睫毛颜色","你喜欢什么颜色的假睫毛"]',N'大类颜色，独立于具体色调',25),
    (N'Z',N'睫毛具体色调偏好',N'假睫毛',N'可多值选项',0,N'[]',N'记录细分色调，保留原文',26),
    (N'AA',N'棕毛色调选择',N'假睫毛',N'可多值选项',0,N'[]',N'保留问卷选项版本，不把棕毛选择等同于所有颜色偏好',27),
    (N'AB',N'睫毛选择原因与补充',N'假睫毛',N'原文与标签',0,N'[]',N'保留回答原文与已核对的原因标签',28),
    (N'AC',N'睫毛梗类型偏好',N'假睫毛',N'可多值选项',0,N'[]',N'梗形、梗材质不互相推断',29),
    (N'AD',N'睫毛佩戴频率',N'假睫毛',N'次数及周期',0,N'[]',N'次数与周期成对记录',30),
    (N'AE',N'睫毛佩戴场景',N'假睫毛',N'可多值选项',0,N'[]',N'单独保留产品与场景关系',31),
    (N'AF',N'睫毛单次佩戴时长',N'假睫毛',N'区间或度量',0,N'["单次佩戴时长","你每次佩戴假睫毛多长时间"]',N'单次时长含单位，不与使用年限混用',32),
    (N'AG',N'佩戴熟练度',N'假睫毛',N'分级或单选',0,N'[]',N'自报熟练度，模型推测只作建议',33),
    (N'AH',N'假睫毛使用年限',N'假睫毛',N'区间或度量',0,N'[]',N'用年或月保留原单位',34),
    (N'AI',N'对毛佩戴年限',N'假睫毛',N'区间或度量',0,N'[]',N'仅限对毛品类',35),
    (N'AJ',N'同时使用对毛和簇毛',N'假睫毛',N'分级或单选',0,N'[]',N'是、否与未知分开',36),
    (N'AK',N'单副假睫毛重复使用次数',N'假睫毛',N'计数',0,N'[]',N'按单副计数，不与购买数量合并',37),
    (N'AL',N'佩戴与卸除方式',N'假睫毛',N'原文与标签',0,N'[]',N'佩戴步骤和卸除步骤分别保留',38),
    (N'AM',N'卸除后眼部休息时长',N'假睫毛',N'区间或度量',0,N'[]',N'保留时长与单位',39),
    (N'AN',N'睫毛痛点',N'假睫毛',N'原文与标签',0,N'[]',N'明确问题与模型推断分开',40),
    (N'AO',N'睫毛购买决策因素',N'假睫毛',N'可多值选项',0,N'[]',N'购买决策因素与实际购买行为分开',41),
    (N'AP',N'睫毛购买频率',N'假睫毛',N'次数及周期',0,N'[]',N'次数与周期成对记录',42),
    (N'AQ',N'最近一次购买时间',N'假睫毛',N'日期或时间',0,N'[]',N'允许相对日期，需有答题时间才能换算',43),
    (N'AR',N'常购买渠道',N'假睫毛',N'可多值选项',0,N'[]',N'购买渠道与建联平台分开',44),
    (N'AS',N'常购睫毛品牌',N'假睫毛',N'可多值选项',0,N'[]',N'常购品牌与来源品牌分开',45),
    (N'AT',N'睫毛单品价格与预算',N'假睫毛',N'金额及币种',0,N'[]',N'区分成交价格和预算，保留币种',46),
    (N'AU',N'睫毛胶水品牌与使用记录',N'假睫毛',N'原文与标签',0,N'[]',N'区分胶水品牌、实际使用记录',47),
    (N'AV',N'胶水购买价格',N'假睫毛',N'金额及币种',0,N'[]',N'金额、区间和币种分开',48),
    (N'AW',N'选胶水最看重的因素',N'假睫毛',N'可多值选项',0,N'[]',N'多选与排序题保留选择顺序',49),
    (N'AX',N'胶水理想持粘时长',N'假睫毛',N'区间或度量',0,N'[]',N'期望时长不代表实际表现',50),
    (N'AY',N'妆容风格/偏好',N'美妆及其他品类',N'可多值选项',0,N'[]',N'按妆容场景记录偏好',51),
    (N'AZ',N'化妆频次',N'美妆及其他品类',N'次数及周期',0,N'[]',N'频次含周期',52),
    (N'BA',N'节日妆容偏好',N'美妆及其他品类',N'可多值选项',0,N'[]',N'保留节日与妆容偏好的对应关系',53),
    (N'BB',N'化妆卡点',N'美妆及其他品类',N'原文与标签',0,N'[]',N'保留具体场景和困难',54),
    (N'BC',N'未满足需求',N'美妆及其他品类',N'原文与标签',0,N'[]',N'原话与建议分开',55),
    (N'BD',N'美妆流行趋势观点',N'美妆及其他品类',N'原文与标签',0,N'[]',N'保留回答时间',56),
    (N'BE',N'美妆内容浏览平台',N'美妆及其他品类',N'可多值选项',0,N'[]',N'与购买渠道分开',57),
    (N'BF',N'新产品兴趣度',N'美妆及其他品类',N'分级或单选',0,N'[]',N'绑定具体新品和问卷量表',58),
    (N'BG',N'美妆月预算',N'美妆及其他品类',N'金额及币种',0,N'[]',N'按月计算，不与单次预算合并',59),
    (N'BH',N'平均客单价',N'美妆及其他品类',N'金额及币种',0,N'[]',N'须有币种与统计时间',60),
    (N'BI',N'美妆单次预算',N'美妆及其他品类',N'金额及币种',0,N'[]',N'保留单次预算范围',61),
    (N'BJ',N'搭配购买习惯',N'美妆及其他品类',N'可多值选项',0,N'[]',N'保留搭配关系',62),
    (N'BK',N'促销偏好',N'美妆及其他品类',N'可多值选项',0,N'[]',N'偏好与实际使用分开',63),
    (N'BL',N'品牌认知渠道（用户回答）',N'美妆及其他品类',N'可多值选项',0,N'[]',N'按用户自报，区别于建联入口',64),
    (N'BM',N'新品牌尝试驱动',N'美妆及其他品类',N'可多值选项',0,N'[]',N'不直接推断复购意愿',65),
    (N'BN',N'美妆消费态度',N'美妆及其他品类',N'原文与标签',0,N'[]',N'保留自报量表或原始描述',66),
    (N'BO',N'假发佩戴情况',N'美妆及其他品类',N'分级或单选',0,N'[]',N'佩戴情况与购买意愿分开',67),
    (N'BP',N'假发颜色偏好',N'美妆及其他品类',N'可多值选项',0,N'[]',N'仅限假发品类',68),
    (N'BQ',N'来源品牌',N'用户关系与运营',N'可多值选项',0,N'["来源品牌名称"]',N'品牌筛选默认字段，多个来源保留各自出处',69),
    (N'BR',N'建联平台',N'用户关系与运营',N'可多值选项',0,N'[]',N'建联平台不代替用户账号',70),
    (N'BS',N'建联入口',N'用户关系与运营',N'可多值选项',0,N'[]',N'区分社群、活动等具体入口',71),
    (N'BT',N'用户生命周期阶段',N'用户关系与运营',N'分级或单选',0,N'[]',N'保留起效时间，不凭单份问卷改变阶段',72),
    (N'BU',N'客户归属人',N'用户关系与运营',N'受限关联',1,N'[]',N'匹配内部人员编号，不按同名自动分配',73),
    (N'BV',N'社群名称',N'用户关系与运营',N'受限关联',1,N'[]',N'社群仅作运营关联，不能作为身份凭据',74),
    (N'BW',N'入群时间',N'用户关系与运营',N'日期或时间',0,N'[]',N'按社群分别记录入群时间',75),
    (N'BX',N'最近交流日期',N'用户关系与运营',N'日期或时间',0,N'[]',N'只更新为有效的较晚事件',76),
    (N'BY',N'私信激活日期',N'用户关系与运营',N'日期或时间',0,N'[]',N'保留来源事件',77),
    (N'BZ',N'推荐建联',N'用户关系与运营',N'受限关联',1,N'[]',N'如涉及推荐人信息，仅用户部处理',78),
    (N'CA',N'付费深访意愿',N'用户关系与运营',N'分级或单选',0,N'[]',N'记录意愿时间和适用范围，不据此自动发邀请',79),
    (N'CB',N'用户互动意愿',N'用户关系与运营',N'分级或单选',0,N'[]',N'显式拒绝优先，未填不代表同意',80),
    (N'CC',N'愿意接收的品牌消息类型',N'用户关系与运营',N'可多值选项',0,N'[]',N'按渠道和偏好留存，不视作发送许可',81),
    (N'CD',N'社群期望收获',N'用户关系与运营',N'原文与标签',0,N'[]',N'先脱敏再提炼标签',82),
    (N'CE',N'深访次数',N'用户关系与运营',N'计数',0,N'[]',N'统计已完成深访场次',83),
    (N'CF',N'社群调研参与次数',N'用户关系与运营',N'计数',0,N'[]',N'保留历史累计基准与截止日',84),
    (N'CG',N'新品体验次数',N'用户关系与运营',N'计数',0,N'[]',N'按体验活动记录去重',85),
    (N'CH',N'内容分享次数',N'用户关系与运营',N'计数',0,N'[]',N'按分享事件去重',86),
    (N'CI',N'评价发布次数',N'用户关系与运营',N'计数',0,N'[]',N'按发布事件去重',87),
    (N'CJ',N'社群点赞次数',N'用户关系与运营',N'计数',0,N'[]',N'保留历史快照',88),
    (N'CK',N'社群发言次数',N'用户关系与运营',N'计数',0,N'[]',N'保留历史快照',89),
    (N'CL',N'用户运营等级',N'用户关系与运营',N'分级或单选',0,N'[]',N'记录等级规则版本',90),
    (N'CM',N'总积分',N'用户关系与运营',N'积分',0,N'[]',N'保留历史总分快照，不和分项重复累计',91),
    (N'CN',N'积分专属码',N'用户关系与运营',N'标识',1,N'[]',N'可能关联身份，默认仅用户部可见，不用作公开编号',92),
    (N'CO',N'问卷积分',N'用户关系与运营',N'积分',0,N'[]',N'核对与调研积分是否重叠',93),
    (N'CP',N'调研积分',N'用户关系与运营',N'积分',0,N'[]',N'核对与问卷积分是否重叠',94),
    (N'CQ',N'分享积分',N'用户关系与运营',N'积分',0,N'[]',N'按来源事件去重',95),
    (N'CR',N'产品反馈积分',N'用户关系与运营',N'积分',0,N'[]',N'按来源事件去重',96),
    (N'CS',N'消费积分',N'用户关系与运营',N'积分',0,N'[]',N'按来源事件去重',97)
 ) AS v(code,label,section_name,value_kind,is_private,aliases_json,description,sort_order)
 WHERE NOT EXISTS(SELECT 1 FROM dbo.research_tags r WHERE r.code=v.code);

 -- 表级注释使用 minor_id=0，列级注释使用实际 column_id。先核对双向覆盖再写入扩展属性。
 IF EXISTS(SELECT 1 FROM @docs WHERE c<>N'' AND COLUMNPROPERTY(OBJECT_ID(N'dbo.'+t),c,'ColumnId') IS NULL)
 OR EXISTS(SELECT 1 FROM @docs d JOIN sys.columns s ON s.object_id=OBJECT_ID(N'dbo.'+d.t)
           WHERE d.c=N'' AND NOT EXISTS(SELECT 1 FROM @docs x WHERE x.t=d.t AND x.c=s.name))
  THROW 51001,N'现有列与用研字段说明不一致，迁移已中止',1;

 DECLARE @t sysname,@c sysname,@d nvarchar(1000),@kind sysname,@column sysname,@existing nvarchar(1000);
 DECLARE descriptions CURSOR LOCAL FAST_FORWARD FOR SELECT t,c,d FROM @docs;
 OPEN descriptions;
 FETCH NEXT FROM descriptions INTO @t,@c,@d;
 WHILE @@FETCH_STATUS=0
 BEGIN
  SET @kind=CASE WHEN @c<>N'' THEN N'COLUMN' END;
  SET @column=NULLIF(@c,N'');
  SET @existing=(SELECT CONVERT(nvarchar(1000),value) FROM sys.extended_properties
    WHERE class=1 AND major_id=OBJECT_ID(N'dbo.'+@t) AND minor_id=COALESCE(COLUMNPROPERTY(OBJECT_ID(N'dbo.'+@t),@column,'ColumnId'),0)
    AND name=N'MS_Description');
  IF @existing IS NULL
   EXEC sys.sp_addextendedproperty N'MS_Description',@d,N'SCHEMA',N'dbo',N'TABLE',@t,@kind,@column;
  ELSE IF @existing<>@d
   EXEC sys.sp_updateextendedproperty N'MS_Description',@d,N'SCHEMA',N'dbo',N'TABLE',@t,@kind,@column;
  FETCH NEXT FROM descriptions INTO @t,@c,@d;
 END;
 CLOSE descriptions;
 DEALLOCATE descriptions;
 IF EXISTS(SELECT 1 FROM @docs d WHERE NOT EXISTS (
  SELECT 1 FROM sys.extended_properties p WHERE p.class=1 AND p.major_id=OBJECT_ID(N'dbo.'+d.t)
  AND p.minor_id=COALESCE(COLUMNPROPERTY(OBJECT_ID(N'dbo.'+d.t),NULLIF(d.c,N''),'ColumnId'),0)
  AND p.name=N'MS_Description' AND CONVERT(nvarchar(1000),p.value)=d.d))
  THROW 51002,N'用研数据库注释核验失败',1;
 COMMIT TRANSACTION;
END TRY
BEGIN CATCH
 IF XACT_STATE()<>0 ROLLBACK TRANSACTION;
 THROW;
END CATCH;
