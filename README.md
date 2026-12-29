# IPTV ChannelButler · 频道管家

**把散落的直播线路、节目时间表和频道台标，带进同一个控制台。** 从导入一份 M3U，到分别为播放器提供直播列表、EPG 订阅和台标，频道管家让每条线路的状态、每个频道的来源和每次采集的结果都有据可查。

![控制台总览，集中呈现直播、EPG、台标和任务状态](docs/images/overview.png)

## 功能

### 让直播列表随线路状态更新

支持导入 TXT 和 M3U，按频道分组整理、拖动排序，并为同一频道保留多条线路。定时检测会记录线路可用性，发布时可筛选最近一次检测可用的线路。频道改名会保留原分组，不同分组可使用相同名称，同一分组重名时可确认合并。TXT / M3U 导入、新建频道、线路检测和页面预览都支持 RTSP 单播与经 rtp2httpd 转发的 HTTP 流。管理页也支持 HLS、MPEG‑TS、FLV 和浏览器可播放的直连媒体。

### 把 IPTV 专网的频道和节目单带进控制台

「IPTV 采集」支持从已开通的 IPTV 业务采集组播地址、RTSP 单播地址和节目单，目前仅在广东电信环境验证。可以把采集结果并入已有频道或放入独立分组，并按需启用定时采集、EPG 同步和 rtp2httpd 转发。

### 把多个节目源汇成一份节目单

内置官方节目源适配器，也能接入第三方 XMLTV 或 DIYP/TVBox JSON。采集后统一关联频道，按源优先级合并和去重，优先保留同一时段的简体节目。可以按日期、频道和节目名检索，也能为播放器提供 XMLTV、压缩 XMLTV、DIYP 和 TVBox 数据。

### 给每个频道配上台标

可直接启用预置台标库，也可以上传自己的 PNG、JPEG、WebP 或 GIF。台标能用于控制台、M3U 播放列表和远程映射接口。频道通常只需关联一次，几个入口都能使用同一个台标。

### 从检测结果追到任务日志

总览集中显示直播、节目单和台标数据。直播检测、节目采集和自动清理都可查看状态、进度与日志。系统设置也提供数据库迁移、整站备份导出和恢复。

| 直播源管理 | 数据库与整站备份 |
| --- | --- |
| [![直播预览、频道分组和线路状态](docs/images/live.png)](docs/images/live.png) | [![数据库切换和 ZIP 备份恢复](docs/images/storage.png)](docs/images/storage.png) |

截图使用演示数据。

## 优势

- **一台 NAS 就能跑。** 默认用 SQLite，应用和嵌入式数据库共享一个容器和持久卷。有专用 PostgreSQL 时，可在设置中把现有站点迁移过去。
- **公网预览也走自己的站点。** 浏览器从频道管家加载媒体，由服务器连接直播源。公网 HTTPS 页面因此可以预览服务器能够访问的 HTTP 线路。
- **从管理到订阅都在同一处。** 直播、节目单和台标使用各自适合播放器的格式，管理端始终能查到它们的配置与更新结果。
- **搬站带走整套数据。** 一份 ZIP 可保存账号、设置、节目单、直播线路、台标图片和任务记录，支持在 SQLite 与 PostgreSQL 部署之间恢复。

新装默认没有节目源。在「节目源」页点击「添加节目源」，可以勾选官方节目源，或填写第三方 XMLTV / DIYP 地址。

## 频道库与任务管理

- 「频道库」统一管理 IPTV 直播与 IPTV 采集的频道、分组和台标。不同分组可以有同名频道。选中分组后拖动频道即可调整 TXT 和 M3U 的分发顺序，编辑线路时也可将单条线路移到其他分组。
- EPG 节目单独立采集、查询和分发。节目频道不进入直播频道库，无对应直播线路的节目也会正常分发。
- 「任务管理 → 调度与检测」提供自动采集、节目单覆盖、数据保留及直播线路检测设置，也可以手动清理和检测。
- 「IPTV 直播」保留播放预览和线路操作。在「系统设置」开启 IPTV 采集后，「总览」后会出现独立采集入口，用于维护鉴权、网关和同步范围。采集计划和日志在「任务管理」查看。IPTV 采集仅测试过广东电信。

## 部署教程

### 1. 准备环境

在 NAS 或服务器安装 Docker Engine 和 Docker Compose 插件，下载项目源码并进入项目目录。默认使用宿主机 **7870** 端口，数据保存在容器的 `/app/data`。Compose 会创建一个名为 `site_data` 的持久卷，建议让它使用服务器本机存储。

### 2. 配置端口、账号和内置内容

Linux 或 macOS：

```bash
cp .env.example .env
```

Windows PowerShell：

```powershell
Copy-Item .env.example .env
```

