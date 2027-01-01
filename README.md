# Snap.Server
Snap.Hutao新后端API

## 部署方法

> **资源和环境要求**  
> 服务器硬件：
> 最低1核CPU，1GB内存
>
> 运行环境：  
> `Windows10`及以上、`Windows Server 2019`及以上、`Linux`  
> `Python3.12`及以上  
> `MongoDB`

### 在服务器生成RSA密钥

执行以下代码在根目录生成密钥：
```python
from Crypto.PublicKey import RSA

# 生成 2048 位 RSA 密钥对
key = RSA.generate(2048)

private_key = key.export_key()
public_key = key.publickey().export_key()

with open("private.pem", "wb") as f:
    f.write(private_key)

with open("public.pem", "wb") as f:
    f.write(public_key)

print("Keys generated.")

```

**确保客户端的公钥和生成的相同，否则将无法使用账户功能**

### 创建配置文件

创建`config.json`文件，示例内容如下：

```json
{
  "SECRET_KEY": "jwt_secret_key",
  "MONGO_URI": "mongodb+srv://wdgwdg889_db_user:xxxxxx@cluster0.eplrcvl.mongodb.net/?appName=Cluster0",
  "TIMEZONE": "Asia/Shanghai",
  "ISTEST_MODE": false,
  "SERVER": {
    "HOST": "0.0.0.0",
    "PORT": 5222,
    "DEBUG": false
  },
  "JWT": {
    "ALGORITHM": "HS256",
    "EXPIRATION_HOURS": 24
  },
  "EMAIL": {
    "PROVIDER": "resend",
    "FROM_EMAIL": "no-reply@example.com",
    "REPLY_TO": "support@example.com",
    "RESEND_API_KEY": "re_xxxxxxxxx",
    "GMAIL_USER": "",
    "APP_PASSWORD": "",
    "APP_NAME": "WDG Snap Hutao",
    "OFFICIAL_WEBSITE": "https://htserver.wdg.cloudns.ch/",
    "SUBJECT": "WDG Snap Hutao 验证码"
  },
  "RSA": {
    "PRIVATE_KEY_FILE": "private.pem",
    "PUBLIC_KEY_FILE": "public.pem"
  },
  "VERIFICATION_CODE": {
    "EXPIRE_MINUTES": 10
  },
  "LOGGING": {
    "LEVEL": "DEBUG",
    "FORMAT": ""
  }
}
```

参数说明：

> `EMAIL.PROVIDER` 设置为 `resend` 后，现有的验证码接口会自动通过 Resend 发送邮件；若设置为 `gmail`，则继续使用原有 Gmail SMTP 方式。
>
> 使用 Resend 前，请先在 Resend 控制台验证发信域名，并将 `EMAIL.FROM_EMAIL` 配置为该域名下的邮箱地址。

| 参数 | 说明 |
|------|------|
| SECRET_KEY | 用于JWT签名的密钥，请设置为复杂字符串 |
| MONGO_URI | MongoDB连接字符串 |
| TIMEZONE | 服务器时区 |
| ISTEST_MODE | 是否启用测试模式,测试模式下部分功能将返回默认值，不连接数据库 |
| SERVER.HOST | 服务器监听地址 |
| SERVER.PORT | 服务器监听端口 |
| SERVER.DEBUG | 是否启用Flask的调试模式 |
| JWT.ALGORITHM | JWT签名算法 |
| JWT.EXPIRATION_HOURS | JWT过期时间（小时） |
| EMAIL.PROVIDER | 邮件服务提供商，可选值为 `gmail` 或 `resend` |
| EMAIL.FROM_EMAIL | 发件人邮箱，使用 Resend 时必须为已验证域名下的完整邮箱地址，例如 `no-reply@example.com`，不能只填域名 |
| EMAIL.REPLY_TO | 回复邮箱，可选 |
| EMAIL.RESEND_API_KEY | Resend API Key，使用 Resend 发送时必填 |
| EMAIL.GMAIL_USER | 用于发送验证邮件的 Gmail 账号，使用 Gmail 发送时必填 |
| EMAIL.APP_PASSWORD | Gmail 应用专用密码，使用 Gmail 发送时必填 |
| EMAIL.APP_NAME | 应用名称，用于邮件显示 |
| EMAIL.OFFICIAL_WEBSITE | 官方网站地址，用于邮件中的链接 |
| EMAIL.SUBJECT | 验证邮件的主题 |
| RSA.PRIVATE_KEY_FILE | RSA私钥文件路径 |
| RSA.PUBLIC_KEY_FILE | RSA公钥文件路径 |
| METADATA.DATA_DIR | 元数据状态、Git 缓存和 ZIP 包的目录，默认是项目根目录下的 `metadata-data` |
| VERIFICATION_CODE.EXPIRE_MINUTES | 验证码过期时间（分钟） |
| LOGGING.LEVEL | 日志记录级别，生产环境建议设置为INFO |
| LOGGING.FORMAT | 日志记录格式 |

### 开发环境启动方法

