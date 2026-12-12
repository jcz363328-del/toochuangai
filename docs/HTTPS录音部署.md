# HTTPS 录音入口

正式入口为 `https://www.toochuangai.com:8000`。电脑端浏览器及飞书使用浏览器麦克风，需要安全连接与用户麦克风授权。电脑端从 HTTP 打开创新页面时自动跳转对应 HTTPS 页面，保留路径和查询参数。移动端 HTTP、API、静态资源与 POST 请求保留原行为，避免影响既有录音、上传或提交。

Nginx 使用 `ssl_preread` 在同一外部端口识别 HTTP 和 TLS，分别转到仅监听容器回环地址的 HTTP/TLS 入口。两个入口沿用原有主站、WebSocket、上传和流式转发规则。证书仅通过只读 Docker 卷挂载，不进入 Git 或镜像。

运行配置为根目录 `compose.yaml` 加本机 `compose.override.yaml`（从 `compose.https.yaml` 复制，已忽略）。常规 `docker compose --env-file .env up -d --no-build --wait` 会自动加载本机 override，后续更新不会恢复成纯 HTTP。镜像需要 `libnginx-mod-stream`。

Waitress 仅信任回环代理发送的协议与主机头，以便 HTTPS 下同源签名、重定向和地址生成正确。飞书已有的 OAuth 回调继续使用原登记地址，从 HTTPS 发起的授权完成后返回配置的 HTTPS 站点。

## 证书与续期

2026-12-10 通过 Let's Encrypt DNS-01 验证签发 `www.toochuangai.com` 证书，有效期至 **2027-03-10**。阿里云 TXT 主机记录为 `_acme-challenge.www`。验证值每次签发可能变化，不把历史值作为续期配置。

ACME 账户与证书保存在 Docker 卷 `toochuangai-letsencrypt`。当前为手动 DNS 验证，**尚未配置自动续期**。到期前需要重新执行手动验证，或配置受限 DNS API 凭据以自动续期；不要把凭据提交到代码库或聊天。

### 域名解析中的 TXT 记录用途

阿里云控制台里的主机记录 `_acme-challenge.www`，完整域名为 `_acme-challenge.www.toochuangai.com`。它是 DNS-01 证书验证记录：Let's Encrypt 查询这条公开 TXT 记录，确认申请方可以控制该域名，随后签发 `www.toochuangai.com` 的 HTTPS 证书。2026-12-12 查询时这条 TXT 记录仍存在。

这条记录不负责将网站域名指向服务器，也不承担飞书身份认证、权限校验或登录凭证续期。TXT 验证值不是网站访问密码或应用密钥。证书签发完成后，旧验证值不参与每次 HTTPS 访问；后续签发或续期应按 Certbot 当次生成的验证值更新，保留旧值不能替代自动续期。

本次仅核对与说明已有记录，没有改动或删除域名解析。参考 [Let's Encrypt DNS-01 验证说明](https://letsencrypt.org/docs/challenge-types/#dns-01-challenge)。

手动续期（交互式显示新的 TXT 值，添加并检查解析后再按 Enter）：

```powershell
docker run --rm -it --mount type=volume,source=toochuangai-letsencrypt,target=/etc/letsencrypt certbot/certbot certonly --manual --preferred-challenges dns --agree-tos --register-unsafely-without-email --key-type ecdsa -d www.toochuangai.com
docker exec toochuangai-single-app-1 nginx -t
docker exec toochuangai-single-app-1 nginx -s reload
```

网络需要代理时，应使用本机已配置代理；首次部署所用镜像摘要与构建、测试记录保存在 `docker-data/latest-https-setup-path.txt` 指向的目录。

## 验证与回滚

隔离测试 `tests/https_gateway_smoke.py` 验证同端口 HTTP/HTTPS、证书主机校验、代理头覆盖、相对重定向和两种协议下的飞书签名。部署与授权测试 24 项及 11 个子用例、语音测试 28 项及 40 个子用例通过，浏览器测试覆盖 HTTP 页面的 HTTPS 入口。

公网 HTTPS 健康接口返回 200 且证书验证通过；真实浏览器确认安全上下文、麦克风 API 和 MediaRecorder 可用。验证未开启真实麦克风、未提交提案或发送业务通知。

回滚时先将本机 `compose.override.yaml` 移入部署备份目录，再把 `toochuangai-single:before-https` 标记为 `latest`，使用原 compose 命令重建容器。旧镜像不包含 stream 模块，不可保留 HTTPS override 运行旧镜像。不要删除生产数据卷或证书卷。

参考：[Nginx TLS 协议识别](https://nginx.org/en/docs/stream/ngx_stream_ssl_preread_module.html)、[Waitress 代理协议设置](https://docs.pylonsproject.org/projects/waitress/en/stable/reverse-proxy.html)、[Certbot 手动验证与续期](https://eff-certbot.readthedocs.io/en/stable/using.html#manual)。
