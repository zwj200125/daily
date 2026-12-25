import copy
import io
import os
import re
from contextlib import nullcontext
from pathlib import Path

import requests
from PIL import Image, ImageOps

BASE_URL = "https://ecloud.sptd.com.cn/api/ecloud/business/ecloud/ecloud/V2"
TIMEOUT = (15, 90)
MAX_UPLOAD_BYTES = 50_000
JPEG_QUALITIES = (85, 75, 65, 55, 45, 35, 25, 15, 10)
# 固定eCloud令牌作为默认值，运行环境中的ECLOUD_TOKEN可覆盖。
FIXED_ECLOUD_TOKEN = "54fbe00b-1920-4c95-a8d1-6ab62f6ed416"


class ECloudRequestError(RuntimeError):
    # 保存具体 eCloud 接口和底层异常类型，便于自动任务定位超时阶段。
    def __init__(self, endpoint, error_type, message):
        super().__init__(message)
        self.endpoint = endpoint
        self.error_type = error_type

def _compress_image_for_upload(path, max_bytes=MAX_UPLOAD_BYTES):
    # 生成不超过指定字节数的JPEG上传副本，保留本地原始结果文件。
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")

    resampling = getattr(Image, "Resampling", Image).LANCZOS
    scale = 1.0
    while True:
        width = max(1, round(image.width * scale))
        height = max(1, round(image.height * scale))
        candidate = image if scale == 1.0 else image.resize((width, height), resampling)

        for quality in JPEG_QUALITIES:
            output = io.BytesIO()
            candidate.save(
                output,
                format="JPEG",
                quality=quality,
                optimize=True,
                progressive=True,
            )
            data = output.getvalue()
            output.close()
            if len(data) <= max_bytes:
                return data

        if min(width, height) <= 64:
            break
        scale *= 0.85

    raise ValueError(f"无法将图片压缩到 {max_bytes} 字节以内: {path}")


def publish_result(summary, folder, camera_index_code, *, trace_step=None):
    # 同名覆盖上传检测图，再写入 KV，支持按阶段记录耗时。
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", camera_index_code):
        raise ValueError("Invalid cameraIndexCode")
    # 使用部署环境变量中的令牌，未设置时使用固定默认令牌。
    token = os.environ.get("ECLOUD_TOKEN") or FIXED_ECLOUD_TOKEN
    headers = {"token": token}

    def stage(name, **fields):
        # 没有日志回调时直接执行发布阶段。
        return nullcontext() if trace_step is None else trace_step(name, **fields)

    def post(endpoint, **kwargs):
        # 同时检查 HTTP 状态和 eCloud 的业务返回码。
        try:
            response = requests.post(
                BASE_URL + endpoint, headers=headers, timeout=TIMEOUT,
                allow_redirects=False, **kwargs,
            )
        except requests.exceptions.Timeout as exc:
            raise ECloudRequestError(
                endpoint,
                type(exc).__name__,
                f"eCloud {endpoint}: {type(exc).__name__}",
            ) from exc
        except requests.exceptions.RequestException as exc:
            raise ECloudRequestError(
                endpoint,
                type(exc).__name__,
                f"eCloud {endpoint}: {type(exc).__name__}",
            ) from exc
        if not 200 <= response.status_code < 300:
            raise ECloudRequestError(
                endpoint,
                f"HTTP_{response.status_code}",
                f"eCloud {endpoint}: HTTP {response.status_code}",
            )
        result = response.json()
        if not isinstance(result, dict) or result.get("code") != 200:
            raise ECloudRequestError(
                endpoint,
                "BusinessError",
                f"eCloud {endpoint}: invalid response or business error",
            )
        return result.get("data")

    payload = copy.deepcopy(summary)
    payload["cameraIndexCode"] = camera_index_code
    payload["source"] = {}
    # 先完成三张图的压缩，防止本地文件异常导致云端只覆盖部分图片。
    with stage("ecloud_image_compression"):
        folder = Path(folder)
        images = {
            section: _compress_image_for_upload(folder / f"{section}.jpg")
            for section in ("source", "tidiness", "violations")
        }
        extra_fields = {
            "tidiness-original": "original_crop_image",
            "tidiness-overlay": "overlay_image",
        }
        for section, field in extra_fields.items():
            if field in payload["tidiness"]:
                images[section] = _compress_image_for_upload(folder / f"{section}.jpg")
    for section, image_data in images.items():
        filename = f"摄像头-{camera_index_code}-{section}.jpg"
        with stage("oss_upload", endpoint="/oss/upload", image=section, upload_bytes=len(image_data)):
            url = post(
                "/oss/upload",
                params={"filePath": "750/其他文件", "coverable": "true"},
                files={"file": (filename, image_data, "image/jpeg")},
            )
            if not isinstance(url, str) or not url.strip():
                raise RuntimeError("eCloud upload returned no image URL")
        if section in extra_fields:
            payload["tidiness"][extra_fields[section]] = url
        else:
            payload[section]["image"] = url

    # 按摄像头编号隔离 KV 键，避免不同摄像头的结果互相覆盖。
    with stage("kv_set", endpoint="/kv/set", camera_index_code=camera_index_code):
        post("/kv/set", json={"key": f"camera-results-{camera_index_code}", "serviceCode": "Escence-", "data": payload})
    return payload