确保已安装依赖：
```
pip install -r requirements.txt
```
运行Flask应用：
```
python app.py
```

### 生产环境启动方法

建议使用Gunicorn部署：
```
pip install -r requirements.txt && python -m gunicorn run:app --bind 0.0.0.0:5222 --workers 4 --threads 2 --access-logfile - --error-logfile -
```

请根据服务器性能调整`--workers`和`--threads`参数。

### 发布元数据

在服务器安装 Git，并确保运行服务的账户可以在 `METADATA.DATA_DIR` 写入文件。同一套 API 的各个进程需要使用同一个持久化目录，文件锁用于避免重复同步。元数据配置存放在该目录的状态文件中。

拥有运维权限的账号可以在「系统管理 → 元数据管理」设置 Git 地址、分支、同步间隔和缓存时间，也可以手动发起同步。仓库须包含客户端使用的 `Genshin/<语言>/` 目录。同步成功后，相同提交会复用现有 ZIP，同步失败时继续提供上次发布的版本。

- `GET /metadata/latest` 返回 Git 提交版本、ZIP 下载地址、SHA-256、大小和发布时间，支持按后台设置短期缓存。
- `GET /metadata/zip/<sha256>.zip` 提供带 ETag 的 ZIP，URL 按内容哈希区分，可长期缓存。
- `GET /metadata/gacha-items` 提供网页祈愿记录使用的物品 JSON。每次同步从同一份 ZIP 生成，默认选用简体中文，缺少时使用可用语言。服务启动后会为已有 ZIP 补生成。
- 配置 CDN 时，将 ZIP 下载地址前缀指向 CDN 上代理 `/metadata/zip/` 的目录，例如 `https://cdn.example.com/api/metadata/zip`。留空时客户端通过当前 API 下载。反向代理需公开上述路径，并保留 ZIP 的 Range 请求与 206 响应。
- 运维可在元数据管理页修改客户端的公开 Git 镜像。发布设置中的 Git 源也参与客户端回退。原有 MongoDB 镜像无需迁移。

用户管理需要同时具备运维和开发者权限。新增或修改账号时，服务使用邮箱作为登录名。部署时服务会尝试建立邮箱唯一索引，已有重复邮箱或冲突索引需要在 MongoDB 中处理。

### 图片资源与元数据编辑

更新后端依赖 `python -m pip install -r requirements.txt`，在 Web 项目运行 `npm ci` 和 `npm run build`，部署前端产物并重启 API。开发者可从控制台直接进入「图片资源」和「元数据编辑」。双权限指账号同时具有 `IsLicensedDeveloper` 和 `IsMaintainer`。所有 `/web-api/workspace/` 接口均需登录，包括下载和预览。

在反向代理上为该路径保留 Authorization 请求头，允许上传并为首次导入和打包留出足够的超时。单次请求上限为 128 MiB，包含上传表单开销。所有 API 进程须共用支持文件锁和 SQLite 事务的持久化目录。请勿把整个 `METADATA.DATA_DIR` 直接映射到公开静态站点。

#### 图片资源

导入日志后，图片列表按资源目录与文件名匹配元数据，显示角色、物品、怪物、武器、技能、名片等资源的说明，也支持按名称搜索。列表优先使用简体中文。若自动发布区有更新，先匹配最新发布包，再匹配编辑区已审核版本。未匹配的路径仍可上传。说明随列表刷新重新匹配，不写入图片 ZIP。

- 双权限用户导入访问日志。每份日志独立统计，去掉查询参数并解码路径，同一 `/static/` 图片出现至少 4 次 404 即进入当前项目。导入会合并已有条目并保留已上传的图片，原始日志不归档。
- 「清除未上传条目」会删除当前项目全部空条目，包括筛选范围外的条目。仅双权限用户可执行。确认期间有其他人上传或修改时，服务会拒绝本次清除并提示刷新。
- 开发者可向空条目上传图片。服务核对图片格式和目标扩展名，支持 PNG、JPEG、WebP、GIF、BMP、ICO、AVIF，单张最多 16 MiB、3200 万像素。双权限用户可添加、改名、替换、清空和删除条目。
- 非空项目全部补齐后，双权限用户可打包并开始下一轮。归档保留 `static/...` 层级，可在项目页面重新下载。项目文件和归档位于 `METADATA.DATA_DIR/images/`，归档由运维按需清理。

#### 元数据编辑

在可视化编辑器中，整数 ID 旁会显示匹配的类别和名称。编辑数字时可按 ID 前缀或名称选择候选项。在「JSON 对比」右侧或可视化编辑器的对象、数组中，直接在值的位置输入名称片段（不加引号），例如 `"ItemId": 原石`，选择候选项后名称会替换为整数 ID。字符串和字段名不触发名称反查。Monaco 也支持输入整数时补全、Ctrl+Space 手动触发和悬停查看名称。

候选来自当前编辑区已审核数据，优先使用文件对应语言。不同记录可能同名，同一 ID 也可以属于多个类别，请根据字段用途确认类别和 ID。历史对比中的名称提示也引用当前索引，原始快照保持不变。

