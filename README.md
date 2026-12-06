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

### API文档和官方开放平台

**API文档可以在该地址访问：**

https://rdgm3wrj7r.apifox.cn/

> 项目官方API和文件资源服务、仓库镜像为各开源项目免费提供

本项目官方API地址：https://htserver.wdg.cloudns.ch/api/

<img width="901" height="522" alt="服务拓补结构" src="https://github.com/user-attachments/assets/9cd2f0d5-372e-46b6-b64b-643df661b445" />

我们的项目官方服务采用多台服务器，其中日本的主服务器用来提供所有基础服务，甘肃的自建服务器提供加速和负载均衡，以确保服务稳定

元数据仓库镜像可以随时调用获取元数据仓库API`/git-repository/all`得到  
由于Git仓库几乎无法被CDN缓存，频繁拉取镜像仓库会对服务器造成压力，请各位在使用量较大的情况下自建仓库镜像

甘肃服务器只能使用ipv6访问，同时比较不稳定，只能用于加速，不要将它直接作为主要服务使用

甘肃服务器2为备用服务器，计划在用户量较大时作为API（以负载均衡的方式提供，不在极端情况下不采用）和仓库镜像使用

### 注意事项

在轻量使用的场景下，可以直接使用MongoDB Atlas的免费套餐，但在高并发场景下，建议使用自建MongoDB服务器以获得更好的性能和稳定性。

新MongoDB数据库会在写入数据时自动创建，无需手动创建数据库和集合。
