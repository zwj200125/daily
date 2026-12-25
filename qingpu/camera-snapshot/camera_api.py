"""青浦预览使用的海康主动抓拍和 eCloud OSS 接口。"""

import base64
import hashlib
import hmac
import json
import os
import re
import runpy
import ssl
import sys
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from email.utils import formatdate
from http.client import HTTPSConnection
from pathlib import Path
from urllib.parse import unquote, urlencode, urljoin, urlsplit

import requests

CAPTURE_PATH = "/artemis/api/video/v1/manualCapture"
UPLOAD_URL = (
    "https://ecloud.sptd.com.cn/api/ecloud/business/ecloud/ecloud/V2/oss/upload"
)
OSS_FOLDER = "750/其他文件"
MAX_JPEG_BYTES = 50_000
MAX_DOWNLOAD_BYTES = 32 * 1024 * 1024


class ApiError(Exception):
    """只携带可写入日志的错误类别与状态码。"""

    def __init__(self, reason, code=None):
        # 只记录短状态码，不将响应原文、签名地址或请求头带入日志。
        self.reason = reason
        self.code = (
            str(code) if re.fullmatch(r"[A-Za-z0-9_-]{1,16}", str(code or "")) else None
        )
        super().__init__(reason)


class UploadUnauthorized(ApiError):
    """eCloud 拒绝共享的上传凭据，当前进程应结束。"""


def _desk_token():
    # 以实际启动的 pyz 或源码入口定位同目录的 desk 模块，避免导入其他目录的同名文件。
    source = Path(sys.argv[0]).resolve().with_name("ecloud.py")
    if not source.is_file():
        raise ApiError("缺少同目录 desk ecloud.py")
    try:
        token = runpy.run_path(str(source)).get("FIXED_ECLOUD_TOKEN")
    except (Exception, SystemExit) as exc:  # noqa: BLE001 隔离配置模块加载时抛出的任意异常。
        # 只保留错误类型，防止导入异常包含配置文件原文。
        raise ApiError(f"无法加载 desk ecloud.py（{type(exc).__name__}）") from None
    if not isinstance(token, str) or not token.strip():
        raise ApiError("desk ecloud.py 缺少有效的 FIXED_ECLOUD_TOKEN")
    return token.strip()


def hik_gateway():
    # 检查海康 HTTPS 根地址，供抓拍与独立的证书检查共用。
    gateway = os.environ.get("ARTEMIS_GATEWAY", "").strip()
    if not gateway:
        raise ApiError("缺少环境变量 ARTEMIS_GATEWAY")
    parsed = urlsplit(gateway)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or parsed.port == 0
    ):
        raise ApiError("ARTEMIS_GATEWAY 应为 HTTPS 网关根地址")
    return gateway.rstrip("/")


def hik_tls():
    # 只为海康选择可信 CA。指定文件有误时明确报错，避免无提示地换用其他证书。
    configured = os.environ.get("ARTEMIS_CA_BUNDLE", "").strip()
    local_ca = Path(sys.argv[0]).resolve().with_name("artemis-ca.pem")
    if configured:
        path = Path(configured)
        source = "ARTEMIS_CA_BUNDLE"
    else:
        try:
            local_ca.lstat()
        except FileNotFoundError:
            return ssl.create_default_context(), "系统信任库"
        path = local_ca
        source = "同目录 artemis-ca.pem"
    if not path.is_file():
        raise ApiError(f"{source} 指向的证书文件缺失或不可访问")
    try:
        return ssl.create_default_context(cafile=str(path)), source
    except (OSError, ValueError) as exc:
        raise ApiError(
            f"{source} 无法加载，请核对 PEM 格式和读取权限（{type(exc).__name__}）"
        ) from None


def _hik_request(url, *, body=None, headers=None, picture=False):
    # 完全沿用 desk 的海康 requests 调用，现场自签名证书不阻断抓拍和取图。
    if picture:
        with requests.get(
            url,
            stream=True,
            timeout=(10, 30),
            verify=False,
            allow_redirects=False,
        ) as response:
            if 300 <= response.status_code < 400:
                location = response.headers.get("Location")
                if not location:
                    raise ApiError("缺少跳转地址", response.status_code)
                return location
            if not 200 <= response.status_code < 300:
                raise ApiError("HTTP错误", response.status_code)
            chunks = []
            size = 0
            for chunk in response.iter_content(65536):
                size += len(chunk)
                if size > MAX_DOWNLOAD_BYTES:
                    raise ApiError("响应超过大小限制")
                chunks.append(chunk)
        return b"".join(chunks)

    response = requests.post(
        url,
        headers=headers,
        data=body,
        timeout=(10, 30),
        verify=False,
    )
    response.raise_for_status()
    data = response.content
    if len(data) > 1024 * 1024:
        raise ApiError("响应超过大小限制")
    result = response.json()
    if not isinstance(result, dict):
        raise ApiError("响应格式错误")
    return result


def _upload_request(url, context, *, body, headers):
    # 只为 eCloud 保留独立的 HTTPS 连接和鉴权退出规则，海康请求不携带上传令牌。
    parts = urlsplit(url)
    target = parts.path + "?" + parts.query
    limit = 1024 * 1024
    with closing(
        HTTPSConnection(parts.hostname, parts.port, timeout=90, context=context)
    ) as conn:
        conn.request("POST", target, body=body, headers=headers)
        with conn.getresponse() as response:
            if response.status == 401:
                raise UploadUnauthorized("eCloud 上传鉴权失败（HTTP）", 401)
            if not 200 <= response.status < 300:
                raise ApiError("HTTP错误", response.status)
            data = response.read(limit + 1)
            if len(data) > limit:
                raise ApiError("响应超过大小限制")
            result = json.loads(data)
            if not isinstance(result, dict):
                raise ApiError("响应格式错误")
            return result