- 首次打开时从已发布的 ZIP 初始化。没有已发布包时可直接新建文件。编辑区和审核快照存放在 `METADATA.DATA_DIR/editor/editor.sqlite`，应纳入备份。自动同步只更新发布区，审核通过只更新编辑区。
- 「新建文件」可选空白 JSON 或角色数据模板。填写语言和角色 ID 后，模板在 `Genshin/<语言>/Avatar/<角色 ID>.json` 下生成草稿。提交前需替换占位数据。可视化编辑和对比按文件类型和对象路径显示字段说明，支持搜索当前层级的说明文字。
- 可视化编辑数组时，可点「追加元素」或在目标行点「在前插入」。在武器、成就、材料、怪物等文件及角色技能等嵌套数组中，选择「对象」后可填入对应结构的模板。请先核对占位 ID、数值、时间和资源名，再点「应用」。模板不会复制已有记录的内容。
- 可视化对比按唯一标识或相同内容对齐数组，插入、删除导致的索引变化不会单独标为移动。「仅差异」可查看实际增删、修改和顺序变化。若多条记录完全相同，显示位置以可匹配的相邻记录为准。
- 有开发者权限的用户可以查看提交人和审核人的完整用户名（通常为邮箱）。旧提交记录按账号 ID 补全，旧审核记录仅在缩写能唯一匹配时补全。无法匹配的记录保留原有显示。
- 提交审核或另存为新变更时，可填写最多 4000 字的变更描述。所有开发者都可以在「变更与审核」中搜索描述，打开对比查看全文。冲突对比可同时查看双方的描述。描述与审核意见分别保存，重新计算差异和审核不会改写描述。旧记录默认无描述。
- 选择语言和文件，使用可视化编辑、导入 JSON 或 Monaco 双栏对比。单个 JSON 文件最多 64 MiB。字段提示根据打开的文件内容推断。提交后在「变更与审核」查看待审稿，勾选「仅冲突」可指定两位开发者。右侧可载入不同版本并按字段还原，开发者可另存为新变更，双权限用户可调整后通过或丢弃，并填写审核意见。
- 自动同步出现新包后，双权限用户可手动覆盖编辑区。建议事先打包备份。系统用提交时基准、提交原稿和最新文件重新合并待审稿。对象按字段比较，具有唯一 Id、id 或 ID 的数组按标识比较，其余等长数组按索引比较。无法自动合并的位置保留提交方内容，须人工确认。通过和丢弃的记录保留审核当时的基准、待审稿、最终结果和审核意见。
- 开发者点击「打包并下载 ZIP」会创建后台任务，打包整个编辑区的已审核版本，包含所有语言和非 JSON 附件。服务会合并同一修订正在排队或执行的任务。任务开始时如果修订已变化，请刷新后重新打包。打包过程中可继续编辑和审核，同一标签页刷新后会恢复查询并在完成时自动下载。
- `POST /web-api/workspace/metadata/exports` 返回 HTTP 202 和任务 ID。通过 `GET /web-api/workspace/metadata/exports/<id>/status` 查询排队、执行、完成或失败状态。完成后使用返回的 token 访问 `GET /web-api/workspace/metadata/exports/<token>`。请同时更新前端和后端并重启 API。
- 导出任务保存在 `METADATA.DATA_DIR/editor/exports/jobs.sqlite`，由 API 后台线程通过文件锁串行处理。服务重启后会重新执行中断的任务。临时 ZIP 从打包完成起有效 24 小时，过期立即禁止下载。后台启动时及空闲期间每分钟清理过期导出包和任务记录。自动同步发布包和图片项目归档独立保留。
- 升级后首次访问编辑区会按新的数组合并规则重算待审差异和冲突，保留已通过和已丢弃的历史快照。

在已配置本地 `config.json` 的后端目录运行 `python -m unittest discover -s tests -v` 验证工作区。测试使用临时文件和模拟用户，无需连接生产数据库。

### API文档和官方开放平台

**API文档可以在该地址访问：**

https://rdgm3wrj7r.apifox.cn/

> 项目官方API和文件资源服务、仓库镜像为各开源项目免费提供

本项目官方API地址：https://htserver.wdg12.work/api/



我们的项目官方服务采用多台服务器，其中日本的主服务器用来提供所有基础服务，甘肃的自建服务器提供加速和负载均衡，以确保服务稳定

元数据仓库镜像可以随时调用获取元数据仓库API`/git-repository/all`得到  
由于Git仓库几乎无法被CDN缓存，频繁拉取镜像仓库会对服务器造成压力，请各位在使用量较大的情况下自建仓库镜像


### 注意事项

在轻量使用的场景下，可以直接使用MongoDB Atlas的免费套餐，但在高并发场景下，建议使用自建MongoDB服务器以获得更好的性能和稳定性。

新MongoDB数据库会在写入数据时自动创建，无需手动创建数据库和集合。
