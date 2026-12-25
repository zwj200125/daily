# 桌面视觉检测：Ubuntu 22.04 CPU离线部署

## 青浦现场三路巡检

本目录是青浦三台球机的检测程序源码，现场沿用已经部署的运行环境、模型、配置和结果目录。自动巡检在北京时间 08:00 至 20:00 开放，每 5 分钟一轮。结果按 `camera-results-<cameraIndexCode>` 分开发布。当前规则见[摄像头巡检需求](requirements/摄像头巡检/prd.md)。

在原检测工作目录设置海康环境变量后，沿用原来的启动方式。更新预览抓拍包时，已运行的检测服务无需重启。

```bash
runtime/bin/python /var/ems/desk-vision/desk-vision/service.py --serve --port 38080
```

下文的离线部署步骤适用于包含模型和安装器的完整交付包。现场部署参数及两项服务的启停命令见本机 `qingpu/现场启动.local.md`。

## 部署条件

- Ubuntu 22.04 LTS，**x86_64**，无需显卡。ARM服务器不适用。
- 推荐32GB以上内存；启动推理时需至少18GiB可用内存。Qwen使用CPU FP32，权重加载及推理需额外内存。预留约25GB磁盘空间用于解压、安装及结果。
- 包含Python 3.10 Miniconda离线安装器、CPU PyTorch 2.7.1、Transformers 4.57.6、所有解析出的wheel依赖、本地模型权重。
- 无需apt、pip联网。首次安装不要移动目录中的runtime；迁移后应在新路径重新运行安装器。
- 本机为Windows；Linux轮子已下载并做离线依赖解析，但没有实际Ubuntu运行环境，必须在目标机验收。不能保证CPU吞吐量。

## 安装及本地图片测试

将整个desk-vision目录或归档复制到服务器，不要只复制脚本。

```bash
tar -xf desk-vision-ubuntu22-cpu.tar
cd desk-vision
sha256sum -c SHA256SUMS
bash install.sh
runtime/bin/python -c "import torch; print(torch.__version__); print(torch.cuda.is_available())"
runtime/bin/python service.py --image samples/162ac595d4c50cf15dbfc054e448d708.jpg
```

CPU构建应显示False。首次处理会加载两个模型，按顺序释放运行。CPU可能耗时数分钟，不适合直接逐帧处理视频。默认4线程，可修改config.json；不要启动多个服务worker。

## 违规规则和桌面区域

违规类别固定为：beverage_can（饮料罐）、cup（所有类型杯子，包含玻璃杯/马克杯/保温杯等）、food（食物）。识别到这些类别统一violation=true。瓶子、手机、香烟及空食品包装不作为本版独立违规类别。

这是模型候选检测，无法保证所有杯子/食物均能检出。JSON保留requires_review=true；分数是检测分数，不是违规概率。no_detection仅表示未检出，不保证无违规。没有正样本的食物类别尚未验收。

默认config.json检查整张图，**生产必须设置桌面ROI**，排除背景和地面。box为归一化[x1,y1,x2,y2]。原始图坐标的检测框会自动加回裁剪偏移。当前两张样图可先：

```bash
cp config.sample-camera.json config.json
```

示例只是临时矩形，含少量背景，不能通用于其他机位。不同摄像头需分配各自配置或独立实例。人员遮挡不能视为正常；整洁度允许unknown，但遮挡判断依赖模型，未做独立质量模型。

## 接入海康事件图片

按用户提供的Artemis签名逻辑实现。配置通过环境变量注入，AK/SK不写入包和结果。

```bash
export ARTEMIS_GATEWAY='https://平台IP:端口'
export ARTEMIS_AK='实际AK'
export ARTEMIS_SK='实际SK'
runtime/bin/python service.py --event event.example.json
```

修改 event.example.json 中的 svrIndexCode 和 picUri，填写实际事件。服务先获取 picUrl，再下载图片。服务器需要能访问平台和图片存储地址。现有 desk 脚本的海康请求未校验服务端证书。单独的预览抓拍程序校验证书，其 CA 设置只影响该程序。

## HTTP接口供前端/业务系统调用

```bash
export DESK_API_KEY='设置服务密钥'
runtime/bin/python /var/ems/desk-vision/desk-vision/service.py --serve --port 38080
```

- GET /health：存活检查，不代表模型已加载。
- POST /analyze：Content-Type application/json，X-API-Key为上述密钥。同步慢请求，应设置足够长的客户端/反向代理超时；仅单worker串行处理，不支持持久化任务队列。
- 输入二选一：`{"image_base64":"纯图片base64，不含data前缀"}` 或 `{"event":{"svrIndexCode":"...","picUri":"...","netProtocol":"https"}}`。
- 返回JSON中的image是相对results目录的路径；浏览器图片URL为`/results/` + image。
- GET /results/{job_id}/{filename}：图片和JSON资源。静态结果未单独鉴权，部署到内网并由反向代理统一鉴权；不要直接暴露公网。

Python调用示例：

```python
import base64, requests
from pathlib import Path
payload = {"image_base64": base64.b64encode(Path("event.jpg").read_bytes()).decode()}
r = requests.post("http://服务器IP:8080/analyze", json=payload,
                  headers={"X-API-Key":"设置服务密钥"}, timeout=1800)
r.raise_for_status()
print(r.json())
```

## 输出结构

每次生成唯一results/{UTC时间_UUID}/目录：

- source.jpg：输入图片。
- violations.jpg / violations.json：违规检测框和类别、分数、原图像素坐标。
- tidiness.jpg / tidiness.json：区域整洁标签图和判断依据、原始模型输出。
- result.json：两路汇总，供前端展示。

整洁状态tidy/untidy/unknown；违规状态suspected_violation/no_detection。解析异常的整洁输出落为unknown。图片为英文类别标注以避免服务器中文字体缺失，JSON包含中文依据。整洁图只标记判断区域，不能解释为脏乱精确分割图。

实际事件全流程若中途失败，可能留下source或单路结果；没有result.json的目录不能视为完成。磁盘结果需由运维配置保留周期。

## 权重和许可

models/qwen来自Qwen/Qwen2.5-VL-3B-Instruct，保留原LICENSE与模型说明；models/dino来自IDEA-Research/grounding-dino-tiny，保留模型卡及其中Apache-2.0许可声明。使用前阅读原许可，尤其Qwen3B的专用许可条款。Miniconda及第三方依赖按各自许可使用；附带安装器不代表授予额外许可。