@dataclass(frozen=True, repr=False)
class CameraApi:
    gateway: str
    ak: str
    sk: str
    token: str
    hik_context: ssl.SSLContext | None
    cloud_context: ssl.SSLContext

    @classmethod
    def from_env(cls):
        # 海康请求沿用 desk 的 verify=False，只有 eCloud 继续使用系统信任库。
        gateway = hik_gateway()
        keys = ("ARTEMIS_AK", "ARTEMIS_SK")
        missing = [key for key in keys if not os.environ.get(key, "").strip()]
        if missing:
            raise ApiError("缺少环境变量 " + ", ".join(missing))
        ak, sk = (os.environ[key].strip() for key in keys)
        token = _desk_token()
        return cls(gateway, ak, sk, token, None, ssl.create_default_context())

    def capture(self, camera_code):
        # 与 desk 保持相同的紧凑 JSON、参与签名的请求头顺序和请求体字节。
        body = json.dumps(
            {"cameraIndexCode": camera_code}, ensure_ascii=False, separators=(",", ":")
        ).encode()
        content_md5 = base64.b64encode(hashlib.md5(body).digest()).decode()
        date = formatdate(usegmt=True)
        signed = {"x-ca-key": self.ak, "x-ca-timestamp": str(int(time.time() * 1000))}
        canonical = "".join(f"{key}:{value}\n" for key, value in sorted(signed.items()))
        message = f"POST\napplication/json\n{content_md5}\napplication/json\n{date}\n{canonical}{CAPTURE_PATH}"
        signature = hmac.new(
            self.sk.encode(), message.encode(), hashlib.sha256
        ).digest()
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Content-MD5": content_md5,
            "Date": date,
            "X-Ca-Key": self.ak,
            "X-Ca-Timestamp": signed["x-ca-timestamp"],
            "X-Ca-Signature-Headers": ",".join(sorted(signed)),
            "X-Ca-Signature": base64.b64encode(signature).decode(),
        }
        result = _hik_request(self.gateway + CAPTURE_PATH, body=body, headers=headers)
        if str(result.get("code")) != "0":
            raise ApiError("海康抓拍失败", result.get("code"))
        data = result.get("data")
        url = data.get("picUrl") if isinstance(data, dict) else None
        if not isinstance(url, str) or not url.strip():
            raise ApiError("抓拍未返回图片地址")
        return url

    def _picture_parts(self, url):
        # 校验海康返回的直连地址、代理地址与后续跳转的主机、端口及路径。
        parts = urlsplit(url)
        gateway = urlsplit(self.gateway)
        allowed = {(gateway.port or 443, "/ngx/proxy"), (6113, "/pic"), (6114, "/pic")}
        if (
            parts.scheme != "https"
            or parts.hostname != gateway.hostname
            or parts.username is not None
            or parts.fragment
            or (parts.port or 443, parts.path) not in allowed
        ):
            raise ApiError("图片地址超出海康服务范围")
        return parts

    def download(self, url):
        # 解出代理中的签名地址，保持原查询参数，从同一主机的 6114 图片服务取图。
        parts = self._picture_parts(url)
        if parts.path == "/ngx/proxy":
            match = re.search(r"(?:^|&)i=([^&]+)", parts.query)
            if not match:
                raise ApiError("图片代理缺少地址参数")
            encoded = unquote(match.group(1))
            raw = base64.b64decode(
                encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True
            )
            parts = self._picture_parts(raw.decode("utf-8"))
            if parts.path != "/pic":
                raise ApiError("代理目标不是图片")
        host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
        current = parts._replace(netloc=f"{host}:6114").geturl()
        for _ in range(3):
            self._picture_parts(current)
            result = _hik_request(current, picture=True)
            if isinstance(result, bytes):
                return result
            current = urljoin(current, result)
        raise ApiError("图片跳转次数超限")

    def upload(self, filename, jpeg):
        # 上传同名 JPEG 覆盖 OSS 文件，检测到 eCloud 未授权时立即终止服务。
        if not 0 < len(jpeg) <= MAX_JPEG_BYTES:
            raise ApiError("上传文件大小异常")
        query = urlencode({"filePath": OSS_FOLDER, "coverable": "true"})
        boundary = uuid.uuid4().hex
        prefix = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            "Content-Type: image/jpeg\r\n\r\n"
        ).encode()
        body = prefix + jpeg + f"\r\n--{boundary}--\r\n".encode()
        headers = {
            "token": self.token,
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        }
        result = _upload_request(
            f"{UPLOAD_URL}?{query}", self.cloud_context, body=body, headers=headers
        )
        if str(result.get("code")) == "401":
            raise UploadUnauthorized("eCloud 上传鉴权失败（业务码）", 401)
        if str(result.get("code")) != "200":
            raise ApiError("OSS 上传失败", result.get("code"))
        if not isinstance(result.get("data"), str) or not result["data"].strip():
            raise ApiError("OSS 未返回图片地址")
