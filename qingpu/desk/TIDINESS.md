# 启用整洁度评分

将补丁中的文件复制到项目根目录，覆盖 service.py 和 ecloud.py。保留现有 config.json、凭据和模型。无需安装新依赖。正在运行的 HTTP 服务需重启。

把同机位、同分辨率、同一作业状态的整洁参考图放到项目目录，例如 references/station-01.jpg。手工确定需要留空的操作区。将下面字段合并进现有 config.json，坐标按现场画面修改。

```json
{
  "rois": [{"id": "station-01", "box": [0.50, 0.58, 0.98, 0.72]}],
  "tidiness_scoring": {
    "enabled": true,
    "reference_image": "references/station-01.jpg",
    "pixel_delta": 35,
    "free_ratio": 0.05,
    "full_deduction_ratio": 0.35,
    "max_lighting_shift": 35
  }
}
```

本版沿用 rois 同时限定评分和违规检测范围。若希望违规检测覆盖整桌，请将 rois 设为整桌，将另一个同格式数组写入 tidiness_scoring.rois 限定评分。首版建议每个项目实例对应一个固定机位。

整洁分为 100 减去操作区占用扣分。这里的占用率是通过整洁参考图估算的变化像素占比。5%以内不扣分，35%及以上扣100分，中间线性扣分。75分及以上为 tidy，60至74分的 grade 为 needs_attention，低于60分为 untidy。兼容旧客户端，待整理的 status 仍返回 untidy。多区域取最低分，任一区域无法评分时总分为 null。无参考图、分辨率不匹配或整体亮度变化过大时返回 unknown。局部阴影、人员遮挡和机位移动仍可能误扣分，需人工复核。

默认配置中 enabled=false，使用 Qwen 按可见证据判断等级，无需参考图。程序将 tidy、slightly_messy、noticeably_messy、severely_messy 分别映射为 100、85、65、35 分。unknown 或无法解析的输出记为 null。分区沿用顶层 rois，多区取最低分，任一区域无法评分时总分为 null。tidiness.jpg 显示等级和分数，JSON 保留各区判断依据。

设为 enabled=true 时改用本页所述参考图占用评分，不加载 Qwen。违规检测继续使用 Grounding DINO。

调用方式和 eCloud 固定键不变。原 image 字段保留。前端使用 tidiness.score、tidiness.grade、tidiness.original_crop_image 和 tidiness.overlay_image。指标与扣分见 tidiness.regions[].metrics.workspace_occupancy。两张裁剪图使用相同范围，黄色是被判为有变化的像素。eCloud 同步时这两个新增图片字段为 OSS URL。本地结果仍存相对路径。

固定键 camera-results 仍保存最后一次任务。多机位历史或工位切换列表需由平台另行维护。
