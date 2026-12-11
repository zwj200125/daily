# Meta2D/Topo 默认运行契约

本文件是在目标源码不可用时的确定性运行模型。审计必须按以下顺序计算，不凭画面当前值猜测实现。用户提供特定版本源码且确认存在差异时，只覆盖有差异的对应规则，并在报告中记录证据。

## 1. HTTP 数据进入系统

1. 按图纸 `https[]` 顺序处理所有数据源；`method` 缺省为 `GET`。
2. 完整 `http://` 或 `https://` 地址保持不变；以 `/api/ecloud/` 开头的路径直接拼接站点 `base-url`；其他业务路径拼接为 `/api/ecloud/business/{tenant}/{tenant}/V2/{path}`。
3. `POST` 将图纸配置的 `body` JSON 序列化后发送；图纸配置的 `httpHeaders` 合并进鉴权请求头。
4. 响应从 `data.dataList`、`dataList` 或直接数组中提取列表。
5. `field=ts`、`value=null`、空 `tag` 的项不进入实时更新列表。
6. `tag` 含 `##` 时取最后一段并去除两端空白，结果作为 `dataId`；否则原 `tag` 就是 `dataId`。

完成结果：每个有效响应项变成 `{dataId, value, item}`，其中 `item` 保留原始接口对象。

## 2. 基础值转换

对单个接口项执行 `calcFinalValue(item, needUnit)`：

1. `item.value` 为 `null` 或未定义时返回空字符串。
2. `item.value` 为对象或数组时返回其紧凑 JSON 字符串，不附加单位。
3. 标量优先使用非 `null`、非 `undefined`、非空字符串的 `realValue`；否则使用 `value`。
4. `needUnit=true` 且 `unit` 非空时返回 `值 + 空格 + 单位`；`needUnit=false` 时只返回值。
5. HTTP 更新列表的初始 `value` 使用 `calcFinalValue(item, true)`。

## 3. dataId 到图元属性

1. 展开全部 `pens[].form[].dataIds`；对象作为一条绑定，数组逐项作为多条绑定。
2. 接口项 `dataId` 与绑定 `dataId` 完全相等时命中；同一数据点可以命中多个图元或同一图元的多个属性。
3. `openBitCalc=true` 时，从接口项的状态数组中查找 `bit == bitNum` 的元素，将其 `state` 写入 `form.key`；缺少 `bitNum` 或对应 bit 时写空字符串。
4. 未启用 bit 计算且 `withUnit` 明确存在时，使用 `calcFinalValue(item, withUnit)`。
5. `withUnit` 未定义且 `form.key != text` 时写入不带单位的标量真实值。
6. `withUnit` 未定义且 `form.key == text` 时沿用 HTTP 更新列表的初始值，即默认保留单位。
7. 同一轮数据先按图元聚合所有属性，再对每个图元调用一次 `setValue`。

## 4. 全局数据事件

1. 只有图纸处于 `locked` 状态时执行 `dataEvents`。
2. 进入全局事件的数据值统一使用 `calcFinalValue(item, false)`；对象或状态数组仍是 JSON 字符串。
3. 先用本轮全部数据建立 `dataId -> value` 映射，再按 `dataEvents` 数组顺序判断条件。
4. `conditionType=and` 要求全部条件成立；`or` 要求任一条件成立；无条件事件直接成立。
5. 条件引用启用 bit 计算时，先按 `bitNum` 取状态再比较。
6. 支持 `>`、`>=`、`<`、`<=`、`=`、`==`、`!=`、区间和集合比较；数值关系运算将比较值转为数字，相等比较采用宽松的数值/字符串兼容语义。
7. 先收集全部命中事件，再按原数组顺序执行其动作；后执行的动作可以覆盖先执行动作写入的同一属性。

## 5. 图元事件与 showChild

1. 全局事件完成后，再把聚合属性写入图元。
2. `setValue` 的 `doEvent=true` 会为被更新图元发出 `valueUpdate`；事件按图元自身 `events[]` 顺序执行。
3. `showChild=N` 显示 `children[N]`；状态含义由该子图元实际图片或内容决定，不能只凭数字推断。
4. 自定义脚本必须模拟所有分支；状态数组要建立完整 bit 真值表，不能只验证当前状态。
5. 脚本内再次调用 `setValue` 时使用 `doEvent:false`，避免重复触发自身事件。

## 6. 批量更新与渲染

1. `setValue` 同步写入图元本体和 `calculative` 状态。
2. 批量脚本对每个图元使用 `{render:false, doEvent:false, history:false}`，循环结束后调用一次无参数 `meta2d.render()`。
3. 无参数 `meta2d.render()` 会设置主画布 patch 标记并执行一次绘制；批量循环中缺少最终 `render()` 时，属性和交互状态虽然已经改变，但画面刷新没有确定性保障。
4. `disabled` 直接控制点击、鼠标和输入事件是否执行；它不自动产生灰态等视觉效果。
5. `visible`、`globalAlpha`、图片、位置、尺寸、旋转和 `showChild` 等视觉属性由 `setValue` 自动标记相应画布层，最终一次 `render()` 即可提交。

## 7. 判定边界

- `dataPoints` 是图纸元数据清单，不参与 `form.dataIds` 索引或 `doDataEvent` 的实时计算；只被全局事件引用而未登记的点记为元数据提示，不判运行错误。
- 控制类点击事件只计数。默认不判断动作 19、22、23 等处理函数和线上 HTTP/MQTT 控制闭环。
- 保存态值或预览图不是轮询后的运行态；时间不同的矛盾归入快照差异或不确定项。
