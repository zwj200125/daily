"""青浦实验室 15 路定时抓拍，时间均按北京时间计算。"""

import argparse
import io
import json
import math
import re
import ssl
import sys
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPSConnection
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageOps

from camera_api import MAX_JPEG_BYTES, ApiError, CameraApi, UploadUnauthorized, hik_gateway, hik_tls

BEIJING = timezone(timedelta(hours=8))
INTERVAL = timedelta(minutes=10)
# 源码和单文件 pyz 共用入口文件旁的日志目录，避免向压缩包内部写入。
LOG_DIR = Path(sys.argv[0]).resolve().parent / "logs"
CAMERAS = (
    ("球形摄像机01", "09d7831510674d7bbd38b8ab43c96713"),  # 球机1-左边
    ("球形摄像机02", "7ac64cf325fc478183016ce1997f542a"),  # 球机2-中间
    ("球形摄像机03", "c1da832f18a9472992b4df64a7663ffd"),  # 球机3-右边
    ("通道专用摄像机01", "9bda757ba9c54a87b345cdc75c7dd0d0"),  # 消防通道北1
    ("通道专用摄像机02", "e196b733a4cc4cb99c8d1cb0085eaf07"),  # 消防通道北2
    ("通道专用摄像机03", "9cac7825ca714dc8a3ddb1f01a8cc3ff"),  # 消防通道北3
    ("通道专用摄像机04", "2e3176b1ec9145b2ac3daaca35534339"),  # 消防通道北4
    ("周界摄像机01", "59465a289254447ebada3f8a4ee5810f"),  # 周界1-高压区-西墙-北1
    ("周界摄像机02", "fd2f382800034c67a41b8edbdd5b5462"),  # 周界2-高压区-西墙-北2-通道
    ("周界摄像机03", "db0f9e14da464d61a31f91b04f3a3e39"),  # 周界3-高压区-西墙-南1
    ("周界摄像机04", "48156cbb8cee4134b0ed44a6657d1949"),  # 周界4-试验区-西墙-西南-总
    ("周界摄像机05", "9dd56c9fbb2a4df3a5bf21150ee5f755"),  # 周界5-高压区-东墙-北1
    ("周界摄像机06", "b0380e81b08d4511b454d65c8df7b369"),  # 周界6-高压区-东墙-北2-通道
    ("周界摄像机07", "2fc07c22e76f4cf1b75145c1d89b7b50"),  # 周界7-试验区-东墙-北1
    ("周界摄像机08", "17969d0679834689b5eda912f1c6304b"),  # 周界8-试验区-西墙-南1
)


def now_beijing():
    # 使用固定时区，避免现场服务器使用 UTC 时错开抓拍时段。
    return datetime.now(BEIJING)


def next_start(now, last_start):
    # 以实际开轮时间计算间隔，过期轮次合并，跨过晚间边界就等到次日八点。
    target = max(now, last_start + INTERVAL) if last_start else now
    morning = target.replace(hour=8, minute=0, second=0, microsecond=0)
    if target.hour >= 20:
        return morning + timedelta(days=1)
    return max(target, morning)


def compress_jpeg(data):
    # 完整解码后在内存中生成 JPEG，先尝试保留分辨率，再按大小等比缩放。
    with Image.open(io.BytesIO(data)) as source:
        source.load()
        image = ImageOps.exif_transpose(source).convert("RGB")
    while True:
        for quality in (85, 75, 65, 55):
            output = io.BytesIO()
            image.save(output, format="JPEG", quality=quality, optimize=True, progressive=True)
            size = output.tell()
            if 0 < size <= MAX_JPEG_BYTES:
                return output.getvalue()
        if max(image.size) <= 64:
            raise ApiError("图片无法压缩至 50000 字节")
        ratio = min(0.85, math.sqrt(MAX_JPEG_BYTES / size))
        dimensions = tuple(max(1, int(side * ratio)) for side in image.size)
        image = image.resize(dimensions, Image.Resampling.LANCZOS)


def error_fields(error):
    # 仅在证书失败时追加校验编号和原因，不记录完整异常、签名地址或凭据。
    if isinstance(error, ApiError):
        return {"error": error.reason, "code": error.code}
    if isinstance(error, ssl.SSLCertVerificationError):
        return {
            "error": type(error).__name__,
            "verify_code": getattr(error, "verify_code", None),
            "verify_message": getattr(error, "verify_message", "证书校验失败"),
        }
    return {"error": type(error).__name__}


def console(message, *, error=False):
    # 服务环境可能没有控制台，输出流关闭时仍需继续处理其余通道。
    stream = sys.stderr if error else sys.stdout
    if stream is not None:
        try:
            print(message, file=stream, flush=True)
        except (OSError, ValueError):
            pass


class DailyLog:
    def __init__(self, directory):
        # 只管理独立日志目录中的抓拍日志。
        self.directory = directory
        self.cleaned_day = None

    def maintain(self, today):
        # 启动和跨日时保留七个北京时间自然日，跳过链接、无效日期及其他程序文件。
        if self.cleaned_day == today:
            return
        cutoff = today - timedelta(days=6)
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            for path in self.directory.glob("snapshot-????-??-??.jsonl"):
                if path.is_symlink() or not path.is_file():
                    continue
                try:
                    day = date.fromisoformat(path.stem.removeprefix("snapshot-"))
                except ValueError:
                    continue
                if day < cutoff and path.name == f"snapshot-{day.isoformat()}.jsonl":
                    path.unlink(missing_ok=True)
            self.cleaned_day = today
        except OSError as exc:
            console(f"日志清理失败 {type(exc).__name__}", error=True)

    def write(self, event, **fields):
        # 将每条结果立即追加到当天文件，磁盘写入失败时保留标准错误输出。
        now = now_beijing()
        self.maintain(now.date())
        record = {"time": now.isoformat(timespec="milliseconds"), "event": event, **fields}
        line = json.dumps(record, ensure_ascii=False)
        path = self.directory / f"snapshot-{now.date().isoformat()}.jsonl"
        try:
            with path.open("a", encoding="utf-8") as stream:
                stream.write(line + "\n")
        except OSError as exc:
            console(f"日志写入失败 {type(exc).__name__} {line}", error=True)
            return
        if event != "通道完成" or not fields.get("success"):
            console(line)


