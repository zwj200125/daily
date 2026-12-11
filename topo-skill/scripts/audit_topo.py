#!/usr/bin/env python3
"""只读抓取 Topo 图纸与实时数据，生成结构审计基线和独立 Markdown 报告。"""

from __future__ import annotations

import argparse
import json
import os
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests


def parse_args() -> argparse.Namespace:
    """解析审计参数，并将凭证限制为环境变量输入。"""
    parser = argparse.ArgumentParser(description="审计 Topo 实时点位并生成独立报告")
    parser.add_argument("--base-url", required=True, help="例如 http://10.0.0.1:30080")
    parser.add_argument("--topo-id", required=True, help="图纸 UUID")
    parser.add_argument("--tenant", default="ecloud", help="租户，默认 ecloud")
    parser.add_argument("--token-env", default="TOPO_TOKEN", help="token 所在环境变量名")
    parser.add_argument("--output-dir", default=".", help="审计产物父目录")
    parser.add_argument("--timeout", type=float, default=60, help="单次请求超时秒数")
    parser.add_argument("--skip-preview", action="store_true", help="不下载保存态预览图")
    return parser.parse_args()


def make_headers(token: str, tenant: str, base_url: str) -> dict[str, str]:
    """构造与前端兼容的只读请求头。"""
    return {
        "Accept": "application/json, text/plain, */*",
        "Authorization": token,
        "token": token,
        "Content-Type": "application/json",
        "Origin": base_url,
        "X-Requested-With": "XMLHttpRequest",
        "tenant": tenant,
    }


