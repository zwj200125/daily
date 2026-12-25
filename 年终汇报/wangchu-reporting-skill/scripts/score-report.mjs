#!/usr/bin/env node
/**
 * 汇报稿启发式评分器。
 * 用法：node scripts/score-report.mjs <汇报稿.md>
 * 退出码：0 = 通过，1 = 未通过或参数错误。
 */
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const VAGUE_TERMS = [
  '大大提高', '显著提升', '显著优化', '大幅提升', '大幅提高', '明显改善',
  '大幅改善', '很多', '不少', '较好', '不错', '一定程度', '有效提升',
  '极大提升', '提升了很多', '优化了很多',
];

const STRONG_NUMBER = /\d+(?:\.\d+)?\s*(?:%|％|倍|万元?|亿元?|人|名|天|小时|分钟|秒|ms|毫秒|次|个|项|轮|台|套|条|页|周|个月|步)/gi;
const PLAIN_NUMBER = /\d+(?:\.\d+)?/g;

function countMatches(text, re) {
  const matches = text.match(re);
  return matches ? matches.length : 0;
}

function countVague(text) {
  return VAGUE_TERMS.reduce((sum, term) => {
    const hits = text.split(term).length - 1;
    return sum + Math.max(0, hits);
  }, 0);
}

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

export function scoreReport(text) {
  const dimensions = [];

  // R1 听众与目的（20）
  let r1 = 0;
  const hasAudience = /(听众|汇报对象|讲给谁|面向谁)/.test(text);
  const namedAudience = /(直属领导|部门总监|总监|VP|高层|老板|经理|CEO|CTO|主管)/i.test(text);
  const hasPurpose = /(目的|目标|诉求)/.test(text);
  if (hasAudience) r1 += 8;
  if (namedAudience) r1 += 6;
  if (hasPurpose) r1 += 6;
  dimensions.push({
    id: 'R1',
    label: '听众与目的',
    score: Math.min(20, r1),
    max: 20,
    detail: `听众:${hasAudience ? '有' : '无'} 具体对象:${namedAudience ? '有' : '无'} 目的:${hasPurpose ? '有' : '无'}`,
  });

  // R2 成果量化（30）
  const strong = countMatches(text, STRONG_NUMBER);
  const plain = countMatches(text, PLAIN_NUMBER);
  const vague = countVague(text);
  const r2 = clamp(Math.min(30, strong * 10 + Math.min(plain, 10)) - Math.min(30, vague * 8), 0, 30);
  dimensions.push({
    id: 'R2',
    label: '成果量化',
    score: r2,
    max: 30,
    detail: `带单位数字:${strong} 个 空话词:${vague} 处`,
  });

  // R3 英雄之旅四拍（20）
  const beats = [
    /(背景|起点|接手时|最初)/,
    /(困难|挑战|卡点|卡住|打挂|事故)/,
    /(方案|破局|解决|灰度|调整|尝试|排查)/,
    /(结果|超额|达成|最终|提升到|降低到)/,
  ];
  const hit = beats.filter((re) => re.test(text)).length;
  dimensions.push({
    id: 'R3',
    label: '叙事结构',
    score: hit * 5,
    max: 20,
    detail: `英雄之旅四拍命中 ${hit}/4`,
  });

  // R4 方法论与推广（20）
  let r4 = 0;
  if (/(方法论|体系|规范|SOP)/.test(text)) r4 += 8;
  if (/(推广|复用|全团队|复制到|横向)/.test(text)) r4 += 6;
  if (/(预计|指标|目标)[^。\n]{0,30}\d|\d+\s*%[^。\n]{0,20}(降低|提升|下降|增长)/.test(text)) r4 += 6;
  dimensions.push({
    id: 'R4',
    label: '方法论与推广',
    score: Math.min(20, r4),
    max: 20,
    detail: `方法论:${r4 >= 8 ? '有' : '无'} 推广:${/(推广|复用|全团队|复制到|横向)/.test(text) ? '有' : '无'} 预计指标:${r4 >= 14 ? '有' : '无'}`,
  });

  // R6 表达纪律（10）
  let r6 = 10;
  if (/谢谢观看|继续努力/.test(text)) r6 -= 6;
  if (text.length < 300 || text.length > 5000) r6 -= 4;
  if (!/\d/.test(text)) r6 -= 4;
  dimensions.push({
    id: 'R6',
    label: '表达纪律',
    score: clamp(r6, 0, 10),
    max: 10,
    detail: `篇幅 ${text.length} 字；结尾空话:${/谢谢观看|继续努力/.test(text) ? '有' : '无'}`,
  });

  const total = dimensions.reduce((sum, d) => sum + d.score, 0);
  const suggestions = [];
  for (const d of dimensions) {
    if (d.score < d.max * 0.6) {
      if (d.id === 'R1') suggestions.push('补上“汇报目的”和“听众是谁”，再决定详略。');
      if (d.id === 'R2') suggestions.push('把“大大提高/很多”改写成“从 A 到 B”的带单位数字；缺失处标 [待补充：xx]。');
      if (d.id === 'R3') suggestions.push('按“背景 → 困难 → 破局 → 结果”补齐过程叙事，但不要卖惨。');
      if (d.id === 'R4') suggestions.push('结尾把工作抽象成有名字的方法论，并给出已验证范围、推广路径与预计指标。');
      if (d.id === 'R6') suggestions.push('删掉“继续努力/谢谢观看”式结尾，控制篇幅并给出具体数字。');
    }
  }

  return {
    total,
    pass: total >= 75,
    dimensions,
    suggestions,
  };
}

function print(result, file) {
  console.log(`\n汇报稿评分：${file}`);
  console.log('-'.repeat(52));
  for (const d of result.dimensions) {
    console.log(`${d.id} ${d.label.padEnd(8, ' ')} ${String(d.score).padStart(3)} / ${d.max}   ${d.detail}`);
  }
  console.log('-'.repeat(52));
  console.log(`总分 ${result.total} / 100  ${result.pass ? 'PASS' : 'FAIL'}`);
  if (result.suggestions.length) {
    console.log('\n改进建议：');
    result.suggestions.forEach((s, i) => console.log(`${i + 1}. ${s}`));
  }
}

const isMain = process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url;
if (isMain) {
  const file = process.argv[2];
  if (!file) {
    console.error('用法：node scripts/score-report.mjs <汇报稿.md>');
    process.exit(1);
  }
  try {
    const result = scoreReport(readFileSync(file, 'utf8'));
    print(result, file);
    process.exit(result.pass ? 0 : 1);
  } catch (error) {
    console.error(`读取失败：${error.message}`);
    process.exit(1);
  }
}