def validate_cameras():
    # 启动前确认通道、编号和文件名一一对应，避免误覆盖或漏抓。
    models = {name for name, _ in CAMERAS}
    codes = {code for _, code in CAMERAS}
    if len(CAMERAS) != 15 or len(models) != 15 or len(codes) != 15:
        raise ApiError("需要 15 个独立的预览模型和监控点")
    if not all(
        re.fullmatch(r"(球形摄像机0[1-3]|通道专用摄像机0[1-4]|周界摄像机0[1-8])", name)
        for name in models
    ):
        raise ApiError("预览模型名称不在确认清单中")
    if not all(re.fullmatch(r"[0-9a-f]{32}", code) for code in codes):
        raise ApiError("监控点编号格式错误")


def elapsed_ms(start):
    # 耗时使用单调时钟，避免系统对时影响统计结果。
    return round((time.monotonic() - start) * 1000)


def run_round(api, log, started):
    # 逐路处理，仅在 eCloud 拒绝共享凭据时中止整轮，并区分已失败与未处理的通道。
    run_id = started.strftime("%Y%m%d-%H%M%S-%f")
    begin = time.monotonic()
    success = 0
    log.write("轮次开始", run_id=run_id, total=len(CAMERAS))
    for processed, (model, code) in enumerate(CAMERAS, start=1):
        start = time.monotonic()
        filename = f"青浦预览-{model}.jpg"
        record = {"run_id": run_id, "camera": model, "cameraIndexCode": code, "file": filename}
        stage = "抓拍"
        try:
            url = api.capture(code)
            stage = "下载"
            data = api.download(url)
            stage = "校验压缩"
            jpeg = compress_jpeg(data)
            stage = "上传"
            api.upload(filename, jpeg)
        except UploadUnauthorized as exc:
            log.write(
                "通道完成",
                elapsed_ms=elapsed_ms(start),
                success=False,
                failed_stage=stage,
                **record,
                **error_fields(exc),
            )
            log.write(
                "轮次中止",
                run_id=run_id,
                total=len(CAMERAS),
                succeeded=success,
                failed=processed - success,
                skipped=len(CAMERAS) - processed,
                elapsed_ms=elapsed_ms(begin),
                **error_fields(exc),
            )
            raise
        except Exception as exc:  # noqa: BLE001 其他单路异常应隔离，仍允许用户中断。
            record.update(success=False, failed_stage=stage, **error_fields(exc))
        else:
            success += 1
            record.update(success=True, bytes=len(jpeg))
        log.write("通道完成", elapsed_ms=elapsed_ms(start), **record)
    log.write(
        "轮次结束",
        run_id=run_id,
        total=len(CAMERAS),
        succeeded=success,
        failed=len(CAMERAS) - success,
        elapsed_ms=elapsed_ms(begin),
    )


def schedule(api, log):
    # 单线程按窗口逐轮运行，等待期间定期检查日期，夜间也会清理过期日志。
    last_start = None
    while True:
        now = now_beijing()
        log.maintain(now.date())
        delay = (next_start(now, last_start) - now).total_seconds()
        if delay > 0:
            time.sleep(min(delay, 60))
            continue
        last_start = now
        run_round(api, log, now)


def check_tls():
    # 只与配置的海康网关和同机图片服务握手，不发 HTTP 请求，不读取业务凭据。
    gateway = urlsplit(hik_gateway())
    context, source = hik_tls()
    console(f"海康证书来源 {source}")
    failed = False
    for name, port in (("抓拍网关", gateway.port or 443), ("图片服务", 6114)):
        result = {"service": name, "host": gateway.hostname, "port": port}
        try:
            with closing(HTTPSConnection(gateway.hostname, port, context=context, timeout=5)) as conn:
                conn.connect()
        except (OSError, UnicodeError) as exc:
            failed = True
            result.update(success=False, **error_fields(exc))
        else:
            result.update(success=True)
        console(json.dumps(result, ensure_ascii=False))
    return 1 if failed else 0


def main():
    # 将纯本地检查、海康 TLS 诊断和正常运行区分开，诊断不加载 desk 或启动调度。
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="仅检查配置和通道列表")
    modes.add_argument(
        "--check-tls", action="store_true", help="仅检查海康网关和 6114 图片服务的 TLS 握手"
    )
    args = parser.parse_args()
    log = DailyLog(LOG_DIR)
    try:
        if args.check_tls:
            return check_tls()
        validate_cameras()
        api = CameraApi.from_env()
    except (ApiError, ValueError, OSError) as exc:
        if args.check or args.check_tls:
            print("配置检查失败", error_fields(exc), file=sys.stderr)
        else:
            log.write("启动失败", **error_fields(exc))
        return 2
    if args.check:
        print(f"配置检查通过，共 {len(CAMERAS)} 路，未连接海康或 eCloud。")
        return 0
    log.write("程序启动", cameras=len(CAMERAS), next_start=next_start(now_beijing(), None).isoformat())
    try:
        schedule(api, log)
    except UploadUnauthorized:
        return 3
    except KeyboardInterrupt:
        log.write("程序停止")
    return 0


if __name__ == "__main__":
    sys.exit(main())
