# 青浦摄像头定时抓拍

使用 desk 检测程序现有的 Python 运行环境与固定上传令牌。抓拍程序单独运行，不占用检测服务的 38080 端口。无需修改检测程序。

## 现场运行

1. 把 `camera-snapshot.pyz` 放到 Linux 服务器的 `/var/ems/desk-vision/desk-vision/`，与现有的 `service.py`、`ecloud.py` 并列。服务账号需要能写入该目录下的 `logs/`。
2. 进入原来执行 desk 命令的工作目录，确保 `runtime/bin/python` 可用。抓拍和下载与 desk 共用 Python 3.10 及以上环境、Pillow 9.1 及以上版本和 requests。
3. 使用原海康配置。将下列占位值替换成现场配置。网关要使用 `https://`，单引号内不要给冒号加反斜杠。

```bash
export ARTEMIS_GATEWAY='https://海康网关地址:443'
export ARTEMIS_AK='原海康AK'
export ARTEMIS_SK='原海康SK'
```

抓拍与下载沿用 desk 的海康 `requests` 调用，显式使用 `verify=False`，所以现场自签名证书链不会阻断正常抓拍。`ARTEMIS_CA_BUNDLE` 和同目录 `artemis-ca.pem` 只供 `--check-tls` 严格诊断使用，日常抓拍不会加载它们。eCloud 始终独立使用系统信任库。

抓拍程序启动时加载运行包同目录的 desk 模块 `ecloud.py`，只用其中的 `FIXED_ECLOUD_TOKEN`。无需传入 `ECLOUD_TOKEN`，即使设置也不会覆盖或补充固定令牌。运行包和日志都不保存令牌。

4. 可选地检查证书。只设置 `ARTEMIS_GATEWAY` 即可运行。命令依次与网关端口、同一主机的 6114 端口进行严格 TLS 握手，不读取业务密钥，不触发抓拍、上传或定时任务。两行结果均为 `"success": true` 表示两端证书检查通过。内网自签名证书可能使此诊断失败，但不影响正常抓拍。

```bash
runtime/bin/python /var/ems/desk-vision/desk-vision/camera-snapshot.pyz --check-tls
```

5. 检查配置。此命令不请求海康或 eCloud，不写抓拍日志。检查通过表示本地可读取固定令牌和 15 路映射。令牌是否有效要等实际上传时确认。

```bash
runtime/bin/python /var/ems/desk-vision/desk-vision/camera-snapshot.pyz --check
```

6. 运行一个实例。无需添加 `--serve` 或 `--port`。

```bash
runtime/bin/python /var/ems/desk-vision/desk-vision/camera-snapshot.pyz
```

程序前台运行，按 Ctrl+C 停止。程序自己调度轮次。若由进程管理器托管，请留意自动重启设置，以免因凭据无效而反复重启。完整命令见本机 `qingpu/现场启动.local.md`。

## 只停止抓拍程序

在另一个终端检查命令行后发送 TERM。以下表达式匹配本页的启动方式，不会结束 desk 服务或带检查参数的进程。停止后再次用 `pgrep` 确认没有匹配项。

```bash
snap_re='^([^[:space:]]*/)?python([0-9.]*)?[[:space:]]+/var/ems/desk-vision/desk-vision/camera-snapshot\.pyz$'
pgrep -af -- "$snap_re"
pkill -TERM -f -- "$snap_re"
pgrep -af -- "$snap_re"
```

## 退出码

| 退出码 | 含义 |
| --- | --- |
| `0` | 检查通过或前台按 Ctrl+C 停止 |
| `1` | `--check-tls` 至少有一个端口连接或证书校验失败 |
| `2` | 启动配置不完整，例如相邻 `ecloud.py` 无法加载或固定令牌缺失、为空。程序不会开始抓拍 |
| `3` | eCloud 上传返回 HTTP 401 或业务码 401。记录“轮次中止”后立即退出，不处理剩余通道，不自动重试 |

遇到退出码 3，查看日志的 `succeeded`、`failed`、`skipped` 分别核对成功、失败和未处理数量。固定令牌更新后需重新运行抓拍程序。海康侧的 401 只影响单路抓拍。

## 抓拍规则

- 北京时间每天 08:00 起至 20:00 前可开始抓拍。时段内启动立即执行，随后按每轮开始时间间隔 10 分钟运行。超时不重叠、不补跑积压轮次。20:00 前开始的轮次会处理完毕。
- 每轮依次处理球形摄像机 01–03、通道专用摄像机 01–04、周界摄像机 01–08。消防通道使用无 `-NVR` 后缀的监控点。编号与现场名称见 `snapshot.py` 的 `CAMERAS`。
- 海康抓拍和下载均使用 `requests`，连接超时 10 秒，读取超时 30 秒。解析 `data.picUrl` 后保留签名参数，从同主机 HTTPS 6114 端口分块下载。下载上限为 32 MiB，上传 JPEG 最多 50,000 字节。
- 调用 eCloud 的 `/oss/upload`，使用 `coverable=true` 和 `750/其他文件`。同一路始终覆盖同名文件，例如 `青浦预览-球形摄像机01.jpg`、`青浦预览-通道专用摄像机04.jpg`、`青浦预览-周界摄像机08.jpg`。不写检测结果 KV，不在本地保存图片。
- 抓拍或图片校验失败时不上传该路，继续下一路，下轮再试。上传超时表示未收到成功确认，可在 OSS 对照最后修改时间核实。程序不会主动清空旧图。

## 查看运行结果

日志在程序旁的 `logs/snapshot-YYYY-MM-DD.jsonl`，按北京时间每天一个文件，每行一条 UTF-8 JSON。启动和跨日时清理本程序到期的日志，只保留当天和前 6 天。

- 看“轮次结束”的 `succeeded`、`failed`、`elapsed_ms`。完整成功一轮是 15 路成功、0 路失败。
- 按 `run_id` 找该轮的“通道完成”。按 `camera`、`cameraIndexCode` 和 `file` 对应模型、监控点和文件。失败时查看 `failed_stage`、`error` 和可用的 `code`。日志不记录签名取图地址或密钥。
- `--check-tls` 若出现 `verify_code=19`，表示严格诊断无法验证海康提供的自签名证书链。正常抓拍沿用 desk 的 `verify=False`，不会因这个诊断结果停止。若现场后续要求恢复证书校验，再核对可信 CA、地址和证书有效期。
- 大屏接入同名文件时需注意客户端缓存。此程序只更新 OSS 文件，页面预览仍由 eScence 自己控制。

## 离线验证

在源码目录运行以下命令。测试使用模拟网络响应、时钟、图片和独立临时日志目录，结束后退出。

```bash
python3 -B -m unittest -v test_snapshot
```
