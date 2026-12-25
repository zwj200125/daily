<p align="center">
  <img src="assets/hero.png" alt="王处汇报法，在会议室里向上级汇报成果" width="100%">
</p>

<h1 align="center">王处汇报法</h1>

<p align="center">把零散苦劳，包装成领导听得懂的成果与方法论<br>一个专治向上汇报的 Agent Skill</p>

<p align="center">
  <a href="skill/SKILL.md"><img src="https://img.shields.io/badge/Agent_Skill-compatible-1F2A44?style=flat-square" alt="Agent Skill compatible"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-D94F3D?style=flat-square" alt="MIT license"></a>
  <a href="scripts/run-evals.mjs"><img src="https://img.shields.io/badge/evals-offline_runnable-C9A227?style=flat-square" alt="Offline runnable evals"></a>
  <a href="https://www.bilibili.com/video/BV1xgkQz1E7X"><img src="https://img.shields.io/badge/%E6%9D%A5%E6%BA%90-Bilibili-FB7299?style=flat-square&logo=bilibili&logoColor=white" alt="Bilibili"></a>
</p>

---

坦率的讲，活干得漂亮，讲得稀碎，年底照样吃亏。很多团队会遇到这情况，大家也都知道，只是没人先说破。

这个 skill 就把述职、年终总结、项目复盘这些话头接住，按领导的耳朵重排一遍，最后落一份能接着改的 Markdown。内容从 B 站视频《[今日王处小课堂](https://www.bilibili.com/video/BV1xgkQz1E7X)》里长出来，非官方出品。

## 两条腿

<p align="center">
  <img src="assets/audience.png" alt="同一件事，对直属领导讲进度与风险，对高层讲结果与收益" width="760">
</p>

直属领导要知道你干了多少活，高层要知道这事有多难。怎么说呢，判断错听众，讲得再细也白搭。给管两千人的 VP 念接口报错，他只会低头回微信。

| 对象 | 关心什么 | 怎么讲 |
|---|---|---|
| 直属领导 | 进度、风险、方案 | 摆清进度，点透风险，方案拍桌上 |
| 高层 | 结果、收益、战略 | 只讲结论，技术细节别念 |

## 七步

<p align="center">
  <img src="assets/workflow.png" alt="七步工作流，收素材、定目的、分对象、量化、英雄之旅、画饼、方法论" width="760">
</p>

收素材，定目的，分对象，量化，讲成英雄之旅，结尾画饼，最后升华。完整规则在 [skill/SKILL.md](skill/SKILL.md)，这里只挑两个容易翻车的说。

**形容词换成数字**

<p align="center">
  <img src="assets/quantify.png" alt="天平一边是空泛形容词，一边是数字与图表" width="560">
</p>

公式就一句，动作，幅度，从 A 到 B，对用户到底有啥用。性能大大提高，改成性能提升 90%，响应从 2 秒降到 100ms。其实吧，没数据就去挖，实在挖不到就标待补充。我跟你说，踩过坑的都懂，编数字这事，绩效答辩那天兜不住。

**把活升成方法论**

<p align="center">
  <img src="assets/methodology.png" alt="零散工具组装成带红丝带的方法论框架" width="560">
</p>

修一百个 bug，你只是好用。沉淀出一套有名字的治理方法，故障率降四成，在三个项目验证过，你才是定规则的那个人。说到底，执行者按工时领钱，定规则的人拿高绩效。

## 装上

把仓库地址丢给你的 agent，让它把 skill 装进本地 skills 目录，剩下的它自己会干。

```text
把 https://github.com/Terencesun/wangchu-reporting 装成我的 skill，本体在 skill 目录
```

装完直接说人话。

```text
帮我写年终述职，下周给部门总监讲。最近重构了订单服务，性能大大提高，还修了不少 bug。
```

## 评测

```bash
node scripts/run-evals.mjs
```

结构校验加好/坏样例打分，十四条例用，覆盖触发、行为、对抗。满分一百，七十五算过，规则见 [rubric.md](evals/rubric.md)。

## 结构

```text
wangchu-reporting/
├─ skill/SKILL.md      # 技能本体
├─ assets/             # README 插图
├─ evals/              # 用例、评分规则、样例
├─ scripts/            # 校验与评分脚本
├─ README.md
└─ LICENSE
```

## 来源与授权

方法来自 B 站视频 [今日王处小课堂，汇报能力才是职场最顶级的焚诀](https://www.bilibili.com/video/BV1xgkQz1E7X)。代码 [MIT](LICENSE)，拿去用，改完记得也讲得漂亮点。可以确定的是，明年这个时候，你至少不用再为汇报发愁。记得给我一个star哦。