def unique_run_dir(output_dir: Path, topo_id: str) -> Path:
    """创建不会覆盖历史产物的时间戳目录。"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base_name = f"topo_audit_{topo_id[:8]}_{stamp}"
    candidate = output_dir / base_name
    sequence = 2
    while candidate.exists():
        candidate = output_dir / f"{base_name}_{sequence:02d}"
        sequence += 1
    candidate.mkdir(parents=True)
    return candidate


def resolve_data_url(base_url: str, tenant: str, configured_url: str) -> str:
    """按 Skill 默认运行契约还原图纸数据源的实际地址。"""
    if configured_url.startswith(("http://", "https://")):
        return configured_url
    path = "/" + configured_url.lstrip("/")
    if path.startswith("/api/ecloud/"):
        return base_url + path
    return f"{base_url}/api/ecloud/business/{tenant}/{tenant}/V2{path}"


def extract_data_list(payload: Any) -> list[dict[str, Any]]:
    """从原始或已解包响应中提取 dataList。"""
    current = payload
    if isinstance(current, dict) and isinstance(current.get("data"), dict):
        current = current["data"]
    if isinstance(current, dict) and isinstance(current.get("dataList"), list):
        return current["dataList"]
    if isinstance(current, list):
        return current
    return []


def request_configured_source(
    session: requests.Session,
    base_url: str,
    tenant: str,
    config: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
) -> requests.Response:
    """按图纸 HTTP 配置执行 GET/POST 只读请求。"""
    method = str(config.get("method") or "GET").upper()
    url = resolve_data_url(base_url, tenant, str(config.get("http") or ""))
    request_headers = dict(headers)
    if isinstance(config.get("httpHeaders"), dict):
        request_headers.update({str(k): str(v) for k, v in config["httpHeaders"].items()})
    body = config.get("body")
    response = session.request(
        method,
        url,
        headers=request_headers,
        data=json.dumps(body, ensure_ascii=False) if method == "POST" and body is not None else None,
        timeout=timeout,
    )
    response.raise_for_status()
    return response


def configured_points(config: dict[str, Any]) -> list[str]:
    """从 historyParams 和 snList 提取图纸配置的请求点。"""
    query = parse_qs(urlparse("/" + str(config.get("http") or "").lstrip("/")).query)
    points: list[str] = []
    for raw in query.get("historyParams", []):
        try:
            devices = json.loads(raw)
        except json.JSONDecodeError:
            continue
        for device in devices if isinstance(devices, list) else []:
            points.extend(
                f"{device.get('sn')}&&{code}"
                for code in device.get("codeList") or []
                if device.get("sn") and code
            )
    for raw in query.get("snList", []):
        points.extend(value.strip() for value in raw.split(",") if value.strip())
    return points


def flatten_bindings(topo: dict[str, Any]) -> list[dict[str, Any]]:
    """展开每个图元 form.dataIds，保留图元和表单上下文。"""
    bindings: list[dict[str, Any]] = []
    for pen in topo.get("pens") or []:
        for form in pen.get("form") or []:
            refs = form.get("dataIds")
            if isinstance(refs, list):
                refs = refs
            elif isinstance(refs, dict):
                refs = [refs]
            else:
                refs = []
            for ref in refs:
                if isinstance(ref, dict):
                    bindings.append(
                        {
                            "data_id": ref.get("dataId"),
                            "ref": ref,
                            "pen": pen,
                            "form": form,
                        }
                    )
    return bindings


def flatten_data_event_bindings(topo: dict[str, Any]) -> list[dict[str, Any]]:
    """展开全局 dataEvents 条件中的主变量和变量比较引用。"""
    bindings: list[dict[str, Any]] = []
    for event_index, event in enumerate(topo.get("dataEvents") or [], start=1):
        for condition_index, condition in enumerate(event.get("conditions") or [], start=1):
            fields = ["dataId"]
            if condition.get("valueType") == "variable" or "dataId2" in condition:
                fields.append("dataId2")
            for field in fields:
                ref = condition.get(field)
                if isinstance(ref, dict):
                    bindings.append(
                        {
                            "data_id": ref.get("dataId"),
                            "ref": ref,
                            "event_index": event_index,
                            "condition_index": condition_index,
                            "field": field,
                        }
                    )
                elif condition.get("type") != "fn":
                    bindings.append(
                        {
                            "data_id": None,
                            "ref": {},
                            "event_index": event_index,
                            "condition_index": condition_index,
                            "field": field,
                        }
                    )
    return bindings


def normalized_return_tag(item: dict[str, Any]) -> str:
    """按前端规则规范化返回 tag。"""
    tag = str(item.get("tag") or "")
    return tag.split("##")[-1].strip() if "##" in tag else tag


def real_value(item: dict[str, Any]) -> Any:
    """复现 calcRealValue 的标量优先级。"""
    value = item.get("realValue")
    return value if value is not None and value != "" else item.get("value")


def expected_value(item: dict[str, Any], binding: dict[str, Any]) -> Any:
    """根据 bit、单位和绑定属性模拟图元最终值。"""
    ref = binding["ref"]
    form = binding["form"]
    source_value = item.get("value")
    if ref.get("openBitCalc"):
        states = source_value
        if isinstance(states, str):
            try:
                states = json.loads(states)
            except json.JSONDecodeError:
                return ""
        if isinstance(states, list):
            for state in states:
                if str(state.get("bit")) == str(ref.get("bitNum")):
                    return state.get("state", "")
        return ""
    if isinstance(source_value, (dict, list)):
        return json.dumps(source_value, ensure_ascii=False, separators=(",", ":"))
    value = real_value(item)
    with_unit = ref.get("withUnit")
    if with_unit is True and item.get("unit"):
        return f"{value} {item['unit']}"
    if with_unit is None and form.get("key") == "text" and item.get("unit"):
        return f"{value} {item['unit']}"
    return value


def actual_value(binding: dict[str, Any]) -> Any:
    """读取图纸保存态中绑定属性的当前值。"""
    value = binding["pen"].get(binding["form"].get("key"))
    key2 = binding["form"].get("key2")
    return value.get(key2) if key2 and isinstance(value, dict) else value


def values_equal(left: Any, right: Any) -> bool:
    """比较显示值，并兼容整数与浮点表示差异。"""
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return abs(float(left) - float(right)) < 1e-9
    return str(left).strip() == str(right).strip()


def event_summary(topo: dict[str, Any]) -> dict[str, Any]:
    """统计图元事件和全局数据事件，并检查 showChild 子图元顺序。"""
    pens = topo.get("pens") or []
    by_id = {pen.get("id"): pen for pen in pens}
    event_pens = [pen for pen in pens if pen.get("events")]
    data_events = topo.get("dataEvents") or []
    show_child_issues: list[str] = []
    invalid_events: list[str] = []
    for pen in event_pens:
        events = pen.get("events") or []
        for index, event in enumerate(events, start=1):
            if not event.get("name") or event.get("action") is None:
                invalid_events.append(f"{pen.get('id')}#{index}")
        if not any(isinstance(event.get("value"), dict) and "showChild" in event["value"] for event in events):
            continue
        children = pen.get("children") or []
        images = [str(by_id.get(child, {}).get("image") or "") for child in children]
        if len(children) != 2 or "正确" not in images[0] or "错误" not in images[1]:
            show_child_issues.append(str(pen.get("id")))
    return {
        "event_pens": len(event_pens),
        "pen_events": sum(len(pen.get("events") or []) for pen in event_pens),
        "data_events": len(data_events),
        "data_event_conditions": sum(
            len(event.get("conditions") or []) for event in data_events
        ),
        "data_event_actions": sum(len(event.get("actions") or []) for event in data_events),
        "show_child_issues": show_child_issues,
        "invalid_events": invalid_events,
    }


def markdown_list(values: list[str]) -> str:
    """将异常列表格式化为 Markdown。"""
    return "无" if not values else "<br>".join(f"`{value}`" for value in values)


def table_text(value: Any, limit: int = 180) -> str:
    """将事件配置压缩为不会破坏 Markdown 表格的单行文本。"""
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    else:
        text = str(value if value is not None else "")
    text = re.sub(r"\s+", " ", text).replace("|", "\\|")
    return text if len(text) <= limit else text[: limit - 3] + "..."


def binding_cardinality_anomalies(bindings: list[dict[str, Any]]) -> list[str]:
    """按设备族和字段比较绑定数量，发现复制后串绑造成的数量不对称。"""
    groups: dict[tuple[str, str], Counter[int]] = {}
    patterns = (("储能", re.compile(r"储能(\d+)#")), ("风机", re.compile(r"风机(\d+)\(")))
    for binding in bindings:
        name = str(binding["ref"].get("name") or "")
        data_id = str(binding.get("data_id") or "")
        field = data_id.split("&&")[-1] if data_id else ""
        for family, pattern in patterns:
            match = pattern.search(name)
            if match and field:
                groups.setdefault((family, field), Counter())[int(match.group(1))] += 1
                break

    anomalies: list[str] = []
    for (family, field), counts in sorted(groups.items()):
        if len(counts) < 3:
            continue
        expected, frequency = Counter(counts.values()).most_common(1)[0]
        if frequency < 2:
            continue
        for device, count in sorted(counts.items()):
            if count != expected:
                anomalies.append(
                    f"{family}{device}#{field}: {count} 次（同组常见 {expected} 次）"
                )
    return anomalies


def global_event_static_anomalies(topo: dict[str, Any]) -> dict[str, list[str]]:
    """检查全局事件目标属性和禁用脚本是否存在明显静态不对称。"""
    by_id = {pen.get("id"): pen for pen in topo.get("pens") or []}
    target_property_issues: list[str] = []
    disabled_ids: set[str] = set()
    enabled_ids: set[str] = set()
    for event_index, event in enumerate(topo.get("dataEvents") or []):
        for action in event.get("actions") or []:
            value = action.get("value")
            target = by_id.get(action.get("params"))
            if (
                action.get("action") == 1
                and target
                and target.get("name") == "text"
                and isinstance(value, dict)
                and "value" in value
                and "text" not in value
            ):
                target_property_issues.append(
                    f"dataEvents[{event_index}] -> {target.get('id')}.value"
                )
            if action.get("action") != 5 or not isinstance(value, str):
                continue
            ids_match = re.search(r"const\s+ids\s*=\s*(\[[\s\S]*?\])", value)
            state_match = re.search(r"disabled\s*:\s*([01])", value)
            if not ids_match or not state_match:
                continue
            try:
                ids = {str(item) for item in json.loads(ids_match.group(1))}
            except json.JSONDecodeError:
                continue
            if state_match.group(1) == "1":
                disabled_ids.update(ids)
            else:
                enabled_ids.update(ids)
    return {
        "target_property_issues": target_property_issues,
        "disable_without_enable": sorted(disabled_ids - enabled_ids),
    }


def event_inventory(topo: dict[str, Any]) -> str:
    """生成覆盖每个图元事件和全局数据事件的待复核清单。"""
    rows = [
        "| 类型 | 对象 | 事件/条件 | 动作/目标 | 结论 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for pen in topo.get("pens") or []:
        for index, event in enumerate(pen.get("events") or [], start=1):
            where = event.get("where") or {}
            condition = {
                "name": event.get("name"),
                "key": where.get("key"),
                "comparison": where.get("comparison"),
                "value": where.get("value"),
            }
            action = {
                "action": event.get("action"),
                "value": event.get("value"),
                "params": event.get("params"),
            }
            conclusion = (
                "控制链路不在审计范围"
                if event.get("action") in {19, 22, 23, 24}
                else "待人工复核"
            )
            rows.append(
                f"| 图元事件 | `{pen.get('id')}` #{index} | {table_text(condition)} "
                f"| {table_text(action)} | {conclusion} |"
            )
    for event_index, event in enumerate(topo.get("dataEvents") or [], start=1):
        conditions = []
        for condition in event.get("conditions") or []:
            data_id = (condition.get("dataId") or {}).get("dataId")
            data_id2 = (condition.get("dataId2") or {}).get("dataId")
            conditions.append(
                {
                    "dataId": data_id,
                    "operator": condition.get("operator"),
                    "valueType": condition.get("valueType"),
                    "value2": data_id2 or condition.get("value2"),
                }
            )
        actions = [
            {
                "action": action.get("action"),
                "params": action.get("params"),
                "valueKeys": sorted(action.get("value", {}).keys())
                if isinstance(action.get("value"), dict)
                else None,
                "setProps": action.get("setProps"),
                "scriptChars": len(action.get("value") or "")
                if action.get("action") == 5
                else None,
            }
            for action in event.get("actions") or []
        ]
        rows.append(
            f"| 全局数据事件 | `dataEvents[{event_index - 1}]` "
            f"| {table_text({'conditionType': event.get('conditionType'), 'conditions': conditions})} "
            f"| {table_text(actions)} | 待人工复核 |"
        )
    if len(rows) == 2:
        rows.append("| 无 | 无 | 无 | 无 | 无 |")
    return "\n".join(rows)


def build_report(
    wrapper: dict[str, Any],
    requested: list[str],
    bindings: list[dict[str, Any]],
    data_event_bindings: list[dict[str, Any]],
    returned_items: list[dict[str, Any]],
    events: dict[str, Any],
    artifact_names: list[str],
) -> str:
    """生成等待人工语义与视觉复核的中文基线报告。"""
    topo = wrapper["data"]
    bound = [str(binding.get("data_id") or "") for binding in bindings if binding.get("data_id")]
    event_bound = [
        str(binding.get("data_id") or "")
        for binding in data_event_bindings
        if binding.get("data_id")
    ]
    usable_items = [
        item
        for item in returned_items
        if item.get("field") != "ts"
        and item.get("value") is not None
        and normalized_return_tag(item)
    ]
    returned = [normalized_return_tag(item) for item in usable_items]
    data_points = [str(value) for value in topo.get("dataPoints") or [] if value]
    requested_set = set(requested)
    bound_set = set(bound)
    event_bound_set = set(event_bound)
    consumer_set = bound_set | event_bound_set
    returned_set = set(returned)
    data_points_set = set(data_points)
    duplicates = sorted(key for key, count in Counter(bound).items() if count > 1)
    duplicate_details = sorted(
        f"{key} ({count} 次)" for key, count in Counter(bound).items() if count > 1
    )
    cardinality_anomalies = binding_cardinality_anomalies(bindings)
    global_static = global_event_static_anomalies(topo)
    by_tag = {normalized_return_tag(item): item for item in usable_items}
    snapshot_diffs = []
    for binding in bindings:
        tag = str(binding.get("data_id") or "")
        if tag in by_tag and not values_equal(actual_value(binding), expected_value(by_tag[tag], binding)):
            snapshot_diffs.append(str(binding["pen"].get("id")))
    timestamps = list(
        dict.fromkeys(
            str(item.get("value"))
            for item in returned_items
            if item.get("field") == "ts" and item.get("value")
        )
    )
    empty_bindings = sum(not binding.get("data_id") for binding in bindings)
    empty_event_bindings = sum(
        not binding.get("data_id") for binding in data_event_bindings
    )
    structural_issues = (
        len(requested_set - consumer_set)
        + len(consumer_set - requested_set)
        + len(consumer_set - returned_set)
        + len(returned_set - consumer_set)
        + len(consumer_set - data_points_set)
        + len(data_points_set - consumer_set)
        + len(duplicates)
        + empty_bindings
        + empty_event_bindings
        + len(events["show_child_issues"])
        + len(events["invalid_events"])
        + len(cardinality_anomalies)
        + len(global_static["target_property_issues"])
        + len(global_static["disable_without_enable"])
    )
    artifacts = "\n".join(f"- `{name}`" for name in artifact_names)
    return f"""# Topo 实时绑定审计报告