编辑 `.env`。例如，以下配置使用端口 8088，启用预置台标，并跳过官方节目源的首次导入：

```dotenv
CHANNELBUTLER_PORT=8088
DATABASE_BACKEND=sqlite
ENABLE_OFFICIAL_SOURCES=false
ENABLE_PRESET_LOGOS=true
```

| 配置项 | 默认值 | 何时修改 |
| --- | --- | --- |
| `CHANNELBUTLER_PORT` | `7870` | 选用其他宿主机端口时。 |
| `CHANNELBUTLER_BIND_ADDRESS` | `0.0.0.0` | 仅允许同机反向代理访问时，设为 `127.0.0.1`。 |
| `INITIAL_ADMIN_USERNAME` | 留空 | 想在首次启动时创建指定账号，填写 3 至 64 字符的用户名。 |
| `INITIAL_ADMIN_PASSWORD` | 留空 | 和初始用户名一起配置，填写 8 至 256 字符的密码。 |
| `INITIAL_ADMIN_PASSWORD_FILE` | 留空 | 使用 Docker secrets 时，填写容器内的密码文件路径。和密码环境变量任选一种。 |
| `DATABASE_BACKEND` | `sqlite` | 使用已有 PostgreSQL 服务时改为 `postgresql`，并填写连接地址。 |
| `ENABLE_OFFICIAL_SOURCES` | `false` | 如需部署时预置官方节目源，可显式设为 `true`。 |
| `ENABLE_PRESET_LOGOS` | `true` | 只使用自定义台标时设为 `false`。使用此设置从源码构建时，镜像也会省略预置图片。 |
| `COOKIE_SECURE` | `false` | 管理端通过 HTTPS 提供访问时设为 `true`。 |

初始账号只在空库启动时创建。选用网页初始化时，将两个初始账号字段留空，首次访问后按提示设置。

### 3. 启动并访问

```bash
docker compose up -d --build
docker compose ps
```

也可以直接安装已构建的镜像。在 `.env` 中设置
`CHANNELBUTLER_IMAGE=ghcr.io/heavenke/iptv_channelbutler:2.1.3`，然后运行：

```bash
docker compose pull app
docker compose up -d --no-build
```

打开 `http://<服务器地址>:7870`，或者把端口换成你在 `.env` 中设置的值。登录后可以先到「直播源管理」导入播放列表，再到「节目源」添加或运行一次采集。首次检测和采集的进度可在「任务管理」中查看。

如果需要检查容器状态：

```bash
docker compose logs -f app
curl -fsS http://127.0.0.1:7870/api/health
```

### 4. 使用 PostgreSQL

新站点可以直接连接现有的 PostgreSQL。请先准备一个专用数据库，确保应用容器能访问该主机，并给连接账号建表和读写权限。将以下内容填入 `.env` 后按上一步启动：

```dotenv
DATABASE_BACKEND=postgresql
DATABASE_URL='postgresql+asyncpg://channelbutler:your-password@db.example.net:5432/channelbutler?sslmode=require'
```

用户名或密码中的 URL 特殊字符需要做百分号编码。已经在 SQLite 运行的站点，可从「系统设置 → 切换数据库」提交目标连接地址。等待采集、检测和导入任务结束后再迁移。系统会先检查目标空库，数据复制完成后才启用它。切回 SQLite 时会在数据卷创建新的数据库文件，原库保留作为回退副本。

### 5. 配置域名和 HTTPS

将反向代理的 HTTPS 入口指向服务器实际使用的端口，并保留原请求的 Host 和协议转发信息。站点通过 HTTPS 访问时可启用 `COOKIE_SECURE=true`。直播预览和任务日志需要流式响应，反向代理应允许这类请求持续连接。

需要通过公网导入大型备份时，请调整反向代理的请求体大小上限和超时。应用接受最多 512 MB 的 ZIP 备份。管理接口和媒体预览需要管理员登录。在「分发管理」切换「直播分发」「节目单分发」和「台标分发」。直播订阅开启后无需登录。

### 6. 备份、恢复和更新

1. 登录后进入「系统设置 → 整站备份」，点击「导出备份」保存 ZIP。
2. 新站点完成初始化后，选择「导入备份」，确认使用备份替换当前站点。恢复结束后，用备份中的管理员账号登录。
3. ZIP 可以在 SQLite 与 PostgreSQL 之间使用。连接凭据和容器环境配置请随部署配置妥善保存。
4. 升级前导出备份，再用新版源码重新执行 `docker compose up -d --build`。重建应用容器继续使用原数据卷。

ZIP 可包含节目源凭据、IPTV 业务密码和转发令牌。请把备份保存在访问受控的存储中。备份导入与数据库迁移适合在没有后台写入任务时操作。

