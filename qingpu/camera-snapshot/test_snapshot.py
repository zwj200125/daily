"""青浦定时抓拍的离线验收，网络和运行时钟均使用模拟数据。"""

import base64
import io
import json
import os
import ssl
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import camera_api
import snapshot
from PIL import Image, UnidentifiedImageError

START = datetime(2026, 12, 23, 8, tzinfo=snapshot.BEIJING)
GATEWAY = "https://cams.example.invalid:8443"
SOURCE = "https://cams.example.invalid:6113/pic?stamp=abc%2Bdef&key=example"
PICTURE = SOURCE.replace(":6113/", ":6114/")


def image_bytes(large=False):
    # 在内存中生成可重复解码的小图和高细节大图，不使用现场素材。
    output = io.BytesIO()
    if large:
        image = Image.effect_noise((1920, 1080), 80)
    else:
        image = Image.new("RGB", (320, 180), "navy")
    image.save(output, "JPEG", quality=95)
    return output.getvalue()


def make_client():
    # 占位凭据只传给拦截的请求，真实连接在测试入口处禁用。
    return camera_api.CameraApi(
        GATEWAY,
        "sample-id",
        "sample-secret",
        "sample-token",
        ssl.create_default_context(),
        None,
    )


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        # 让任何意外的联网尝试立即失败，并为每个用例分配独立日志目录。
        blocked = patch(
            "camera_api.HTTPSConnection", side_effect=AssertionError("禁止联网")
        )
        blocked.start()
        self.addCleanup(blocked.stop)
        hik = patch(
            "camera_api.requests.adapters.HTTPAdapter.send",
            side_effect=AssertionError("禁止联网"),
        )
        hik.start()
        self.addCleanup(hik.stop)
        checks = patch(
            "snapshot.HTTPSConnection", side_effect=AssertionError("禁止联网")
        )
        checks.start()
        self.addCleanup(checks.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.log = snapshot.DailyLog(self.folder)
        self.api = make_client()
        output = patch("snapshot.console")
        output.start()
        self.addCleanup(output.stop)

    def test_windows(self):
        # 校验开窗与闭窗、白天立即启动、按开轮计时、超时合并和跨夜等待。
        cases = [
            (-1, None, 0),
            (0, None, 0),
            (3, None, 3),
            (4, 0, 10),
            (10, 0, 10),
            (24, 0, 24),
            (719, None, 719),
            (718, 710, 1440),
            (720, None, 1440),
            (722, 719, 1440),
            (1440, 719, 1440),
        ]
        for now, last, expected in cases:
            with self.subTest(now=now, last=last):
                previous = START + timedelta(minutes=last) if last is not None else None
                target = snapshot.next_start(START + timedelta(minutes=now), previous)
                self.assertEqual(target, START + timedelta(minutes=expected))

    def test_schedule(self):
        # 用有限的模拟时钟驱动调度循环，验证一轮超过周期后不会排队补跑。
        ticks = [-1, 0, 2, 10, 34, 35, 44, 720, 1440]
        times = [START + timedelta(minutes=i) for i in ticks]
        with (
            patch("snapshot.now_beijing", side_effect=times),
            patch("snapshot.time.sleep") as sleep,
            patch("snapshot.run_round") as run,
            self.assertRaises(StopIteration),
        ):
            snapshot.schedule(self.api, self.log)
        self.assertEqual(
            [c.args[2] for c in run.call_args_list],
            [START + timedelta(minutes=i) for i in (0, 10, 34, 44, 1440)],
        )
        self.assertEqual(sleep.call_count, 4)

    def test_config_and_mapping(self):
        # 检查配置缺项、重复编号、球机来源和 15 个实际模型名称。
        with (
            patch.dict(os.environ, {}, clear=True),
            self.assertRaises(camera_api.ApiError),
        ):
            camera_api.CameraApi.from_env()
        snapshot.validate_cameras()
        self.assertEqual(
            snapshot.CAMERAS[0], ("球形摄像机01", "09d7831510674d7bbd38b8ab43c96713")
        )
        self.assertEqual(
            snapshot.CAMERAS[3],
            ("通道专用摄像机01", "9bda757ba9c54a87b345cdc75c7dd0d0"),
        )
        self.assertEqual(
            snapshot.CAMERAS[-1], ("周界摄像机08", "17969d0679834689b5eda912f1c6304b")
        )
        with (
            patch("snapshot.CAMERAS", snapshot.CAMERAS[:1] * 15),
            self.assertRaises(camera_api.ApiError),
        ):
            snapshot.validate_cameras()

    def test_shared_desk_config(self):
        # 模拟入口与工作目录不同，环境变量即使有值也只使用相邻模块提供的固定令牌。
        env = {
            "ARTEMIS_GATEWAY": GATEWAY,
            "ARTEMIS_AK": "demo",
            "ARTEMIS_SK": "demo",
            "ECLOUD_TOKEN": "ignored-env",
            "ARTEMIS_CA_BUNDLE": "",
        }
        config = self.folder / "ecloud.py"
        with (
            patch.dict(os.environ, env),
            patch.object(sys, "argv", [str(self.folder / "camera-snapshot.pyz")]),
            patch.object(snapshot, "LOG_DIR", self.folder / "logs"),
            patch("camera_api.ssl.create_default_context"),
            patch("snapshot.schedule") as schedule,
        ):
            self.assertEqual(snapshot.main(), 2)
            for source in (
                "",
                "FIXED_ECLOUD_TOKEN = None",
                "FIXED_ECLOUD_TOKEN = '  '",
                "FIXED_ECLOUD_TOKEN = 123",
                "raise RuntimeError('private-detail')",
            ):
                config.write_text(source, encoding="utf-8")
                self.assertEqual(snapshot.main(), 2)
            schedule.assert_not_called()
            config.write_text("FIXED_ECLOUD_TOKEN = 'sample-fixed'", encoding="utf-8")
            self.assertEqual(camera_api.CameraApi.from_env().token, "sample-fixed")
            del os.environ["ECLOUD_TOKEN"]
            self.assertEqual(camera_api.CameraApi.from_env().token, "sample-fixed")
        logs = "".join(
            p.read_text(encoding="utf-8")
            for p in (self.folder / "logs").glob("*.jsonl")
        )
        self.assertNotIn("private-detail", logs)
        self.assertNotIn("ignored-env", logs)

    def test_hik_runtime_ignores_ca_bundle(self):
        # 正常抓拍完全沿用 desk 的 verify=False，不读取海康 CA 文件；eCloud 仍创建独立信任库。
        entry = self.folder / "camera-snapshot.pyz"
        local_ca = self.folder / "artemis-ca.pem"
        other_ca = self.folder / "other.pem"
        env = {
            "ARTEMIS_GATEWAY": GATEWAY,
            "ARTEMIS_AK": "demo",
            "ARTEMIS_SK": "demo",
            "ARTEMIS_CA_BUNDLE": "",
        }
        with (
            patch.dict(os.environ, env),
            patch.object(sys, "argv", [str(entry)]),
            patch("camera_api._desk_token", return_value="sample"),
            patch("camera_api.ssl.create_default_context") as create,
        ):
            local_ca.touch()
            other_ca.touch()
            os.environ["ARTEMIS_CA_BUNDLE"] = str(other_ca)
            api = camera_api.CameraApi.from_env()
            self.assertIsNone(api.hik_context)
            create.assert_called_once_with()

    def test_invalid_ca_rejected(self):
        # 指定的文件不存在或相邻 PEM 损坏时直接报配置错误，不能回退到系统信任库。
        (self.folder / "artemis-ca.pem").write_text("invalid", encoding="utf-8")
        env = {"ARTEMIS_GATEWAY": GATEWAY, "ARTEMIS_CA_BUNDLE": ""}
        with (
            patch.dict(os.environ, env),
            patch.object(
                sys, "argv", [str(self.folder / "camera-snapshot.pyz"), "--check-tls"]
            ),
            patch("sys.stderr", new_callable=io.StringIO) as errors,
        ):
            self.assertEqual(snapshot.main(), 2)
            self.assertIn("artemis-ca.pem", errors.getvalue())
            os.environ["ARTEMIS_CA_BUNDLE"] = str(self.folder / "absent.pem")
            self.assertEqual(snapshot.main(), 2)
            self.assertIn("ARTEMIS_CA_BUNDLE", errors.getvalue())
            snapshot.HTTPSConnection.assert_not_called()

    def test_tls_check(self):
        # 验证诊断独立于密钥及 desk，两端分别握手，网关异常后仍要检查图片服务。
        error = ssl.SSLCertVerificationError("private-data")
        error.verify_code = 20
        error.verify_message = "unable to get local issuer certificate"
        for failures, expected in (
            ([None, None], 0),
            ([error, None], 1),
            ([None, TimeoutError()], 1),
        ):
            with (
                self.subTest(expected=expected),
                patch.dict(os.environ, {"ARTEMIS_GATEWAY": GATEWAY}, clear=True),
                patch.object(
                    sys,
                    "argv",
                    [str(self.folder / "camera-snapshot.pyz"), "--check-tls"],
                ),
                patch("snapshot.hik_tls", return_value=(None, "模拟信任库")),
                patch("snapshot.HTTPSConnection") as conn,
                patch("snapshot.console") as output,
                patch("snapshot.schedule", side_effect=AssertionError("不可运行轮次")),
                patch("camera_api._desk_token", side_effect=AssertionError("无需凭据")),
            ):
                conn.return_value.connect.side_effect = failures
                self.assertEqual(snapshot.main(), expected)
                self.assertEqual([c.args[1] for c in conn.call_args_list], [8443, 6114])
                self.assertEqual(conn.return_value.close.call_count, 2)
                conn.return_value.request.assert_not_called()
                results = [json.loads(c.args[0]) for c in output.call_args_list[1:]]
                self.assertEqual(
                    [r["success"] for r in results], [exc is None for exc in failures]
                )
                if failures[0] is error:
                    self.assertEqual(results[0]["verify_code"], 20)
                    self.assertEqual(results[0]["verify_message"], error.verify_message)
                    self.assertNotIn("private-data", str(results))

    def test_tls_log_details(self):
        # 常规抓拍日志保留证书原因、校验编号和失败阶段，其他 14 路照常完成。
        error = ssl.SSLCertVerificationError("private-data")
        error.verify_code = 64
        error.verify_message = "IP address mismatch"
        client = Mock()
        client.capture.side_effect = [error] + [SOURCE] * 14
        client.download.return_value = image_bytes()
        with patch("snapshot.now_beijing", return_value=START):
            snapshot.run_round(client, self.log, START)
        text = (self.folder / "snapshot-2026-12-23.jsonl").read_text(encoding="utf-8")
        rows = [json.loads(line) for line in text.splitlines()]
        self.assertEqual(rows[1]["verify_code"], 64)
        self.assertEqual(rows[1]["verify_message"], error.verify_message)
        self.assertEqual(rows[1]["failed_stage"], "抓拍")
        self.assertEqual(rows[-1]["succeeded"], 14)
        self.assertNotIn("private-data", text)

    def test_unauthorized_stops_process(self):
        # 模拟首路 HTTP 401 和第三路业务码 401，确认退出码、汇总、调用次数及日志脱敏。
        for case in ("http", 401, "401"):
            with self.subTest(case=case):
                folder = self.folder / (type(case).__name__ + str(case))
                with (
                    patch.object(sys, "argv", ["camera-snapshot.pyz"]),
                    patch.object(snapshot, "LOG_DIR", folder),
                    patch("snapshot.now_beijing", return_value=START),
                    patch(
                        "snapshot.time.sleep",
                        side_effect=AssertionError("不能等待下一轮"),
                    ),
                    patch.object(
                        camera_api.CameraApi, "from_env", return_value=self.api
                    ),
                    patch.object(
                        camera_api.CameraApi, "capture", return_value=SOURCE
                    ) as capture,
                    patch.object(
                        camera_api.CameraApi, "download", return_value=image_bytes()
                    ),
                    patch("camera_api.HTTPSConnection") as connection,
                ):
                    response = connection.return_value.getresponse.return_value.__enter__.return_value
                    response.status = 200
                    ok = b'{"code":200,"data":"ok"}'
                    if case == "http":
                        response.status = 401
                        response.read.return_value = b"no token"
                    else:
                        response.read.side_effect = [
                            ok,
                            ok,
                            json.dumps({"code": case}).encode(),
                        ]
                    self.assertEqual(snapshot.main(), 3)
                count = 1 if case == "http" else 3
                self.assertEqual(capture.call_count, count)
                self.assertEqual(connection.call_count, count)
                text = (folder / "snapshot-2026-12-23.jsonl").read_text(
                    encoding="utf-8"
                )
                self.assertNotIn("sample-token", text)
                rows = [json.loads(row) for row in text.splitlines()]
                self.assertEqual(rows[-2]["failed_stage"], "上传")
                self.assertEqual(rows[-2]["code"], "401")
                self.assertEqual(rows[-1]["event"], "轮次中止")
                self.assertEqual(rows[-1]["succeeded"], count - 1)
                self.assertEqual(rows[-1]["failed"], 1)
                self.assertEqual(rows[-1]["skipped"], 15 - count)

    def test_hik_unauthorized_is_local(self):
        # 海康抓拍或下载返回 401 时，验证不会误判为 eCloud 上传凭据失效。
        with patch("camera_api.requests.get") as connection:
            response = Mock()
            response.status_code = 401
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=False)
            connection.return_value = response
            with self.assertRaises(camera_api.ApiError) as error:
                self.api.download(SOURCE)
            self.assertNotIsInstance(error.exception, camera_api.UploadUnauthorized)
            self.assertEqual(connection.call_count, 1)

    def test_compression(self):
        # 实际编解码超过限制的 1080p 图及小图，保证上传文件有效、尺寸比例正常。
        for large in (False, True):
            data = image_bytes(large)
            if large:
                self.assertGreater(len(data), 50_000)
            jpeg = snapshot.compress_jpeg(data)
            self.assertLessEqual(len(jpeg), 50_000)
            with Image.open(io.BytesIO(jpeg)) as image:
                image.load()
                self.assertEqual(image.format, "JPEG")
                self.assertAlmostEqual(image.width / image.height, 16 / 9, delta=0.02)
        with self.assertRaises(UnidentifiedImageError):
            snapshot.compress_jpeg(b"not an image")

    def test_picture_addresses(self):
        # 校验代理及直连的取图端口和原始查询参数，阻止跳转到无关服务。
        encoded = base64.urlsafe_b64encode(SOURCE.encode()).decode().rstrip("=")
        with patch("camera_api._hik_request", return_value=b"jpeg") as request:
            self.assertEqual(
                self.api.download(f"{GATEWAY}/ngx/proxy?i={encoded}"), b"jpeg"
            )
            request.assert_called_once_with(PICTURE, picture=True)
            self.assertEqual(self.api.download(PICTURE), b"jpeg")
            request.return_value = "https://unrelated.invalid:6114/pic"
            with self.assertRaises(camera_api.ApiError):
                self.api.download(SOURCE)
            self.assertEqual(request.call_count, 3)
        for url in (
            GATEWAY + "/ngx/proxy",
            GATEWAY + "/pic",
            SOURCE.replace("https:", "http:"),
        ):
            with self.assertRaises(camera_api.ApiError):
                self.api.download(url)

    def test_protocol_errors(self):
        # 业务失败、地址缺失和超大图片均不能报告成功。
        for result in (
            {"code": "1"},
            {"code": 0},
            {"code": "0", "data": {"picUrl": ""}},
        ):
            with (
                patch("camera_api._hik_request", return_value=result),
                self.assertRaises(camera_api.ApiError),
            ):
                self.api.capture("sample")
        for result in ({"code": 500, "data": "url"}, {"code": 200, "data": ""}):
            with (
                patch("camera_api._upload_request", return_value=result),
                self.assertRaises(camera_api.ApiError),
            ):
                self.api.upload("test.jpg", b"jpeg")
        with self.assertRaises(camera_api.ApiError):
            self.api.upload("test.jpg", b"0" * 50_001)

    def test_transport(self):
        # 在 requests 发送边界验证超时、签名参数、分块读取、地址处理与连接释放。
        capture = Mock()
        capture.content = b"ignored"
        capture.json.return_value = {"code": "0", "data": {"picUrl": SOURCE}}
        capture.raise_for_status.return_value = None
        picture = Mock()
        picture.status_code = 200
        picture.iter_content.return_value = [b"jp", b"eg"]
        picture.__enter__ = Mock(return_value=picture)
        picture.__exit__ = Mock(return_value=False)
        with (
            patch("camera_api.requests.post", return_value=capture) as post,
            patch("camera_api.requests.get", return_value=picture) as get,
        ):
            code = snapshot.CAMERAS[0][1]
            self.assertEqual(self.api.capture(code), SOURCE)
            self.assertEqual(post.call_args.args[0], GATEWAY + camera_api.CAPTURE_PATH)
            self.assertEqual(
                post.call_args.kwargs["data"],
                ('{"cameraIndexCode":"' + code + '"}').encode(),
            )
            self.assertEqual(
                post.call_args.kwargs["headers"]["X-Ca-Signature-Headers"],
                "x-ca-key,x-ca-timestamp",
            )
            self.assertNotIn("token", post.call_args.kwargs["headers"])
            self.assertEqual(post.call_args.kwargs["timeout"], (10, 30))
            self.assertFalse(post.call_args.kwargs["verify"])
            self.assertEqual(self.api.download(SOURCE), b"jpeg")
            self.assertEqual(get.call_args.args[0], PICTURE)
            self.assertTrue(get.call_args.kwargs["stream"])
            self.assertFalse(get.call_args.kwargs["verify"])
            self.assertFalse(get.call_args.kwargs["allow_redirects"])
            self.assertEqual(get.call_args.kwargs["timeout"], (10, 30))
            picture.iter_content.assert_called_with(65536)
        oversized = Mock()
        oversized.status_code = 200
        oversized.iter_content.return_value = [b"123"]
        oversized.__enter__ = Mock(return_value=oversized)
        oversized.__exit__ = Mock(return_value=False)
        error = Mock()
        error.status_code = 503
        error.__enter__ = Mock(return_value=error)
        error.__exit__ = Mock(return_value=False)
        with patch("camera_api.requests.get", side_effect=[oversized, error]):
            with (
                patch("camera_api.MAX_DOWNLOAD_BYTES", 2),
                self.assertRaises(camera_api.ApiError),
            ):
                self.api.download(SOURCE)
            with self.assertRaises(camera_api.ApiError) as caught:
                self.api.download(SOURCE)
            self.assertEqual(caught.exception.code, "503")

    def test_hik_requests_disable_certificate_verification(self):
        # 海康抓拍和取图都与 desk 一样显式关闭服务端证书校验。
        capture = Mock()
        capture.raise_for_status.return_value = None
        capture.content = b'{"code":"0","data":{"picUrl":"' + SOURCE.encode() + b'"}}'
        capture.json.return_value = {"code": "0", "data": {"picUrl": SOURCE}}
        picture = Mock()
        picture.status_code = 200
        picture.iter_content.return_value = [b"jpeg"]
        picture.__enter__ = Mock(return_value=picture)
        picture.__exit__ = Mock(return_value=False)
        with (
            patch("camera_api.requests.post", return_value=capture) as post,
            patch("camera_api.requests.get", return_value=picture) as get,
        ):
            self.assertEqual(self.api.capture(snapshot.CAMERAS[0][1]), SOURCE)
            self.assertEqual(self.api.download(SOURCE), b"jpeg")
        self.assertFalse(post.call_args.kwargs["verify"])
        self.assertFalse(get.call_args.kwargs["verify"])

    def test_hik_redirect(self):
        # 验证相对跳转及下载地址检查，任何跨主机重定向均不得发送第二次请求。
        with patch("camera_api.requests.get") as get:
            redirect = Mock()
            redirect.status_code = 302
            redirect.headers = {"Location": "/pic?next=1"}
            redirect.__enter__ = Mock(return_value=redirect)
            redirect.__exit__ = Mock(return_value=False)
            final = Mock()
            final.status_code = 200
            final.iter_content.return_value = [b"img"]
            final.__enter__ = Mock(return_value=final)
            final.__exit__ = Mock(return_value=False)
            get.side_effect = [redirect, final]
            self.assertEqual(self.api.download(SOURCE), b"img")
            self.assertTrue(get.call_args.args[0].endswith("/pic?next=1"))
            redirect.headers = {"Location": "https://other.invalid:6114/pic"}
            get.side_effect = [redirect]
            with self.assertRaises(camera_api.ApiError):
                self.api.download(SOURCE)
            self.assertEqual(get.call_count, 3)

    def test_two_full_rounds(self):
        # 解析实际生成的 multipart，验证两轮 30 次上传始终只更新 15 个对象。
        sample = image_bytes()
        captured, uploaded = [], []

        def respond(url, *args, body=None, headers=None, picture=False):
            # 模拟海康和 OSS 的正常响应，其他接口一律拒绝。
            if url == GATEWAY + "/artemis/api/video/v1/manualCapture":
                self.assertIn("X-Ca-Signature", headers)
                captured.append(json.loads(body)["cameraIndexCode"])
                return {"code": "0", "data": {"picUrl": SOURCE}}
            if picture:
                self.assertEqual(url, PICTURE)
                return sample
            parsed = urlsplit(url)
            self.assertEqual(
                parsed.path, "/api/ecloud/business/ecloud/ecloud/V2/oss/upload"
            )
            self.assertEqual(
                parse_qs(parsed.query),
                {"filePath": ["750/其他文件"], "coverable": ["true"]},
            )
            self.assertEqual(headers["token"], "sample-token")
            header = f"Content-Type: {headers['Content-Type']}\r\n\r\n".encode()
            message = BytesParser(policy=policy.default).parsebytes(header + body)
            (part,) = message.iter_parts()
            self.assertEqual(
                part.get_param("name", header="content-disposition"), "file"
            )
            self.assertEqual(part.get_content_type(), "image/jpeg")
            self.assertLessEqual(len(part.get_payload(decode=True)), 50_000)
            uploaded.append(part.get_filename())
            return {"code": 200, "data": "https://cloud.example.invalid/preview.jpg"}

        with (
            patch("camera_api._hik_request", side_effect=respond) as hik_requests,
            patch("camera_api._upload_request", side_effect=respond) as uploads,
            patch("snapshot.now_beijing", return_value=START),
        ):
            for i in (0, 10):
                snapshot.run_round(self.api, self.log, START + timedelta(minutes=i))
        self.assertEqual(hik_requests.call_count, 60)
        self.assertEqual(uploads.call_count, 30)
        self.assertEqual(captured, [code for _, code in snapshot.CAMERAS] * 2)
        self.assertEqual(
            uploaded, [f"青浦预览-{name}.jpg" for name, _ in snapshot.CAMERAS] * 2
        )
        self.assertEqual(len(set(uploaded)), 15)
        self.assertEqual([p.suffix for p in self.folder.iterdir()], [".jsonl"])

    def test_partial_failure(self):
        # 分别模拟抓拍、下载、图片解码和上传失败，验证后续仍执行且日志不泄露异常原文。
        client = Mock()
        picture = image_bytes()
        client.capture.side_effect = [TimeoutError(SOURCE)] + [SOURCE] * 14
        client.download.side_effect = [OSError("sample-secret"), b"invalid"] + [
            picture
        ] * 12
        client.upload.side_effect = [camera_api.ApiError("OSS 上传失败", 503)] + [
            None
        ] * 11
        with patch("snapshot.now_beijing", return_value=START):
            snapshot.run_round(client, self.log, START)
        self.assertEqual(client.capture.call_count, 15)
        self.assertEqual(client.upload.call_count, 12)
        text = (self.folder / "snapshot-2026-12-23.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("sample-secret", text)
        self.assertNotIn(SOURCE, text)
        records = [json.loads(line) for line in text.splitlines()]
        self.assertEqual(len(records), 17)
        self.assertEqual(
            [r["failed_stage"] for r in records[1:5]],
            ["抓拍", "下载", "校验压缩", "上传"],
        )
        self.assertEqual(records[-1]["succeeded"], 11)
        self.assertEqual(records[-1]["failed"], 4)
        self.assertTrue(records[-2]["success"])

    def test_round_after_outage(self):
        # 网络中断的一轮只记失败，下一轮重新抓取全部通道，不发送空图。
        client = Mock()
        client.capture.side_effect = [TimeoutError()] * 15 + [SOURCE] * 15
        client.download.return_value = image_bytes()
        with patch("snapshot.now_beijing", return_value=START):
            snapshot.run_round(client, self.log, START)
            client.upload.assert_not_called()
            snapshot.run_round(client, self.log, START + timedelta(minutes=10))
        self.assertEqual(client.capture.call_count, 30)
        self.assertEqual(client.upload.call_count, 15)
        text = (self.folder / "snapshot-2026-12-23.jsonl").read_text(encoding="utf-8")
        records = [json.loads(line) for line in text.splitlines()]
        self.assertEqual(
            [r["failed"] for r in records if r["event"] == "轮次结束"], [15, 0]
        )
        self.assertEqual(len({r["run_id"] for r in records}), 2)

    def test_log_retention(self):
        # 在隔离的临时目录模拟跨日，保留七天，保障其他文件与无效日期不受清理影响。
        for age in range(10):
            day = START.date() - timedelta(days=age)
            (self.folder / f"snapshot-{day}.jsonl").touch()
        unrelated = [
            "snapshot-2025-02-30.jsonl",
            "camera-2025-01-01.jsonl",
            "snapshot-2025-01-01.txt",
        ]
        for name in unrelated:
            (self.folder / name).touch()
        self.log.maintain(START.date())
        self.assertEqual(len(list(self.folder.iterdir())), 7 + len(unrelated))
        self.assertTrue((self.folder / "snapshot-2026-12-17.jsonl").exists())
        self.assertFalse((self.folder / "snapshot-2026-12-16.jsonl").exists())
        with patch("snapshot.now_beijing", return_value=START + timedelta(days=1)):
            self.log.write("跨日测试")
        self.assertFalse((self.folder / "snapshot-2026-12-17.jsonl").exists())
        self.assertTrue((self.folder / "snapshot-2026-12-24.jsonl").exists())
        self.assertTrue(all((self.folder / name).exists() for name in unrelated))


if __name__ == "__main__":
    unittest.main()