## 1. 范围

- 图纸 ID：`{wrapper.get('id')}`
- 图纸名称：`{wrapper.get('name')}`
- 图纸更新时间：`{wrapper.get('updatedAt')}`
- 接口采样时间：{markdown_list(timestamps)}
- 图元数：`{len(topo.get('pens') or [])}`

## 2. 基线结论

自动结构对账发现 `{structural_issues}` 项候选问题。该数字不包含设备语义、标签和截图人工复核结果。

| 检查项 | 引用数 | 唯一数 |
| --- | ---: | ---: |
| HTTP 请求点 | {len(requested)} | {len(requested_set)} |
| 图元绑定点 | {len(bindings)} | {len(bound_set)} |
| 全局事件条件引用 | {len(data_event_bindings)} | {len(event_bound_set)} |
| 全部消费点 | {len(bound) + len(event_bound)} | {len(consumer_set)} |
| 接口返回点 | {len(returned)} | {len(returned_set)} |
| dataPoints | {len(data_points)} | {len(data_points_set)} |
| 图元事件 | {events['pen_events']} | {events['event_pens']} 个图元 |
| 全局数据事件 | {events['data_events']} | {events['data_event_conditions']} 个条件 / {events['data_event_actions']} 个动作 |

## 3. 结构异常

| 类型 | 明细 |
| --- | --- |
| 图元绑定空 dataId | {empty_bindings} |
| 全局事件条件空 dataId | {empty_event_bindings} |
| 重复绑定 | {markdown_list(duplicate_details)} |
| 同组绑定数量不对称 | {markdown_list(cardinality_anomalies)} |
| 已请求未消费 | {markdown_list(sorted(requested_set - consumer_set))} |
| 已消费未请求 | {markdown_list(sorted(consumer_set - requested_set))} |
| 已消费未返回 | {markdown_list(sorted(consumer_set - returned_set))} |
| 已返回未消费 | {markdown_list(sorted(returned_set - consumer_set))} |
| 消费点未登记 dataPoints | {markdown_list(sorted(consumer_set - data_points_set))} |
| dataPoints 无消费引用 | {markdown_list(sorted(data_points_set - consumer_set))} |
| showChild 子图元顺序异常 | {markdown_list(events['show_child_issues'])} |
| 缺少 name/action 的空事件 | {markdown_list(events['invalid_events'])} |
| 全局事件目标属性可疑 | {markdown_list(global_static['target_property_issues'])} |
| 只禁用、无对应启用脚本的图元 | {markdown_list(global_static['disable_without_enable'])} |

