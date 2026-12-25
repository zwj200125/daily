#!/usr/bin/env node
/**
 * 一键离线 eval：结构校验 + 好/坏样例评分。
 * 用法：node scripts/run-evals.mjs
 * 退出码：0 = 全部通过，1 = 存在失败项。
 */
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { validateSkill } from './validate-skill.mjs';
import { scoreReport } from './score-report.mjs';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const fixtures = join(root, 'evals', 'fixtures');
const PASS_THRESHOLD = 75;

const results = [];

function check(name, ok, detail) {
  results.push({ name, ok, detail });
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}  ${detail}`);
}

console.log('\n运行离线 eval');
console.log('='.repeat(52));

const validation = validateSkill(root);
const failedChecks = validation.checks.filter((c) => !c.ok);
check('结构校验', validation.ok, `${validation.checks.length - failedChecks.length}/${validation.checks.length} 项通过`);
for (const c of failedChecks) {
  console.log(`      ↳ ${c.name}: ${c.detail}`);
}

const good = scoreReport(readFileSync(join(fixtures, 'good-report.md'), 'utf8'));
check('高质量样例达标', good.pass && good.total >= PASS_THRESHOLD, `${good.total}/100（阈值 ${PASS_THRESHOLD}）`);

const bad = scoreReport(readFileSync(join(fixtures, 'bad-report.md'), 'utf8'));
check('低质量样例被拦截', !bad.pass, `${bad.total}/100（应低于 ${PASS_THRESHOLD}）`);

const failed = results.filter((r) => !r.ok);
console.log('='.repeat(52));
console.log(`结果：${results.length - failed.length}/${results.length} 项通过`);
if (failed.length) {
  console.log('存在未通过项，请修复后重跑。');
  process.exit(1);
}
console.log('全部 eval 通过。');