## IPTV 专网采集部署

### 1. 打通频道管家所在设备的专网路由

1. 确认 IPTV 业务已开通，机顶盒可以正常播放。向运营商或从现有配置核对 IPTV 的接入口、VLAN、拨号方式和业务网段。组播、节目单门户和 RTSP 服务器可能走不同的网段。
2. 在路由器配置 IPTV 接口。ImmortalWrt / OpenWrt 可在「网络 → 接口」建立 IPTV 接口，按运营商要求绑定光猫对应口或 IPTV VLAN，并按实际方式配置 PPPoE。家庭网络的默认路由继续走普通宽带出口。
3. 在「网络 → 路由」为业务门户和 RTSP 服务器所在的网段分别添加 IPv4 静态路由，出口选择 IPTV 接口。PPPoE 点对点接口按实际拨号配置选择接口或网关。保存为持久配置，并在重拨后检查路由。如果路由要由拨号脚本下发，把规则写入 IPTV 接口的上线事件，以便重拨时自动恢复。
4. 允许频道管家所在 LAN 到 IPTV 接口的转发。若运营商侧只识别接口的拨号地址，可在 IPTV 防火墙区域为需要访问专网的 LAN 主机配置源地址转换。要使用运营商分配的专网 DNS 时，仅给 IPTV 业务域名配置对应的转发解析。直接拉取组播的 rtp2httpd 还应绑定能收组播的接口，跨网段组播按拓扑配置 IGMP Proxy 或 Snooping。
5. 从实际运行频道管家的宿主机或容器核验。对当地门户或 RTSP 的实际 IP 执行 `ip route get <业务服务器 IP>`，并在路由器核对该流量走 IPTV 出口。有域名时，先核对解析地址，再验证门户 HTTP 端口或 RTSP 端口。Docker 默认桥接模式通常经宿主机出网，若容器使用独立网段、旁路由或自定义 DNS，也要从容器内检查一次。

### 2. 在频道管家启用采集和转发

1. 在「系统设置」开启 IPTV 采集，再打开主菜单中的「IPTV 采集」，使用你已开通的业务账号、业务密码及对应机顶盒 MAC，先手动采集一次。同步的频道可在「频道库」查看，采集进度可在「任务管理」查看。
2. 按需同步组播、RTSP 单播或 EPG 节目。直播线路可同步到已有分组或「未分组」。分组可以在频道库手动添加，也可以从 TXT 或 M3U 导入解析。采集完成后，到「直播源管理」检测并预览线路，再按需开启定时采集。
3. 在「频道分发」开启「地址转换」并保存后，组播、RTSP 单播和回看均通过 rtp2httpd 转为 HTTP，使用配置的「分发域名/IP」和端口。端口占位值为 **32051**。需要公网播放时，将网关端口映射到公网，并填写外网播放器可访问的域名/IP 和端口。网关配置了令牌时，在「rtp2httpd 鉴权」填入对应值。[rtp2httpd 配置](https://github.com/stackia/rtp2httpd/blob/main/rtp2httpd.conf)
4. 关闭「地址转换」后，分发使用 IPTV 专网的原始组播和单播地址，播放器需要能访问对应的 IPTV 网络。保存开关时，已采集线路会按所选模式重新生成地址。

采集和检测由频道管家服务器发起，成功打开控制台只说明管理端口可达。能采集目录却无法播放时，优先检查 RTSP 媒体服务器的路由，以及 rtp2httpd 到上游的可达性。RTSP 直连预览在服务器上使用 FFmpeg 转封装为 MPEG-TS，保持原始音视频编码。H.264 / AAC 适合常见浏览器，其他编码的兼容性取决于浏览器和客户端。若直接从源码运行后端，可将 FFmpeg 加入 `PATH`，或用 `FFMPEG_PATH` 指定可执行文件。Docker 镜像已包含 FFmpeg。[FFmpeg RTSP 文档](https://ffmpeg.org/ffmpeg-protocols.html#rtsp)

### 常用订阅地址

| 路径 | 用途 |
| --- | --- |
| `/api/live/txt` | TXT 直播订阅 |
| `/api/live/m3u` | M3U 直播订阅 |
| `/api/epg/xmltv.xml` | XMLTV 节目单 |
| `/api/epg/xmltv.xml.gz` | gzip 压缩节目单 |
| `/api/epg/diyp`、`/api/epg/tvbox` | 对应播放器的节目单 |
| `/logo/{频道名}.png` | 频道台标直链 |
| `/logo/epg_data.json`、`/api/logo/map.json` | 酷9台标映射和简版台标映射 |

可在控制台复制带筛选参数的地址，接口详情见 `/api/docs`。请配置你有权使用的直播与节目源。