## 4. 保存态与实时值

- 可计算的保存态差异图元：`{len(snapshot_diffs)}`。
- 保存态差异不直接判为错绑，需结合绑定对象、采样时间和运行态刷新判断。

## 5. 全量事件清单

{event_inventory(topo)}

逐行模拟当前实时值后，将“待人工复核”替换为正常、确认错误或不确定项。全局脚本动作必须继续检查脚本内目标图元 ID 和写入属性。

## 6. 人工语义与视觉复核

待补全：逐设备核对相邻标签、字段、单位、设备号、状态事件和截图表现。必须将每个候选问题分类为确认错误、未使用点、快照差异、时效风险或不确定项。

## 7. 运行态验证

待补全：说明是否使用浏览器验证轮询后的实际显示。

## 8. 独立产物

{artifacts}
"""


def main() -> int:
    """执行只读抓取、结构审计和独立报告生成。"""
    args = parse_args()
    token = os.environ.get(args.token_env)
    if not token:
        raise SystemExit(f"缺少环境变量 {args.token_env}")
    base_url = args.base_url.rstrip("/")
    output_dir = Path(args.output_dir).resolve()
    headers = make_headers(token, args.tenant, base_url)
    session = requests.Session()
    session.cookies.set("token", token)

    topo_response = session.post(
        base_url + "/api/ecloud/etopo/api/data/2d/get",
        headers=headers,
        json={"id": args.topo_id},
        timeout=args.timeout,
    )
    topo_response.raise_for_status()
    wrapper = topo_response.json()
    if not isinstance(wrapper.get("data"), dict):
        raise SystemExit("图纸响应缺少 data 对象")

    run_dir = unique_run_dir(output_dir, args.topo_id)
    topo_path = run_dir / "topo_response.json"
    topo_path.write_bytes(topo_response.content)
    artifact_names = [topo_path.name]
    requested: list[str] = []
    returned_items: list[dict[str, Any]] = []

    for index, config in enumerate(wrapper["data"].get("https") or [], start=1):
        requested.extend(configured_points(config))
        response = request_configured_source(
            session, base_url, args.tenant, config, headers, args.timeout
        )
        suffix = "json" if "json" in str(response.headers.get("content-type")) else "txt"
        path = run_dir / f"realtime_{index:02d}.{suffix}"
        path.write_bytes(response.content)
        artifact_names.append(path.name)
        try:
            returned_items.extend(extract_data_list(response.json()))
        except requests.JSONDecodeError:
            pass

    if not args.skip_preview and wrapper.get("image"):
        preview_response = session.get(
            base_url + "/" + str(wrapper["image"]).lstrip("/"),
            headers=headers,
            timeout=args.timeout,
        )
        preview_response.raise_for_status()
        preview_path = run_dir / "topo_preview.png"
        preview_path.write_bytes(preview_response.content)
        artifact_names.append(preview_path.name)

    bindings = flatten_bindings(wrapper["data"])
    data_event_bindings = flatten_data_event_bindings(wrapper["data"])
    events = event_summary(wrapper["data"])
    report_path = run_dir / "report.md"
    artifact_names.append(report_path.name)
    report_path.write_text(
        build_report(
            wrapper,
            requested,
            bindings,
            data_event_bindings,
            returned_items,
            events,
            artifact_names,
        ),
        encoding="utf-8",
    )
    print(str(report_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
